package com.salesforce.dataquality.algorithm;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.Base64;

/**
 * Cryptographically secure PKCE (RFC 7636) code verifier and S256 code challenge generator.
 * Designed for public OAuth clients (Chrome Extension) connecting to Salesforce Developer Orgs.
 */
public class PkceUtil {

    private static final SecureRandom SECURE_RANDOM = new SecureRandom();

    /**
     * Generates a 43-character high-entropy cryptographic code verifier.
     * Uses 32 random bytes, URL-safe Base64 encoded without padding.
     */
    public static String generateCodeVerifier() {
        byte[] bytes = new byte[32];
        SECURE_RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    /**
     * Generates an S256 code challenge from a code verifier.
     * BASE64URL-ENCODE(SHA256(ASCII(code_verifier))) without padding.
     */
    public static String generateCodeChallenge(String codeVerifier) {
        if (codeVerifier == null || codeVerifier.trim().isEmpty()) {
            throw new IllegalArgumentException("code_verifier cannot be null or empty");
        }
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(codeVerifier.getBytes(StandardCharsets.US_ASCII));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(hash);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 message digest algorithm unavailable", e);
        }
    }

    /**
     * Generates a cryptographically random, single-use OAuth state parameter.
     */
    public static String generateState() {
        byte[] bytes = new byte[24];
        SECURE_RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
