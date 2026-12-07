package com.salesforce.dataquality;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.salesforce.dataquality.algorithm.*;
import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.dto.CleanupPreviewDTO;
import com.salesforce.dataquality.model.dto.DuplicateGroupDTO;
import com.salesforce.dataquality.model.dto.MergeProposalDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.*;

import java.util.List;

/**
 * Standalone test runner that executes comprehensive unit test suites
 * directly on the JDK 17 runtime without requiring external build tool downloads.
 */
public class StandalonePhase1TestRunner {

    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("======================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 1 TEST SUITE (JDK 17 LTS)");
        System.out.println("======================================================================");
        long startTime = System.currentTimeMillis();

        runTest("Jaro-Winkler Exact & Fuzzy Matching", StandalonePhase1TestRunner::testJaroWinkler);
        runTest("Levenshtein Distance Metric", StandalonePhase1TestRunner::testLevenshtein);
        runTest("Regional Phone Normalization (Condition: No Guessing)", StandalonePhase1TestRunner::testRegionalPhone);
        runTest("Email Typo Suggestions (Condition: Advisory Only)", StandalonePhase1TestRunner::testEmailAdvisor);
        runTest("Session Token 256-bit & Rotation (Condition 2)", StandalonePhase1TestRunner::testSessionTokenService);
        runTest("SEC-06: Exact Extension ID Origin Allowlisting", StandalonePhase1TestRunner::testExactExtensionId);
        runTest("SEC-07: Local Pairing Key Manager & Authentication", StandalonePhase1TestRunner::testLocalPairingSecret);
        runTest("SEC-11: Dynamic HMAC-SHA-256 Audit Secret & Rotation", StandalonePhase1TestRunner::testAuditSecretManager);
        runTest("EXT-08: Compensating Action Preflight & Concurrent Edit Halt", StandalonePhase1TestRunner::testCompensatingActionPreflight);
        runTest("Audit Record ID Modes & Retention (Condition 1)", StandalonePhase1TestRunner::testAuditFormatting);
        runTest("Custom Object Archival Field Handling (Condition 3)", StandalonePhase1TestRunner::testConsolidationArchival);
        runTest("Duplicate Detection on Mock Accounts", StandalonePhase1TestRunner::testDuplicateDetection);
        runTest("Data Quality Analysis & Diff Preview", StandalonePhase1TestRunner::testDataQualityService);

        long duration = System.currentTimeMillis() - startTime;
        System.out.println("======================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("======================================================================");

        if (testsFailed > 0) {
            System.exit(1);
        }
    }

    private static void runTest(String testName, Runnable testMethod) {
        testsRun++;
        try {
            testMethod.run();
            testsPassed++;
            System.out.printf("  [PASS] %-55s%n", testName);
        } catch (Throwable t) {
            testsFailed++;
            System.err.printf("  [FAIL] %-55s - Error: %s%n", testName, t.getMessage());
            t.printStackTrace(System.err);
        }
    }

    private static void assertTrue(boolean condition, String msg) {
        if (!condition) throw new AssertionError("Assertion Failed: " + msg);
    }

    private static void assertEquals(Object expected, Object actual, String msg) {
        if (expected == null && actual == null) return;
        if (expected == null || !expected.equals(actual)) {
            throw new AssertionError("Assertion Failed [" + msg + "] Expected: " + expected + ", Actual: " + actual);
        }
    }

    // --- Test Implementations ---

    private static void testJaroWinkler() {
        double exact = JaroWinklerMatcher.similarity("Acme Corp", "Acme Corp");
        assertTrue(exact == 1.0, "Exact match score should be 1.0");

        double fuzzy = JaroWinklerMatcher.similarity("Acme Global Solutions Inc", "ACME Global Solutions");
        assertTrue(fuzzy >= 0.85, "Fuzzy match score should be >= 0.85 (got " + fuzzy + ")");

        double low = JaroWinklerMatcher.similarity("Zebra Corp", "Apex Corp");
        assertTrue(low < 0.60, "Different names should have low similarity (got " + low + ")");
    }

    private static void testLevenshtein() {
        int dist = LevenshteinMatcher.distance("100 Market St", "100 Market Street");
        assertTrue(dist == 4, "Distance should be 4");

        double sim = LevenshteinMatcher.normalizedSimilarity("San Francisco", "San Francisco");
        assertTrue(sim == 1.0, "Similarity should be 1.0");
    }

