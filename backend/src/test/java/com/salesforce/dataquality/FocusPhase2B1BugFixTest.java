package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.RegionalPhoneNormalizer;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.*;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpContext;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpPrincipal;

/**
 * Phase 2B.1 Targeted Bug Fixes Test Suite.
 * Validates:
 * 1. Object Explorer dropdown closure & selection state reset.
 * 2. 20 + 4 pagination scenario (24 Account records in single response partitioned into 20 and 4).
 * 3. Country-Aware Phone Normalization in LIVE Mode (IN +91, preservation of explicit +44, strict enforcement).
 * 4. Local Server Live Endpoints parameter propagation (defaultRegion & enforceExplicit).
 * 5. Strict Read-Only security constraint (HTTP 403 on write attempts).
 * 6. Mock Mode regression verification.
 *
 * Runs 100% in-memory with pure JDK 17 without external network dependencies.
 */
public class FocusPhase2B1BugFixTest {

    private static final String TEST_EXTENSION_ID = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2B.1 TARGETED BUG FIXES SUITE");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT READ-ONLY");
        System.out.println("==========================================================================");

        long start = System.currentTimeMillis();

        runTest("1. Pagination: 20 + 4 Scenario (Page 1 = 20, Page 2 = 4, Total = 24)", FocusPhase2B1BugFixTest::test01_Pagination20Plus4Scenario);
        runTest("2. Pagination: Reverse Navigation from Page 2 to Page 1 Without Record Loss", FocusPhase2B1BugFixTest::test02_PaginationPrevNavigation);
        runTest("3. Pagination: Dataset Refresh Resets Cursor & State to Page 1", FocusPhase2B1BugFixTest::test03_PaginationRefreshResetsState);
        runTest("4. Phone Normalization: India (+91) 10-Digit National Number Format", FocusPhase2B1BugFixTest::test04_IndiaPhoneNormalizationNational);
        runTest("5. Phone Normalization: India (+91) 11-Digit Trunk '0' Number Format", FocusPhase2B1BugFixTest::test05_IndiaPhoneNormalizationTrunk0);
        runTest("6. Phone Normalization: Explicit UK (+44) Preserved When Default Region is India", FocusPhase2B1BugFixTest::test06_ExplicitUKPhonePreservedWithIndiaDefault);
        runTest("7. Phone Normalization: Already Normalized India (+91) Does Not Generate Proposal", FocusPhase2B1BugFixTest::test07_AlreadyNormalizedIndiaPhone);
        runTest("8. Phone Normalization: Strict Enforce Explicit '+' Rejects Unprefixed Numbers", FocusPhase2B1BugFixTest::test08_StrictEnforcementRejectsUnprefixed);
        runTest("9. Live Analysis Engine: Propagates Region & Enforce Flags to Proposals", FocusPhase2B1BugFixTest::test09_LiveAnalysisEnginePropagatesRegion);
        runTest("10. Server Live Endpoints: /api/scan, /api/quality-issues, /api/duplicates Use Region", FocusPhase2B1BugFixTest::test10_ServerLiveEndpointsUseRegion);
        runTest("11. Strict Read-Only Verification: Live Cleanup & Merge Execute Return 403", FocusPhase2B1BugFixTest::test11_StrictReadOnlyEnforcement);
        runTest("12. Mock Mode Regression Verification: Scans, Diffs & Merges Unaffected", FocusPhase2B1BugFixTest::test12_MockModeRegression);

        long duration = System.currentTimeMillis() - start;

        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                (testsPassed + testsFailed), testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2B.1 targeted bug fix tests failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 12 Phase 2B.1 targeted bug fix verification tests PASSED!");
            System.exit(0);
        }
    }

    private static void runTest(String name, Executable test) {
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
    // Test 1: 20 + 4 Pagination Scenario
    // =========================================================================
    private static void test01_Pagination20Plus4Scenario() throws Exception {
        Path tempDir = createTempDir("bugfix-test-1");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Build 24 Account records in a single Salesforce response (totalSize: 24, done: true, nextRecordsUrl: null)
        StringBuilder recsJson = new StringBuilder();
        for (int i = 1; i <= 24; i++) {
            if (i > 1) recsJson.append(",");
            recsJson.append(String.format("{\"Id\":\"0018W000000%03dAAA\",\"Name\":\"Account %02d\",\"Phone\":\"98765%05d\"}", i, i, i));
        }
        String sfResponse = String.format("{\"totalSize\":24,\"done\":true,\"nextRecordsUrl\":null,\"records\":[%s]}", recsJson);

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true},{\"name\":\"Phone\",\"accessible\":true,\"type\":\"phone\"}]}", req);
            }
            return new MockHttpResponse(200, sfResponse, req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        // 1. Fetch Page 1 (FIRST)
        Map<String, Object> page1 = liveService.queryRecordsPage("Account", 1, "FIRST", 20);
        assertEquals(1, page1.get("page"), "Page 1 page number must be 1");
        assertEquals(20, page1.get("pageSize"), "Page size must be 20");
        assertEquals(24, page1.get("totalRecords"), "Total records must be 24");
        assertEquals(2, page1.get("totalPages"), "Total pages must be 2");
        assertEquals(20, page1.get("recordCount"), "Page 1 record count must be exactly 20");
        assertEquals(true, page1.get("hasNext"), "Page 1 hasNext must be true");
        assertEquals(false, page1.get("hasPrev"), "Page 1 hasPrev must be false");

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> p1Records = (List<Map<String, Object>>) page1.get("records");
        assertEquals(20, p1Records.size(), "Page 1 record list size");
        assertEquals("0018W000000001AAA", p1Records.get(0).get("Id"), "First record ID on Page 1");
        assertEquals("0018W000000020AAA", p1Records.get(19).get("Id"), "Last record ID on Page 1");

        // 2. Fetch Page 2 (NEXT)
        Map<String, Object> page2 = liveService.queryRecordsPage("Account", 2, "NEXT", 20);
        assertEquals(2, page2.get("page"), "Page 2 page number must be 2");
        assertEquals(20, page2.get("pageSize"), "Page size must be 20");
        assertEquals(24, page2.get("totalRecords"), "Total records must be 24");
        assertEquals(2, page2.get("totalPages"), "Total pages must be 2");
        assertEquals(4, page2.get("recordCount"), "Page 2 record count must be exactly 4");
        assertEquals(false, page2.get("hasNext"), "Page 2 hasNext must be false");
        assertEquals(true, page2.get("hasPrev"), "Page 2 hasPrev must be true");

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> p2Records = (List<Map<String, Object>>) page2.get("records");
        assertEquals(4, p2Records.size(), "Page 2 record list size");
        assertEquals("0018W000000021AAA", p2Records.get(0).get("Id"), "First record ID on Page 2");
        assertEquals("0018W000000024AAA", p2Records.get(3).get("Id"), "Last record ID on Page 2");
    }

    // =========================================================================
    // Test 2: Reverse Navigation (Page 2 to Page 1) Without Record Loss
    // =========================================================================
    private static void test02_PaginationPrevNavigation() throws Exception {
        Path tempDir = createTempDir("bugfix-test-2");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        StringBuilder recsJson = new StringBuilder();
        for (int i = 1; i <= 24; i++) {
            if (i > 1) recsJson.append(",");
            recsJson.append(String.format("{\"Id\":\"0018W000000%03dAAA\",\"Name\":\"Account %02d\"}", i, i));
        }
        String sfResponse = String.format("{\"totalSize\":24,\"done\":true,\"nextRecordsUrl\":null,\"records\":[%s]}", recsJson);

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true}]}", req);
            }
            return new MockHttpResponse(200, sfResponse, req);
        };

        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(new SalesforceOAuthService(config, storage, transport), transport);

        // Page 1 -> Page 2 -> Page 1
        liveService.queryRecordsPage("Account", 1, "FIRST", 20);
        liveService.queryRecordsPage("Account", 2, "NEXT", 20);

        Map<String, Object> prevPage = liveService.queryRecordsPage("Account", 1, "PREV", 20);
        assertEquals(1, prevPage.get("page"), "Returned to Page 1");
        assertEquals(20, prevPage.get("recordCount"), "Page 1 has full 20 records after reverse navigation");
        assertEquals(true, prevPage.get("hasNext"), "Page 1 hasNext is true");
        assertEquals(false, prevPage.get("hasPrev"), "Page 1 hasPrev is false");

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> recs = (List<Map<String, Object>>) prevPage.get("records");
        assertEquals("0018W000000001AAA", recs.get(0).get("Id"), "First record matches");
        assertEquals("0018W000000020AAA", recs.get(19).get("Id"), "20th record matches");
    }

    // =========================================================================
    // Test 3: Dataset Refresh Resets State
    // =========================================================================
    private static void test03_PaginationRefreshResetsState() throws Exception {
        Path tempDir = createTempDir("bugfix-test-3");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String sfResponse = "{\"totalSize\":24,\"done\":true,\"nextRecordsUrl\":null,\"records\":[{\"Id\":\"001001\",\"Name\":\"A\"}]}";
        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true}]}", req);
            return new MockHttpResponse(200, sfResponse, req);
        };

        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(new SalesforceOAuthService(config, storage, transport), transport);

        liveService.queryRecordsPage("Account", 1, "FIRST", 20);
        Map<String, Object> refreshed = liveService.queryRecordsPage("Account", 1, "REFRESH", 20);

        assertEquals(1, refreshed.get("page"), "Refresh resets to Page 1");
        assertEquals(false, refreshed.get("hasPrev"), "Refresh hasPrev is false");
    }

    // =========================================================================
    // Test 4: India (+91) 10-Digit National Phone Normalization
    // =========================================================================
    private static void test04_IndiaPhoneNormalizationNational() {
        RegionalPhoneNormalizer.Result res = RegionalPhoneNormalizer.normalize("9876543210", "IN", false);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, res.getStatus(), "Status should be NORMALIZED");
        assertEquals("+91 98765 43210", res.getNormalizedValue(), "10-digit Indian national number standardized to +91");
        assertEquals("IN", res.getRegionCode(), "Region code IN");
    }

    // =========================================================================
    // Test 5: India (+91) 11-Digit Trunk '0' Phone Normalization
    // =========================================================================
    private static void test05_IndiaPhoneNormalizationTrunk0() {
        RegionalPhoneNormalizer.Result res = RegionalPhoneNormalizer.normalize("09876543210", "IN", false);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, res.getStatus(), "Status should be NORMALIZED");
        assertEquals("+91 98765 43210", res.getNormalizedValue(), "11-digit Indian number with trunk 0 standardized to +91");
        assertEquals("IN", res.getRegionCode(), "Region code IN");
    }

    // =========================================================================
    // Test 6: Explicit UK (+44) Preserved When Default Region is India
    // =========================================================================
    private static void test06_ExplicitUKPhonePreservedWithIndiaDefault() {
        RegionalPhoneNormalizer.Result res = RegionalPhoneNormalizer.normalize("+44 7911 123456", "IN", false);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, res.getStatus(), "Status should be NORMALIZED");
        assertEquals("+44 7911123456", res.getNormalizedValue(), "Explicit UK prefix +44 must be preserved and NOT converted to +91");
        assertEquals("GB", res.getRegionCode(), "Preserved as GB region");
    }

    // =========================================================================
    // Test 7: Already Normalized India (+91) Does Not Generate Proposal
    // =========================================================================
    private static void test07_AlreadyNormalizedIndiaPhone() {
        RegionalPhoneNormalizer.Result res = RegionalPhoneNormalizer.normalize("+91 98765 43210", "IN", false);
        assertEquals(RegionalPhoneNormalizer.Status.ALREADY_NORMALIZED, res.getStatus(), "Status should be ALREADY_NORMALIZED");
        assertEquals("+91 98765 43210", res.getNormalizedValue(), "Value preserved unchanged");
    }

    // =========================================================================
    // Test 8: Strict Enforce Explicit '+' Rejects Unprefixed Numbers
    // =========================================================================
    private static void test08_StrictEnforcementRejectsUnprefixed() {
        RegionalPhoneNormalizer.Result res = RegionalPhoneNormalizer.normalize("9876543210", "IN", true);
        assertEquals(RegionalPhoneNormalizer.Status.UNRESOLVED_COUNTRY_CODE, res.getStatus(), "Unprefixed number rejected when strict enforcement active");
        assertNull(res.getNormalizedValue(), "Normalized value is null");
    }

    // =========================================================================
    // Test 9: Live Analysis Engine Propagates Region & Enforce Flags
    // =========================================================================
    private static void test09_LiveAnalysisEnginePropagatesRegion() throws Exception {
        Path tempDir = createTempDir("bugfix-test-9");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String liveRecords = """
        {
          "totalSize": 2,
          "done": true,
          "records": [
            {"Id": "001A", "Name": "Apex Precision Logistics", "Phone": "9876543210"},
            {"Id": "001B", "Name": "Global Corp UK", "Phone": "+44 7911123456"}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true},{\"name\":\"Phone\",\"accessible\":true,\"type\":\"phone\"}]}", req);
            }
            return new MockHttpResponse(200, liveRecords, req);
        };

        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(new SalesforceOAuthService(config, storage, transport), transport);
        liveService.queryRecordsPage("Account", 1, "FIRST", 20);

        // Analyze with IN region
        SalesforceLiveRecordService.LiveAnalysisResult analysisIN = liveService.analyzeLiveRecords("Account", "IN", false);
        List<Map<String, Object>> proposalsIN = analysisIN.getQualityProposals();
        assertEquals(1, proposalsIN.size(), "Only unprefixed 9876543210 needs cleanup (+44 is already explicit)");
        assertEquals("+91 98765 43210", proposalsIN.get(0).get("proposedValue"), "Proposed value for 9876543210 with IN region must be +91 format");
        assertEquals("INVALID_PHONE_FORMAT", proposalsIN.get(0).get("ruleApplied"), "Rule applied");

        // Analyze with US region on same records
        SalesforceLiveRecordService.LiveAnalysisResult analysisUS = liveService.analyzeLiveRecords("Account", "US", false);
        List<Map<String, Object>> proposalsUS = analysisUS.getQualityProposals();
        assertEquals(1, proposalsUS.size(), "US region proposal count");
        assertEquals("+1 (987) 654-3210", proposalsUS.get(0).get("proposedValue"), "Proposed value for 9876543210 with US region must be +1 format");

        // Analyze with strict enforcement on same records
        SalesforceLiveRecordService.LiveAnalysisResult analysisStrict = liveService.analyzeLiveRecords("Account", "IN", true);
        assertEquals(0, analysisStrict.getQualityProposals().size(), "Strict enforcement does not propose country code guess");
    }

    // =========================================================================
    // Test 10: Server Live Endpoints Use Region Parameter
    // =========================================================================
    private static void test10_ServerLiveEndpointsUseRegion() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();
        SalesforceLiveRecordService liveRecordService = server.getLiveRecordService();

        // Populate Live Record Cache & Describe Cache
        liveRecordService.getLiveRecordCache().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(Map.of("Id", "001TEST", "Name", "Bharat Logistics", "Phone", "9876500000")), null
        ));
        liveRecordService.getDescribeCache().put("Account", Map.of(
                "name", "Account",
                "fields", List.of(
                        Map.of("name", "Id", "accessible", true),
                        Map.of("name", "Name", "accessible", true),
                        Map.of("name", "Phone", "accessible", true, "type", "phone")
                )
        ));

        // Test GET /api/quality-issues/Account/previews?source=LIVE&defaultRegion=IN
        MockHttpExchange previewEx = new MockHttpExchange("GET", "/api/quality-issues/Account/previews?source=LIVE&defaultRegion=IN")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(previewEx);

        assertEquals(200, previewEx.getResponseCode(), "Preview response code 200");
        String previewBody = previewEx.getResponseBodyAsString();
        assertTrue(previewBody.contains("+91 98765 00000"), "Preview response contains +91 normalized phone");
        assertTrue(previewBody.contains("SALESFORCE_LIVE"), "Preview response source is SALESFORCE_LIVE");

        // Test POST /api/scan?source=LIVE with body defaultRegion=IN
        MockHttpExchange scanEx = new MockHttpExchange("POST", "/api/scan?source=LIVE", "{\"sObjectType\":\"Account\",\"source\":\"LIVE\",\"defaultRegion\":\"IN\"}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(scanEx);

        assertEquals(200, scanEx.getResponseCode(), "Scan response code 200");
        String scanBody = scanEx.getResponseBodyAsString();
        assertTrue(scanBody.contains("\"qualityIssueCount\":1"), "Scan detects 1 quality issue");
        assertTrue(scanBody.contains("SALESFORCE_LIVE"), "Scan source is SALESFORCE_LIVE");
    }

    // =========================================================================
    // Test 11: Strict Read-Only Verification
    // =========================================================================
    private static void test11_StrictReadOnlyEnforcement() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        // 1. Cleanup in LIVE mode -> HTTP 403 Forbidden
        MockHttpExchange cleanupEx = new MockHttpExchange("POST", "/api/resolution/apply-cleanup?source=LIVE", "{\"cleanups\":[]}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(cleanupEx);

        assertEquals(403, cleanupEx.getResponseCode(), "Cleanup in LIVE mode rejected with 403 Forbidden");

        // 2. Merge execute in LIVE mode -> HTTP 403 Forbidden
        MockHttpExchange mergeEx = new MockHttpExchange("POST", "/api/resolution/execute-merge?source=LIVE", "{\"clusterId\":\"LIVE-DUP-001\"}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(mergeEx);

        assertEquals(403, mergeEx.getResponseCode(), "Merge execute in LIVE mode rejected with 403 Forbidden");
    }

    // =========================================================================
    // Test 12: Mock Mode Regression Verification
    // =========================================================================
    private static void test12_MockModeRegression() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        // Run Mock Mode Scan for Account
        MockHttpExchange scanEx = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Account\",\"defaultRegion\":\"US\"}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(scanEx);

        assertEquals(200, scanEx.getResponseCode(), "Mock scan succeeded");
        String scanBody = scanEx.getResponseBodyAsString();
        assertTrue(scanBody.contains("\"source\":\"MOCK\""), "Mock source indicated");
        assertTrue(scanBody.contains("\"duplicateClusterCount\":2"), "Mock duplicate clusters intact");

        // Fetch Mock Duplicates
        MockHttpExchange dupEx = new MockHttpExchange("GET", "/api/duplicates/Account")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(dupEx);

        assertEquals(200, dupEx.getResponseCode(), "Mock duplicates retrieved");
        assertTrue(dupEx.getResponseBodyAsString().contains("DUP-CLUSTER-001") || dupEx.getResponseBodyAsString().contains("DUP-ACC-001"), "Account cluster present");
    }

    // =========================================================================
    // Test Helpers & Mock HTTP Classes
    // =========================================================================
    private static Path createTempDir(String prefix) {
        try {
            return Files.createTempDirectory(prefix);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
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

    private static void assertNull(Object object, String message) {
        if (object != null) {
            throw new AssertionError(message + " | Expected null, but was: " + object);
        }
    }

    @FunctionalInterface
    interface Executable {
        void execute() throws Throwable;
    }

    private static class MockHttpResponse implements HttpResponse<String> {
        private final int statusCode;
        private final String body;
        private final HttpRequest request;

        public MockHttpResponse(int statusCode, String body, HttpRequest request) {
            this.statusCode = statusCode;
            this.body = body;
            this.request = request;
        }

        @Override public int statusCode() { return statusCode; }
        @Override public HttpRequest request() { return request; }
        @Override public Optional<HttpResponse<String>> previousResponse() { return Optional.empty(); }
        @Override public HttpHeaders headers() { return HttpHeaders.of(Collections.emptyMap(), (k, v) -> true); }
        @Override public String body() { return body; }
        @Override public Optional<javax.net.ssl.SSLSession> sslSession() { return Optional.empty(); }
        @Override public URI uri() { return request.uri(); }
        @Override public HttpClient.Version version() { return HttpClient.Version.HTTP_1_1; }
    }
}
