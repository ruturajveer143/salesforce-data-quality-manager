package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.HexFormat;

/**
 * Service managing cryptographically secure 256-bit session tokens,
 * constant-time verification, and token rotation with grace period.
 */
@Service
public class SessionTokenService {

    private final SecureRandom secureRandom = new SecureRandom();
    private final LocalSecurityProperties properties;

    private volatile String activeToken;
    private volatile String previousToken;
    private volatile Instant previousTokenExpiry;
    private volatile Instant tokenCreatedAt;

    public SessionTokenService(LocalSecurityProperties properties) {
        this.properties = properties;
        this.activeToken = generate256BitToken();
        this.tokenCreatedAt = Instant.now();
    }

    /**
     * Generates a 256-bit (32 bytes) cryptographically secure random token as 64 hex characters.
     */
    public String generate256BitToken() {
        byte[] bytes = new byte[32]; // 256 bits
        secureRandom.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    public synchronized String getActiveToken() {
        return activeToken;
    }

    public Instant getTokenCreatedAt() {
        return tokenCreatedAt;
    }

    /**
     * Constant-time token verification to prevent timing attack vulnerabilities.
     */
    public boolean validateToken(String candidateToken) {
        if (candidateToken == null || candidateToken.trim().isEmpty()) {
            return false;
        }

        byte[] candidateBytes = candidateToken.trim().getBytes(StandardCharsets.UTF_8);
        byte[] activeBytes = activeToken.getBytes(StandardCharsets.UTF_8);

        if (MessageDigest.isEqual(candidateBytes, activeBytes)) {
            return true;
        }

        // Check if within grace period of rotation
        if (previousToken != null && previousTokenExpiry != null && Instant.now().isBefore(previousTokenExpiry)) {
            byte[] prevBytes = previousToken.getBytes(StandardCharsets.UTF_8);
            return MessageDigest.isEqual(candidateBytes, prevBytes);
        }

        return false;
    }

    /**
     * Rotates the 256-bit token. The previous token remains valid for the configured grace period.
     */
    public synchronized String rotateToken() {
        this.previousToken = this.activeToken;
        int graceSeconds = properties.getSecurity().getTokenRotationGracePeriodSeconds();
        this.previousTokenExpiry = Instant.now().plusSeconds(graceSeconds);

        this.activeToken = generate256BitToken();
        this.tokenCreatedAt = Instant.now();
        return this.activeToken;
    }
}
