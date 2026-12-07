package com.salesforce.dataquality.service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.SecureRandom;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/**
 * SEC-11 Remediation: Installation-specific secret manager with Cryptographic Key Versioning.
 * - Uses HMAC-SHA-256 for stable, one-way pseudonymization of Salesforce Record IDs.
 * - Generates and persists dynamic 256-bit secrets outside source code.
 * - Key Versioning: Each rotation creates a new version (e.g. v1 -> v2) without discarding
 *   historical keys. Audit entries record the active version (e.g. "v1:4a7b9c1d2e3f4a5b").
 * - Cross-Rotation Interpretability: Historical audit entries remain verifiable and interpretable
 *   using their recorded version key. Existing audit records are never silently altered.
 */
public class AuditSecretManager {

    private static final String HMAC_ALGORITHM = "HmacSHA256";
    private static final int SECRET_BYTE_LENGTH = 32; // 256 bits

    private final Path secretFilePath;
    private final SecureRandom secureRandom = new SecureRandom();
    private final Map<Integer, byte[]> versionedKeys = new ConcurrentHashMap<>();
    private volatile int activeVersion = 1;

    public AuditSecretManager() {
        this(resolveDefaultKeyPath());
    }

    public AuditSecretManager(Path secretFilePath) {
        this.secretFilePath = secretFilePath;
        loadOrInitializeKeystore();
    }

    private static Path resolveDefaultKeyPath() {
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
        return dir.resolve("audit-keystore.properties");
    }

    private synchronized void loadOrInitializeKeystore() {
        try {
            if (Files.exists(secretFilePath)) {
                // Check if file is in properties format
                Properties props = new Properties();
                try (InputStream in = Files.newInputStream(secretFilePath)) {
                    props.load(in);
                }

                if (props.containsKey("activeVersion")) {
                    int loadedActive = Integer.parseInt(props.getProperty("activeVersion").trim());
                    for (String name : props.stringPropertyNames()) {
                        if (name.startsWith("key.v")) {
                            int v = Integer.parseInt(name.substring("key.v".length()).trim());
                            byte[] keyBytes = HexFormat.of().parseHex(props.getProperty(name).trim());
                            versionedKeys.put(v, keyBytes);
                        }
                    }
                    if (versionedKeys.containsKey(loadedActive)) {
                        this.activeVersion = loadedActive;
                        return;
                    }
                } else {
                    // Legacy binary format support: treat as v1
                    byte[] raw = Files.readAllBytes(secretFilePath);
                    if (raw.length >= SECRET_BYTE_LENGTH) {
                        versionedKeys.put(1, Arrays.copyOf(raw, SECRET_BYTE_LENGTH));
                        this.activeVersion = 1;
                        saveKeystore();
                        return;
                    }
                }
            }

            // Fresh installation: generate version 1
            byte[] initialSecret = new byte[SECRET_BYTE_LENGTH];
            secureRandom.nextBytes(initialSecret);
            versionedKeys.put(1, initialSecret);
            this.activeVersion = 1;
            saveKeystore();

        } catch (Exception e) {
            // Memory-only fallback if filesystem is strictly write-protected
            byte[] fallback = new byte[SECRET_BYTE_LENGTH];
            secureRandom.nextBytes(fallback);
            versionedKeys.put(1, fallback);
            this.activeVersion = 1;
        }
    }

    private synchronized void saveKeystore() throws IOException {
        if (secretFilePath.getParent() != null && !Files.exists(secretFilePath.getParent())) {
            Files.createDirectories(secretFilePath.getParent());
        }

        Properties props = new Properties();
        props.setProperty("activeVersion", String.valueOf(activeVersion));
        for (Map.Entry<Integer, byte[]> entry : versionedKeys.entrySet()) {
            props.setProperty("key.v" + entry.getKey(), HexFormat.of().formatHex(entry.getValue()));
        }

        try (OutputStream out = Files.newOutputStream(secretFilePath)) {
            props.store(out, "Salesforce DQM - HMAC Audit Versioned Keystore");
        }

        // Restrict file permissions where supported
        File file = secretFilePath.toFile();
        file.setReadable(false, false);
        file.setReadable(true, true);
        file.setWritable(false, false);
        file.setWritable(true, true);
    }

    /**
     * Computes deterministic, stable HMAC-SHA-256 hash using the active key version.
     * Output format: "v<version>:<16-char-hex-slice>" (e.g. "v1:4a7b9c1d2e3f4a5b").
     */
    public String computeHmacHex(String recordId) {
        return computeHmacHex(recordId, this.activeVersion);
    }

    /**
     * Computes HMAC-SHA-256 for a specific key version.
     * Allows historical audit entries to be verified against the key in effect when logged.
     */
    public String computeHmacHex(String recordId, int version) {
        if (recordId == null || recordId.isEmpty()) return "empty";
        byte[] key = versionedKeys.get(version);
        if (key == null) {
            key = versionedKeys.get(activeVersion);
            version = activeVersion;
        }

        try {
            Mac mac = Mac.getInstance(HMAC_ALGORITHM);
            SecretKeySpec keySpec = new SecretKeySpec(key, HMAC_ALGORITHM);
            mac.init(keySpec);
            byte[] hmacBytes = mac.doFinal(recordId.getBytes(StandardCharsets.UTF_8));
            return "v" + version + ":" + HexFormat.of().formatHex(hmacBytes).substring(0, 16);
        } catch (Exception e) {
            return "hmac-error";
        }
    }

    /**
     * Rotates the HMAC installation secret by generating a new key version (e.g. v1 -> v2).
     * Previous key versions are preserved in the keystore to maintain historical audit interpretability.
     */
    public synchronized int rotateSecret() throws IOException {
        int newVersion = this.activeVersion + 1;
        byte[] newSecret = new byte[SECRET_BYTE_LENGTH];
        secureRandom.nextBytes(newSecret);

        versionedKeys.put(newVersion, newSecret);
        this.activeVersion = newVersion;
        saveKeystore();
        return newVersion;
    }

    public int getActiveVersion() {
        return activeVersion;
    }

    public boolean hasVersion(int version) {
        return versionedKeys.containsKey(version);
    }

    public Path getSecretFilePath() {
        return secretFilePath;
    }

    public boolean isSecretPersisted() {
        return Files.exists(secretFilePath);
    }
}
