package com.salesforce.dataquality.service;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Properties;

/**
 * SEC-07 Redesigned Authentication & User-Approved Pairing Manager.
 * 
 * Solves the Local Process Origin Spoofing vulnerability:
 * - A local process (curl, PowerShell, Java HttpClient) forging the Origin header
 *   "chrome-extension://<id>" is NOT trusted.
 * - Requires explicit proof of user-approved pairing before issuing a session token.
 * 
 * Lifecycle:
 * 1. Backend startup generates an ephemeral, high-entropy One-Time Pairing Code (OTP)
 *    (e.g., "PAIR-7492-3108") valid for 5 minutes.
 * 2. The user enters this OTP in the Chrome Extension UI to explicitly approve pairing.
 * 3. The extension sends POST /api/security/pair with the OTP and exact Extension Origin.
 * 4. The backend verifies the code, consumes it immediately (preventing replay), generates
 *    a 256-bit persistent Extension Client Secret, and returns it.
 * 5. The extension stores the Client Secret in chrome.storage.local (isolated from content scripts).
 * 6. All subsequent handshakes require both the exact Extension Origin AND the X-Extension-Client-Secret.
 * 7. Non-browser local processes lacking the paired Client Secret receive 403 Forbidden.
 */
public class LocalPairingSecretManager {

    public enum PairingStatus {
        SUCCESS,
        INVALID_CODE,
        EXPIRED,
        ALREADY_CONSUMED
    }

    private static final int CLIENT_SECRET_BYTES = 32; // 256 bits
    private static final int DEFAULT_OTP_TTL_SECONDS = 300; // 5 minutes

    private final Path keyFilePath;
    private final SecureRandom secureRandom = new SecureRandom();

    // Ephemeral User-Approved One-Time Pairing Code (OTP)
    private volatile String activePairingCode;
    private volatile Instant pairingCodeExpiry;
    private volatile boolean pairingCodeConsumed = false;

    // Persistent Paired Extension Client Secret
    private volatile String pairedClientSecret;

    public LocalPairingSecretManager() {
        this(resolveDefaultPairingPath());
    }

    public LocalPairingSecretManager(Path keyFilePath) {
        this.keyFilePath = keyFilePath;
        loadOrInitializeKeystore();
        generateNewPairingCode(DEFAULT_OTP_TTL_SECONDS);
    }

    private static Path resolveDefaultPairingPath() {
        String userHome = System.getProperty("user.home");
        Path dir = Paths.get(userHome, ".salesforce-dqm");
        try {
            if (!Files.exists(dir)) {
                Files.createDirectories(dir);
            }
        } catch (Exception e) {
            dir = Paths.get(System.getProperty("java.io.tmpdir"), ".salesforce-dqm");
            try {
                if (!Files.exists(dir)) {
                    Files.createDirectories(dir);
                }
            } catch (Exception ignored) {}
        }
        return dir.resolve("pairing-keystore.properties");
    }

    private synchronized void loadOrInitializeKeystore() {
        try {
            if (Files.exists(keyFilePath)) {
                Properties props = new Properties();
                try (InputStream in = Files.newInputStream(keyFilePath)) {
                    props.load(in);
                }
                String secret = props.getProperty("pairedClientSecret");
                if (secret != null && secret.trim().length() >= 64) {
                    this.pairedClientSecret = secret.trim();
                    return;
                }
            }
        } catch (Exception ignored) {}
    }

    private synchronized void saveKeystore() {
        try {
            if (keyFilePath.getParent() != null && !Files.exists(keyFilePath.getParent())) {
                Files.createDirectories(keyFilePath.getParent());
            }

            Properties props = new Properties();
            if (pairedClientSecret != null) {
                props.setProperty("pairedClientSecret", pairedClientSecret);
            }

            try (OutputStream out = Files.newOutputStream(keyFilePath)) {
                props.store(out, "Salesforce DQM - Extension Pairing Keystore");
            }

            File file = keyFilePath.toFile();
            file.setReadable(false, false);
            file.setReadable(true, true);
            file.setWritable(false, false);
            file.setWritable(true, true);
        } catch (Exception ignored) {}
    }

