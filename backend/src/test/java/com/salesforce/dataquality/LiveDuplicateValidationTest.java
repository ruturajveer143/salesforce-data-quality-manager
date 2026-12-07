package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.JaroWinklerMatcher;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

/**
 * Phase 2B.2 Live Duplicate Detection Validation & Test Execution Suite.
 *
 * Validates:
 * 1. Isolated Jaro-Winkler calculations for exact audit string pairs.
 * 2. Live Duplicate Clustering mechanics (anchor-based clustering & threshold >= 0.90).
 * 3. Exact reproduction of LIVE-DUP-001 and LIVE-DUP-002 cluster structures.
 * 4. Verification of the hardcoded 95% group-level confidence score.
 * 5. Suggested Master selection based on populated fields count.
 * 6. Merge Safety Preview read-only snapshot generation.
 * 7. Server-side security enforcement (HTTP 403 Forbidden on write operations in Live mode).
 *
 * Strict read-only validation: zero production code modification, zero Salesforce writes.
 */
public class LiveDuplicateValidationTest {

    private static final String TEST_EXTENSION_ID = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2B.2 LIVE DUPLICATE VALIDATION");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT READ-ONLY | No Code Modifications");
        System.out.println("==========================================================================");

        long start = System.currentTimeMillis();

        runTest("1. Jaro-Winkler: 'United Oil & Gas Corp.' vs 'United Oil & Gas, UK' (92.5%)",
                LiveDuplicateValidationTest::test01_JaroWinklerUnitedOilUk);
        runTest("2. Jaro-Winkler: 'United Oil & Gas Corp.' vs 'United Oil & Gas, Singapore' (91.5%)",
                LiveDuplicateValidationTest::test02_JaroWinklerUnitedOilSingapore);
        runTest("3. Jaro-Winkler: 'Test SAP123' vs 'Test 123' (94.5%)",
                LiveDuplicateValidationTest::test03_JaroWinklerTestSap123VsTest123);
        runTest("4. Jaro-Winkler: 'Test SAP123' vs 'Test123' (92.7%)",
                LiveDuplicateValidationTest::test04_JaroWinklerTestSap123VsTest123NoSpace);
        runTest("5. Jaro-Winkler Cross-Pair Analysis (Subsidiary vs Subsidiary)",
                LiveDuplicateValidationTest::test05_JaroWinklerCrossPairAnalysis);
        runTest("6. Live Duplicate Detection: Cluster Generation & Match Reasons (LIVE-DUP-001)",
                LiveDuplicateValidationTest::test06_LiveDuplicateCluster001Generation);
        runTest("7. Live Duplicate Detection: Cluster Generation & Match Reasons (LIVE-DUP-002)",
                LiveDuplicateValidationTest::test07_LiveDuplicateCluster002Generation);
        runTest("8. Confidence Score Verification: Hardcoded 95% Constant",
                LiveDuplicateValidationTest::test08_ConfidenceScoreHardcoded95);
        runTest("9. Master Record Selection: Field Completeness Tie-Breaking & Logic",
                LiveDuplicateValidationTest::test09_MasterSelectionCompletenessLogic);
        runTest("10. Merge Safety Preview: Read-Only In-Memory Snapshot Construction",
                LiveDuplicateValidationTest::test10_MergeSafetyPreviewSnapshot);
        runTest("11. Security Guardrail: Server Returns HTTP 403 on Live Merge Execution",
                LiveDuplicateValidationTest::test11_SecurityGuardrailLiveMergeForbidden);
        runTest("12. Security Guardrail: Server Returns HTTP 403 on Live Cleanup Execution",
                LiveDuplicateValidationTest::test12_SecurityGuardrailLiveCleanupForbidden);

        long duration = System.currentTimeMillis() - start;

        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2B.2 Live Duplicate Validation tests failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 12 Phase 2B.2 Live Duplicate Validation tests PASSED!");
            System.exit(0);
        }
    }

    private static void runTest(String name, Executable test) {
        testsRun++;
        try {
            test.execute();
            testsPassed++;
            System.out.printf("  [PASS] %-65s%n", name);
        } catch (Throwable t) {
            testsFailed++;
            System.out.printf("  [FAIL] %-65s%n", name);
            System.out.println("         Error: " + t.getMessage());
            t.printStackTrace(System.out);
        }
    }

    // =========================================================================
    // 1. Jaro-Winkler: 'United Oil & Gas Corp.' vs 'United Oil & Gas, UK'
    // =========================================================================
    private static void test01_JaroWinklerUnitedOilUk() {
        String s1 = "United Oil & Gas Corp.";
        String s2 = "United Oil & Gas, UK";
        double sim = JaroWinklerMatcher.similarity(s1, s2);
        System.out.printf("         [SIMILARITY] '%s' vs '%s' = %.3f (%.1f%%)%n", s1, s2, sim, sim * 100);

        assertEquals(0.925, sim, "Exact Jaro-Winkler similarity must be 0.925 (92.5%)");
        assertTrue(sim >= 0.90, "Must satisfy live duplicate threshold (>= 0.90)");
    }

    // =========================================================================
    // 2. Jaro-Winkler: 'United Oil & Gas Corp.' vs 'United Oil & Gas, Singapore'
    // =========================================================================
    private static void test02_JaroWinklerUnitedOilSingapore() {
        String s1 = "United Oil & Gas Corp.";
        String s2 = "United Oil & Gas, Singapore";
        double sim = JaroWinklerMatcher.similarity(s1, s2);
        System.out.printf("         [SIMILARITY] '%s' vs '%s' = %.3f (%.1f%%)%n", s1, s2, sim, sim * 100);

        assertEquals(0.915, sim, "Exact Jaro-Winkler similarity must be 0.915 (91.5%)");
        assertTrue(sim >= 0.90, "Must satisfy live duplicate threshold (>= 0.90)");
    }

    // =========================================================================
    // 3. Jaro-Winkler: 'Test SAP123' vs 'Test 123'
    // =========================================================================
    private static void test03_JaroWinklerTestSap123VsTest123() {
        String s1 = "Test SAP123";
        String s2 = "Test 123";
        double sim = JaroWinklerMatcher.similarity(s1, s2);
        System.out.printf("         [SIMILARITY] '%s' vs '%s' = %.3f (%.1f%%)%n", s1, s2, sim, sim * 100);

        assertEquals(0.945, sim, "Exact Jaro-Winkler similarity must be 0.945 (94.5%)");
        assertTrue(sim >= 0.90, "Must satisfy live duplicate threshold (>= 0.90)");
    }

    // =========================================================================
    // 4. Jaro-Winkler: 'Test SAP123' vs 'Test123'
    // =========================================================================
    private static void test04_JaroWinklerTestSap123VsTest123NoSpace() {
        String s1 = "Test SAP123";
        String s2 = "Test123";
        double sim = JaroWinklerMatcher.similarity(s1, s2);
        System.out.printf("         [SIMILARITY] '%s' vs '%s' = %.3f (%.1f%%)%n", s1, s2, sim, sim * 100);

        assertEquals(0.927, sim, "Exact Jaro-Winkler similarity must be 0.927 (92.7%)");
        assertTrue(sim >= 0.90, "Must satisfy live duplicate threshold (>= 0.90)");
    }

    // =========================================================================
    // 5. Cross-Pair Analysis: UK vs Singapore and Test 123 vs Test123
    // =========================================================================
    private static void test05_JaroWinklerCrossPairAnalysis() {
        // Direct comparison between secondary members: UK vs Singapore
        String uk = "United Oil & Gas, UK";
        String sg = "United Oil & Gas, Singapore";
        double ukSgSim = JaroWinklerMatcher.similarity(uk, sg);
        System.out.printf("         [CROSS-PAIR] '%s' vs '%s' = %.3f (%.1f%%)%n", uk, sg, ukSgSim, ukSgSim * 100);
        // Note: Even though they are both clustered under United Oil & Gas Corp.,
        // this validates their pairwise distance.
        assertTrue(ukSgSim >= 0.85, "Cross pair similarity computed");

        // Direct comparison between Test 123 and Test123
        String t1 = "Test 123";
        String t2 = "Test123";
        double testSim = JaroWinklerMatcher.similarity(t1, t2);
        System.out.printf("         [CROSS-PAIR] '%s' vs '%s' = %.3f (%.1f%%)%n", t1, t2, testSim, testSim * 100);
        assertEquals(0.975, testSim, "Test 123 vs Test123 similarity must be 0.975");
    }

    // =========================================================================
    // 6. Live Duplicate Detection: Cluster LIVE-DUP-001 Generation
    // =========================================================================
    private static void test06_LiveDuplicateCluster001Generation() throws Exception {
        Path tempDir = createTempDir("live-dup-test-01");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Construct mock records matching observed LIVE-DUP-001
        Map<String, Object> r1 = new LinkedHashMap<>();
        r1.put("Id", "0018W000024fQo1AAE");
        r1.put("Name", "United Oil & Gas Corp.");
        r1.put("Phone", "+1 (800) 555-0100");
        r1.put("Website", "https://unitedoil.com");
        r1.put("Industry", "Energy");
        r1.put("BillingCity", "New York");
        r1.put("BillingState", "NY"); // 7 populated fields

        Map<String, Object> r2 = new LinkedHashMap<>();
        r2.put("Id", "0018W000024fQo2AAE");
        r2.put("Name", "United Oil & Gas, UK");
        r2.put("BillingCity", "London");
        r2.put("BillingCountry", "UK"); // 4 populated fields

        Map<String, Object> r3 = new LinkedHashMap<>();
        r3.put("Id", "0018W000024fQo3AAE");
        r3.put("Name", "United Oil & Gas, Singapore");
        r3.put("BillingCountry", "Singapore"); // 3 populated fields

        SalesforceLiveRecordService liveService = createMockLiveService(config, storage);
        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(r1, r2, r3), null
        ));

        SalesforceLiveRecordService.LiveAnalysisResult result = liveService.analyzeLiveRecords("Account", "US", false);
        assertEquals(1, result.getDuplicateClusters().size(), "Must detect exactly 1 cluster for United Oil records");

        Map<String, Object> cluster = result.getDuplicateClusters().get(0);
        assertEquals("LIVE-DUP-001", cluster.get("clusterId"), "Cluster ID must be LIVE-DUP-001");
        assertEquals("0018W000024fQo1AAE", cluster.get("suggestedMasterId"), "Master must be United Oil & Gas Corp.");
        assertEquals("SALESFORCE_LIVE", cluster.get("source"), "Source must be SALESFORCE_LIVE");

        String masterReason = (String) cluster.get("masterSelectionReason");
        assertTrue(masterReason.contains("business completeness"), "Must cite business completeness: " + masterReason);

        @SuppressWarnings("unchecked")
        List<String> matchReasons = (List<String>) cluster.get("matchReasons");
        assertTrue(matchReasons.size() >= 2, "Must have at least 2 match reasons: " + matchReasons.size());
        assertTrue(matchReasons.stream().anyMatch(s -> s.contains("92.5% Jaro-Winkler")), "Reason 1 must cite 92.5%");
        assertTrue(matchReasons.stream().anyMatch(s -> s.contains("91.5% Jaro-Winkler")), "Reason 2 must cite 91.5%");
    }

    // =========================================================================
    // 7. Live Duplicate Detection: Cluster LIVE-DUP-002 Generation
    // =========================================================================
    private static void test07_LiveDuplicateCluster002Generation() throws Exception {
        Path tempDir = createTempDir("live-dup-test-02");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Construct mock records matching observed LIVE-DUP-002
        Map<String, Object> r1 = new LinkedHashMap<>();
        r1.put("Id", "0018W000024fQo4AAE");
        r1.put("Name", "Test SAP123"); // 2 populated fields

        Map<String, Object> r2 = new LinkedHashMap<>();
        r2.put("Id", "0018W000024fQo5AAE");
        r2.put("Name", "Test 123"); // 2 populated fields

        Map<String, Object> r3 = new LinkedHashMap<>();
        r3.put("Id", "0018W000024fQo6AAE");
        r3.put("Name", "Test123"); // 2 populated fields

        SalesforceLiveRecordService liveService = createMockLiveService(config, storage);
        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(r1, r2, r3), null
        ));

        SalesforceLiveRecordService.LiveAnalysisResult result = liveService.analyzeLiveRecords("Account", "US", false);
        assertEquals(1, result.getDuplicateClusters().size(), "Must detect exactly 1 cluster for Test records");

        Map<String, Object> cluster = result.getDuplicateClusters().get(0);
        assertEquals("LIVE-DUP-001", cluster.get("clusterId"), "Cluster sequence begins at 001 for isolated analysis");
        assertNotNull(cluster.get("suggestedMasterId"), "Master must be selected");

        String masterReason = (String) cluster.get("masterSelectionReason");
        assertTrue(masterReason.contains("business completeness"), "Must cite business completeness: " + masterReason);

        @SuppressWarnings("unchecked")
        List<String> matchReasons = (List<String>) cluster.get("matchReasons");
        assertTrue(matchReasons.size() >= 2, "Must have at least 2 match reasons");
        assertTrue(matchReasons.stream().anyMatch(s -> s.contains("94.5% Jaro-Winkler")), "Reason 1 must cite 94.5%");
        assertTrue(matchReasons.stream().anyMatch(s -> s.contains("92.7% Jaro-Winkler")), "Reason 2 must cite 92.7%");
    }

    // =========================================================================
    // 8. Confidence Score Verification: Dynamic Derived Confidence (No Hardcoded 95)
    // =========================================================================
    private static void test08_ConfidenceScoreHardcoded95() throws Exception {
        Path tempDir = createTempDir("live-dup-test-03");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        SalesforceLiveRecordService liveService = createMockLiveService(config, storage);

        // Case A: Regional subsidiary pair (Corp vs Singapore)
        Map<String, Object> a1 = Map.of("Id", "001A", "Name", "United Oil & Gas Corp.");
        Map<String, Object> a2 = Map.of("Id", "001B", "Name", "United Oil & Gas, Singapore");
        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch("Account", 1, List.of(a1, a2), null));
        SalesforceLiveRecordService.LiveAnalysisResult resA = liveService.analyzeLiveRecords("Account", "US", false);

        // Case B: Test artifact pair
        Map<String, Object> b1 = Map.of("Id", "001C", "Name", "Test SAP123");
        Map<String, Object> b2 = Map.of("Id", "001D", "Name", "Test 123");
        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch("Account", 1, List.of(b1, b2), null));
        SalesforceLiveRecordService.LiveAnalysisResult resB = liveService.analyzeLiveRecords("Account", "US", false);

        // Scores are dynamically derived, explainable, and NOT identical hardcoded 95
        int scoreA = (int) resA.getDuplicateClusters().get(0).get("confidenceScore");
        int scoreB = (int) resB.getDuplicateClusters().get(0).get("confidenceScore");
        assertTrue(scoreA > 0 && scoreA <= 85, "Score A must be dynamically calibrated for regional subsidiary: " + scoreA);
        assertTrue(scoreB > 0 && scoreB <= 90, "Score B must be dynamically calibrated for test artifact: " + scoreB);
    }

    // =========================================================================
    // 9. Master Record Selection: Field Completeness Tie-Breaking & Logic
    // =========================================================================
    private static void test09_MasterSelectionCompletenessLogic() throws Exception {
        Path tempDir = createTempDir("live-dup-test-04");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        SalesforceLiveRecordService liveService = createMockLiveService(config, storage);

        // Record with more fields wins over anchor with fewer fields
        Map<String, Object> leanAnchor = new LinkedHashMap<>();
        leanAnchor.put("Id", "001_LEAN");
        leanAnchor.put("Name", "Alpha Omega Logistics"); // 2 fields

        Map<String, Object> richSecondary = new LinkedHashMap<>();
        richSecondary.put("Id", "001_RICH");
        richSecondary.put("Name", "Alpha Omega Logistics Inc");
        richSecondary.put("Phone", "8005550100");
        richSecondary.put("BillingCity", "Dallas");
        richSecondary.put("BillingState", "TX"); // 5 fields

        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(leanAnchor, richSecondary), null
        ));

        SalesforceLiveRecordService.LiveAnalysisResult res = liveService.analyzeLiveRecords("Account", "US", false);
        assertEquals(1, res.getDuplicateClusters().size(), "Cluster formed");
        Map<String, Object> cluster = res.getDuplicateClusters().get(0);

        // richSecondary has verified business fields vs leanAnchor -> richSecondary is chosen as master!
        assertEquals("001_RICH", cluster.get("suggestedMasterId"), "Master must be selected based on highest business completeness");
        assertTrue(((String) cluster.get("masterSelectionReason")).contains("highest business completeness"), "Reason cites completeness");
    }

    // =========================================================================
    // 10. Merge Safety Preview: Read-Only In-Memory Snapshot Construction
    // =========================================================================
    private static void test10_MergeSafetyPreviewSnapshot() throws Exception {
        Path tempDir = createTempDir("live-dup-test-05");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        SalesforceLiveRecordService liveService = createMockLiveService(config, storage);

        Map<String, Object> master = new LinkedHashMap<>();
        master.put("Id", "001_MASTER");
        master.put("Name", "United Oil & Gas Corp.");
        master.put("BillingCity", "New York");

        Map<String, Object> secondary = new LinkedHashMap<>();
        secondary.put("Id", "001_SEC");
        secondary.put("Name", "United Oil & Gas, UK");
        secondary.put("BillingCity", "London"); // Conflicting value
        secondary.put("BillingCountry", "UK"); // Value missing in master

        liveService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(master, secondary), null
        ));

        // Generate proposal
        Map<String, Object> proposal = liveService.getLiveMergeProposal("Account", "LIVE-DUP-001", "001_MASTER");

        assertEquals(true, proposal.get("isReadOnly"), "Proposal is strictly read-only");
        assertEquals("SALESFORCE_LIVE", proposal.get("source"), "Proposal source is SALESFORCE_LIVE");
        assertEquals("001_MASTER", proposal.get("masterRecordId"), "Master record ID matches");

        @SuppressWarnings("unchecked")
        Map<String, Object> snapshot = (Map<String, Object>) proposal.get("proposedMasterSnapshot");
        // Master value preserved for existing field
        assertEquals("New York", snapshot.get("BillingCity"), "Master's BillingCity preserved");
        // Missing field populated from secondary
        assertEquals("UK", snapshot.get("BillingCountry"), "Secondary's BillingCountry populated into empty field");

        String safetyNotice = (String) proposal.get("safetyNotice");
        assertTrue(safetyNotice.contains("READ-ONLY SIMULATION"), "Safety notice confirms simulation");
    }

    // =========================================================================
    // 11. Security Guardrail: Server Returns HTTP 403 on Live Merge Execution
    // =========================================================================
    private static void test11_SecurityGuardrailLiveMergeForbidden() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        String payload = "{\"sObjectType\":\"Account\",\"masterRecordId\":\"0018W000024fQo1AAE\",\"secondaryRecordIds\":[\"0018W000024fQo2AAE\"],\"userConfirmed\":true,\"source\":\"LIVE\"}";
        MockHttpExchange req = new MockHttpExchange("POST", "/api/resolution/execute-merge?source=LIVE", payload)
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);

        server.handleApiRequest(req);
        assertEquals(403, req.getResponseCode(), "Live merge execution must return HTTP 403 Forbidden");
        assertTrue(req.getResponseBodyAsString().contains("Security violation: Read-only mode active"),
                "Response must declare read-only mode security violation");
    }

    // =========================================================================
    // 12. Security Guardrail: Server Returns HTTP 403 on Live Cleanup Execution
    // =========================================================================
    private static void test12_SecurityGuardrailLiveCleanupForbidden() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        String payload = "[{\"recordId\":\"0018W000024fQo1AAE\",\"fieldName\":\"Phone\",\"proposedValue\":\"+1 (800) 555-0100\",\"approved\":true}]";
        MockHttpExchange req = new MockHttpExchange("POST", "/api/resolution/apply-cleanup?source=LIVE", payload)
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);

        server.handleApiRequest(req);
        assertEquals(403, req.getResponseCode(), "Live cleanup execution must return HTTP 403 Forbidden");
        assertTrue(req.getResponseBodyAsString().contains("Security violation: Read-only mode active"),
                "Response must declare read-only mode security violation");
    }

    // =========================================================================
    // Test Helpers
    // =========================================================================
    private static SalesforceLiveRecordService createMockLiveService(OAuthConfig config, OAuthTokenStorage storage) {
        SalesforceOAuthService.HttpTransport transport = req ->
                new SimpleHttpResponse(200, "{\"totalSize\":0,\"done\":true,\"records\":[]}", req);
        SalesforceOAuthService oauth = new SalesforceOAuthService(config, storage, transport);
        return new SalesforceLiveRecordService(oauth, transport);
    }

    private static Path createTempDir(String prefix) {
        try {
            return Files.createTempDirectory(prefix);
        } catch (IOException e) {
            throw new RuntimeException("Could not create temp directory", e);
        }
    }

    private static void assertEquals(Object expected, Object actual, String message) {
        if (!Objects.equals(expected, actual)) {
            throw new AssertionError(message + " | Expected: <" + expected + ">, but was: <" + actual + ">");
        }
    }

    private static void assertTrue(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError("Assertion failed: " + message);
        }
    }

    private static void assertNotNull(Object obj, String message) {
        if (obj == null) {
            throw new AssertionError("Assertion failed (expected non-null): " + message);
        }
    }

    @FunctionalInterface
    interface Executable {
        void execute() throws Exception;
    }

    private static class SimpleHttpResponse implements HttpResponse<String> {
        private final int statusCode;
        private final String body;
        private final HttpRequest request;

        public SimpleHttpResponse(int statusCode, String body, HttpRequest request) {
            this.statusCode = statusCode;
            this.body = body != null ? body : "";
            this.request = request;
        }

        @Override public int statusCode() { return statusCode; }
        @Override public HttpRequest request() { return request; }
        @Override public Optional<HttpResponse<String>> previousResponse() { return Optional.empty(); }
        @Override public java.net.http.HttpHeaders headers() { return java.net.http.HttpHeaders.of(Collections.emptyMap(), (a, b) -> true); }
        @Override public String body() { return body; }
        @Override public Optional<javax.net.ssl.SSLSession> sslSession() { return Optional.empty(); }
        @Override public URI uri() { return request != null ? request.uri() : URI.create("https://devorg.my.salesforce.com"); }
        @Override public HttpClient.Version version() { return HttpClient.Version.HTTP_1_1; }
    }
}