    private static void testRegionalPhone() {
        // Enforce explicit: does not guess
        RegionalPhoneNormalizer.Result r1 = RegionalPhoneNormalizer.normalize("5550192834", "US", true);
        assertEquals(RegionalPhoneNormalizer.Status.UNRESOLVED_COUNTRY_CODE, r1.getStatus(), "Must not guess missing country code");

        // Configured default region US: formats to +1
        RegionalPhoneNormalizer.Result r2 = RegionalPhoneNormalizer.normalize("5550192834", "US", false);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, r2.getStatus(), "Formats with configured region");
        assertEquals("+1 (555) 019-2834", r2.getNormalizedValue(), "Formatted US string");

        // Explicit +44 UK number
        RegionalPhoneNormalizer.Result r3 = RegionalPhoneNormalizer.normalize("+44 2079460991", "US", true);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, r3.getStatus(), "Retains explicit +44");
    }

    private static void testEmailAdvisor() {
        EmailDomainAdvisor.Advice a1 = EmailDomainAdvisor.inspect("user@gmai.com");
        assertTrue(a1.isTypoDetected(), "Typo should be detected for @gmai.com");
        assertEquals("user@gmail.com", a1.getSuggestedEmail(), "Suggested email");

        EmailDomainAdvisor.Advice a2 = EmailDomainAdvisor.inspect("valid.user@gmail.com");
        assertTrue(!a2.isTypoDetected(), "Valid email should not trigger typo");
    }

    private static void testSessionTokenService() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        SessionTokenService service = new SessionTokenService(props);

        String token = service.getActiveToken();
        assertTrue(token != null && token.length() == 64, "Token must be 64 hex chars (256 bits)");
        assertTrue(service.validateToken(token), "Active token must validate");
        assertTrue(!service.validateToken("wrong-token"), "Wrong token must fail");

        // Rotation
        String rotated = service.rotateToken();
        assertTrue(!rotated.equals(token), "Rotated token must differ");
        assertTrue(service.validateToken(rotated), "New token must validate");
        assertTrue(service.validateToken(token), "Old token must validate during grace period");
    }

    private static void testAuditFormatting() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        AuditHistoryService service = new AuditHistoryService(null, props);
        List<String> ids = List.of("0018W000024fQoGQAU", "0018W000024fQoHQAU");

        String hashed = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.HASHED);
        assertTrue(!hashed.contains("0018W000024fQoGQAU"), "Hashed mode must obscure record ID");

        String pseudo = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.PSEUDONYMIZED);
        assertTrue(pseudo.contains("REC-***-GQAU"), "Pseudonymized mode should show suffix");

        String none = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.NONE);
        assertEquals("[REDACTED]", none, "None mode produces [REDACTED]");
    }

    private static void testConsolidationArchival() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        props.getConsolidation().setArchiveFieldName(null); // Condition 3 default

        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());
        MergeResolutionService service = new MergeResolutionService(props, mockData);

        List<SalesforceRecord> customRecords = mockData.queryRecords("Project_Milestone__c");
        MergeProposalDTO proposal = service.createMergeProposal("Project_Milestone__c", customRecords.get(0).getId(), customRecords);

        assertEquals(MergeProposalDTO.MergeStrategy.ATTRIBUTE_CONSOLIDATION, proposal.getMergeStrategy(), "Custom object uses consolidation");
        assertTrue(proposal.getArchiveField() == null, "Archive field must be null");
        assertTrue(!proposal.isArchivalUpdateWillBePerformed(), "Archival update must be skipped when null");

        // Standard object
        List<SalesforceRecord> accounts = mockData.queryRecords("Account");
        MergeProposalDTO acctProposal = service.createMergeProposal("Account", accounts.get(0).getId(), accounts);
        assertEquals(MergeProposalDTO.MergeStrategy.SALESFORCE_NATIVE, acctProposal.getMergeStrategy(), "Account uses native merge");
    }

    private static void testDuplicateDetection() {
        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());
        DuplicateDetectionService dupService = new DuplicateDetectionService();

        List<SalesforceRecord> accounts = mockData.queryRecords("Account");
        List<DuplicateGroupDTO> dups = dupService.detectDuplicates(accounts);

        assertTrue(!dups.isEmpty(), "Should detect duplicate clusters in synthetic accounts");
        DuplicateGroupDTO cluster = dups.get(0);
        assertTrue(cluster.getConfidenceScore() >= 70, "Cluster confidence should be >= 70%");
        assertTrue(!cluster.getMatchReasons().isEmpty(), "Cluster should provide match reasons");
    }

    private static void testExactExtensionId() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        props.getSecurity().setAllowedExtensionId("ikjppnacdcbkblmpnlaeaaofmnopgbjk");
        String expected = props.getSecurity().getExpectedOrigin();

        assertTrue(expected.equals("chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk"), "Origin must equal exact ID");
        assertTrue(!expected.equals("chrome-extension://other-malicious-extension-id"), "Must reject other extension IDs");
        assertTrue(!expected.equals("http://evil-website.com"), "Must reject web origins");
    }

    private static void testLocalPairingSecret() {
        try {
            java.nio.file.Path tempKey = java.nio.file.Files.createTempFile("test-pair-", ".key");
            try {
                LocalPairingSecretManager manager = new LocalPairingSecretManager(tempKey);
                String key = manager.getActivePairingKey();
                assertTrue(key != null && key.length() == 64, "Pairing key must be 64 hex chars");
                assertTrue(manager.validatePairingKey(key), "Valid key must validate");
                assertTrue(!manager.validatePairingKey("wrong"), "Invalid key must fail");
            } finally {
                java.nio.file.Files.deleteIfExists(tempKey);
            }
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void testAuditSecretManager() {
        try {
            java.nio.file.Path tempSecret = java.nio.file.Files.createTempFile("test-audit-sec-", ".key");
            try {
                AuditSecretManager manager = new AuditSecretManager(tempSecret);
                assertTrue(manager.isSecretPersisted(), "Secret must be persisted");
                String hmac1 = manager.computeHmacHex("0018W000024fQoGQAU");
                String hmac2 = manager.computeHmacHex("0018W000024fQoGQAU");
                assertEquals(hmac1, hmac2, "HMAC must be deterministic");
                assertTrue(hmac1.startsWith("v1:") && hmac1.length() == 19, "HMAC format must be v1: + 16 chars");

                manager.rotateSecret();
                String hmacRotated = manager.computeHmacHex("0018W000024fQoGQAU");
                assertTrue(!hmac1.equals(hmacRotated), "Rotated secret generates new hash");
            } finally {
                java.nio.file.Files.deleteIfExists(tempSecret);
            }
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void testCompensatingActionPreflight() {
        CompensatingActionService service = new CompensatingActionService();
        java.time.Instant opTime = java.time.Instant.now().minusSeconds(600);

        SalesforceRecord fresh = new SalesforceRecord("0018W000024fQoGQAU", "Acme Corp",
                java.time.Instant.now().minusSeconds(900).toString(), java.util.Map.of("Phone", "123"));
        CompensatingActionService.ReversalPreflightResult freshRes = service.validateForReversal(fresh, opTime);
        assertTrue(freshRes.isCanAttemptReversal(), "Fresh record should pass preflight");
        assertTrue(!freshRes.isConcurrentModificationDetected(), "No concurrent modification on fresh record");

        SalesforceRecord modified = new SalesforceRecord("0018W000024fQoHQAU", "Acme Corp",
                java.time.Instant.now().toString(), java.util.Map.of("Phone", "123"));
        CompensatingActionService.ReversalPreflightResult conflictRes = service.validateForReversal(modified, opTime);
        assertTrue(!conflictRes.isCanAttemptReversal(), "Concurrently modified record must halt reversal");
        assertTrue(conflictRes.isConcurrentModificationDetected(), "Concurrent modification flag must be set");
    }

    private static void testDataQualityService() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        DataQualityService dqService = new DataQualityService(props);
        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());

        List<SalesforceRecord> accounts = mockData.queryRecords("Account");
        List<CleanupPreviewDTO> previews = dqService.generateCleanupPreviews(accounts, "US", false);

        assertTrue(!previews.isEmpty(), "Should generate cleanup previews for synthetic data");
        assertTrue(previews.stream().allMatch(p -> !p.isApproved()), "All previews must default to unapproved");
    }
}