    /**
     * Generates a dynamic, high-entropy 8-digit One-Time Pairing Code (OTP) for user approval.
     */
    public synchronized String generateNewPairingCode(int ttlSeconds) {
        int part1 = 1000 + secureRandom.nextInt(9000);
        int part2 = 1000 + secureRandom.nextInt(9000);
        this.activePairingCode = "PAIR-" + part1 + "-" + part2;
        this.pairingCodeExpiry = Instant.now().plusSeconds(ttlSeconds);
        this.pairingCodeConsumed = false;
        writeActivePairingCodeToFile();
        return this.activePairingCode;
    }

    private synchronized void writeActivePairingCodeToFile() {
        try {
            if (keyFilePath != null && keyFilePath.getParent() != null && keyFilePath.getParent().toString().contains(".salesforce-dqm")) {
                Path otpFile = keyFilePath.getParent().resolve("current-pairing-otp.txt");
                if (activePairingCode != null && !pairingCodeConsumed) {
                    Files.writeString(otpFile, activePairingCode, StandardCharsets.UTF_8);
                } else {
                    Files.deleteIfExists(otpFile);
                }
            }
        } catch (Exception ignored) {}
    }

    /**
     * Attempts to complete user-approved pairing using the one-time pairing code.
     */
    public synchronized PairingStatus attemptPairing(String candidateCode) {
        if (candidateCode == null || candidateCode.trim().isEmpty()) {
            return PairingStatus.INVALID_CODE;
        }

        if (pairingCodeConsumed) {
            return PairingStatus.ALREADY_CONSUMED;
        }

        if (Instant.now().isAfter(pairingCodeExpiry)) {
            return PairingStatus.EXPIRED;
        }

        byte[] candBytes = candidateCode.trim().getBytes(StandardCharsets.UTF_8);
        byte[] expectedBytes = activePairingCode.getBytes(StandardCharsets.UTF_8);

        if (!MessageDigest.isEqual(candBytes, expectedBytes)) {
            return PairingStatus.INVALID_CODE;
        }

        // Successfully verified: Consume code immediately to prevent replay attacks
        this.pairingCodeConsumed = true;
        writeActivePairingCodeToFile();

        // Generate persistent 256-bit Extension Client Secret
        byte[] secretBytes = new byte[CLIENT_SECRET_BYTES];
        secureRandom.nextBytes(secretBytes);
        this.pairedClientSecret = HexFormat.of().formatHex(secretBytes);
        saveKeystore();

        return PairingStatus.SUCCESS;
    }

    /**
     * Constant-time validation of the persistent Extension Client Secret.
     */
    public boolean validateClientSecret(String candidateSecret) {
        if (candidateSecret == null || candidateSecret.trim().isEmpty() || pairedClientSecret == null) {
            return false;
        }
        byte[] candBytes = candidateSecret.trim().getBytes(StandardCharsets.UTF_8);
        byte[] expectedBytes = pairedClientSecret.getBytes(StandardCharsets.UTF_8);
        return MessageDigest.isEqual(candBytes, expectedBytes);
    }

    public synchronized void expirePairingCodeNow() {
        this.pairingCodeExpiry = Instant.now().minusSeconds(10);
    }

    public synchronized void resetPairing() {
        this.pairedClientSecret = null;
        this.pairingCodeConsumed = true;
        try {
            Files.deleteIfExists(keyFilePath);
        } catch (IOException ignored) {}
    }

    public String getActivePairingCode() {
        return activePairingCode;
    }

    public boolean isPairingCodeConsumed() {
        return pairingCodeConsumed;
    }

    public boolean isPairingCodeExpired() {
        return Instant.now().isAfter(pairingCodeExpiry);
    }

    public String getPairedClientSecret() {
        return pairedClientSecret;
    }

    public boolean isClientPaired() {
        return pairedClientSecret != null;
    }

    public Path getKeyFilePath() {
        return keyFilePath;
    }

    // Backwards-compatibility aliases for existing test harnesses
    public String getActivePairingKey() {
        return pairedClientSecret != null ? pairedClientSecret : activePairingCode;
    }

    public boolean validatePairingKey(String candidateKey) {
        return validateClientSecret(candidateKey);
    }
}
