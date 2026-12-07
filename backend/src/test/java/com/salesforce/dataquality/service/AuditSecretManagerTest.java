package com.salesforce.dataquality.service;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.Assert.*;

/**
 * SEC-11 Remediation Test: Verifies dynamic installation-specific secret manager,
 * HMAC-SHA-256 stability, key versioning, file persistence, and rotation capability.
 */
public class AuditSecretManagerTest {

    private Path tempSecretFile;
    private AuditSecretManager secretManager;

    @Before
    public void setUp() throws IOException {
        tempSecretFile = Files.createTempFile("test-audit-keystore-", ".properties");
        secretManager = new AuditSecretManager(tempSecretFile);
    }

    @After
    public void tearDown() throws IOException {
        if (tempSecretFile != null) {
            Files.deleteIfExists(tempSecretFile);
        }
    }

    @Test
    public void testSecretIsPersistedAndNonEmpty() {
        assertTrue("Secret file must exist on disk", secretManager.isSecretPersisted());
        assertTrue("Secret file must contain properties", tempSecretFile.toFile().length() > 0);
        assertEquals("Initial version must be 1", 1, secretManager.getActiveVersion());
    }

    @Test
    public void testHmacIsStableAndVersioned() {
        String recordId = "0018W000024fQoGQAU";
        String hmac1 = secretManager.computeHmacHex(recordId);
        String hmac2 = secretManager.computeHmacHex(recordId);

        assertNotNull(hmac1);
        assertEquals("HMAC computation must be deterministic for same record ID", hmac1, hmac2);
        assertTrue("HMAC must start with version prefix 'v1:'", hmac1.startsWith("v1:"));
        assertEquals("HMAC format must be v1: + 16 hex chars = 19 chars", 19, hmac1.length());
        assertFalse("HMAC must not expose raw record ID", hmac1.contains(recordId));
    }

    @Test
    public void testDifferentRecordIdsProduceDistinctHmacs() {
        String id1 = "0018W000024fQoGQAU";
        String id2 = "0018W000024fQoHQAU";

        String hmac1 = secretManager.computeHmacHex(id1);
        String hmac2 = secretManager.computeHmacHex(id2);

        assertNotEquals("Distinct record IDs must yield distinct HMAC values", hmac1, hmac2);
    }

    @Test
    public void testSecretRotationIncrementsVersionAndPreservesHistoricalInterpretability() throws IOException {
        String recordId = "0018W000024fQoGQAU";
        String v1Hash = secretManager.computeHmacHex(recordId);
        assertTrue(v1Hash.startsWith("v1:"));

        // Rotate to v2
        int newVersion = secretManager.rotateSecret();
        assertEquals("Rotation must increment version to 2", 2, newVersion);
        assertEquals("Active version must be 2", 2, secretManager.getActiveVersion());

        String v2Hash = secretManager.computeHmacHex(recordId);
        assertTrue("New hash must be prefixed with 'v2:'", v2Hash.startsWith("v2:"));
        assertNotEquals("Active hash under v2 must differ from v1", v1Hash, v2Hash);

        // Historical Interpretability: v1 key is still in the keystore and can verify v1 entries
        String recomputedV1 = secretManager.computeHmacHex(recordId, 1);
        assertEquals("Historical v1 hash must remain reproducible after rotation", v1Hash, recomputedV1);
    }

    public static void main(String[] args) {
        org.junit.runner.Result result = org.junit.runner.JUnitCore.runClasses(AuditSecretManagerTest.class);
        System.out.printf("AuditSecretManagerTest: Ran %d tests, %d failed in %d ms%n",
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
