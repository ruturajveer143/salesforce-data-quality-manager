package com.salesforce.dataquality.service;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.Assert.*;

/**
 * SEC-07 Redesigned Authentication Unit Tests:
 * Verifies Ephemeral One-Time Pairing Code (OTP) generation, TTL expiration, single-use consumption,
 * 256-bit persistent Client Secret generation, constant-time validation, and replay prevention.
 */
public class LocalPairingSecretManagerTest {

    private Path tempKeyFile;
    private LocalPairingSecretManager pairingManager;

    @Before
    public void setUp() throws IOException {
        tempKeyFile = Files.createTempFile("test-pairing-", ".properties");
        pairingManager = new LocalPairingSecretManager(tempKeyFile);
    }

    @After
    public void tearDown() throws IOException {
        if (tempKeyFile != null) {
            Files.deleteIfExists(tempKeyFile);
        }
    }

    @Test
    public void testOtpGenerationAndFormat() {
        String code = pairingManager.getActivePairingCode();
        assertNotNull("Pairing code must not be null", code);
        assertTrue("Pairing code must match PAIR-XXXX-XXXX format", code.matches("^PAIR-\\d{4}-\\d{4}$"));
        assertFalse("Client must not be paired initially", pairingManager.isClientPaired());
        assertNull("Paired client secret must be null before pairing", pairingManager.getPairedClientSecret());
    }

    @Test
    public void testInvalidPairingCodeRejected() {
        LocalPairingSecretManager.PairingStatus status = pairingManager.attemptPairing("PAIR-0000-0000");
        assertEquals("Invalid pairing code must return INVALID_CODE", LocalPairingSecretManager.PairingStatus.INVALID_CODE, status);
        assertFalse("Client must remain unpaired", pairingManager.isClientPaired());
    }

    @Test
    public void testExpiredPairingCodeRejected() {
        pairingManager.expirePairingCodeNow();
        String code = pairingManager.getActivePairingCode();
        LocalPairingSecretManager.PairingStatus status = pairingManager.attemptPairing(code);
        assertEquals("Expired pairing code must return EXPIRED", LocalPairingSecretManager.PairingStatus.EXPIRED, status);
        assertFalse("Client must remain unpaired", pairingManager.isClientPaired());
    }

    @Test
    public void testSuccessfulPairingAndReplayProtection() {
        String code = pairingManager.getActivePairingCode();
        LocalPairingSecretManager.PairingStatus status = pairingManager.attemptPairing(code);
        assertEquals("Valid pairing code must return SUCCESS", LocalPairingSecretManager.PairingStatus.SUCCESS, status);
        assertTrue("Client must now be paired", pairingManager.isClientPaired());

        String secret = pairingManager.getPairedClientSecret();
        assertNotNull("Paired client secret must be generated", secret);
        assertEquals("Paired client secret must be 64 hex characters (256 bits)", 64, secret.length());
        assertTrue("Secret must be lowercase hex", secret.matches("^[0-9a-f]{64}$"));

        // Single-use replay protection: attempting to reuse the same code must fail
        LocalPairingSecretManager.PairingStatus replayStatus = pairingManager.attemptPairing(code);
        assertEquals("Reusing pairing code must return ALREADY_CONSUMED", LocalPairingSecretManager.PairingStatus.ALREADY_CONSUMED, replayStatus);
    }

    @Test
    public void testClientSecretValidationAndPersistence() {
        String code = pairingManager.getActivePairingCode();
        pairingManager.attemptPairing(code);
        String validSecret = pairingManager.getPairedClientSecret();

        assertTrue("Valid client secret must pass validation", pairingManager.validateClientSecret(validSecret));
        assertFalse("Wrong secret must fail validation", pairingManager.validateClientSecret("wrong-secret-000000000000000000000000000000000000000000000000000000000000"));
        assertFalse("Null secret must fail validation", pairingManager.validateClientSecret(null));
        assertFalse("Empty secret must fail validation", pairingManager.validateClientSecret(""));

        // Verify persistence by reloading keystore in a fresh manager instance
        LocalPairingSecretManager reloadedManager = new LocalPairingSecretManager(tempKeyFile);
        assertTrue("Reloaded manager must detect paired client", reloadedManager.isClientPaired());
        assertTrue("Reloaded manager must validate persisted secret", reloadedManager.validateClientSecret(validSecret));
    }

    public static void main(String[] args) {
        org.junit.runner.Result result = org.junit.runner.JUnitCore.runClasses(LocalPairingSecretManagerTest.class);
        System.out.printf("LocalPairingSecretManagerTest: Ran %d tests, %d failed in %d ms%n",
                result.getRunCount(), result.getFailureCount(), result.getRunTime());
        for (org.junit.runner.notification.Failure f : result.getFailures()) {
            System.err.println("  FAIL: " + f.getTestHeader() + " - " + f.getMessage());
            f.getException().printStackTrace();
        }
        if (!result.wasSuccessful()) {
            System.exit(1);
        }
    }
}
