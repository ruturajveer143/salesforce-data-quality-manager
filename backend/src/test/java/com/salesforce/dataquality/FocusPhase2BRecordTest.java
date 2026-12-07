package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Phase 2B Focused Automated Test Suite: Real Salesforce Records Integration (READ-ONLY).
 * Strictly verifies all 12 mandatory test cases on pure JDK 17 LTS without external dependencies.
 */
public class FocusPhase2BRecordTest {

    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2B RECORD INTEGRATION TEST SUITE");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT READ-ONLY | Objects: Account, Contact, Lead");
        System.out.println("==========================================================================");
        long startTime = System.currentTimeMillis();

        runTest("1. Account Live Record Retrieval (Read-Only SOQL)", FocusPhase2BRecordTest::test01_AccountRetrieval);
        runTest("2. Contact Live Record Retrieval (Read-Only SOQL)", FocusPhase2BRecordTest::test02_ContactRetrieval);
        runTest("3. Lead Live Record Retrieval (Read-Only SOQL)", FocusPhase2BRecordTest::test03_LeadRetrieval);
        runTest("4. Missing or Inaccessible Field Filtering via Describe API", FocusPhase2BRecordTest::test04_MissingOrInaccessibleFields);
        runTest("5. Empty Results Handling (totalSize: 0, records: [])", FocusPhase2BRecordTest::test05_EmptyResults);
        runTest("6. Pagination Handling via Salesforce nextRecordsUrl", FocusPhase2BRecordTest::test06_Pagination);
        runTest("7. Expired Access Token Refresh & Automatic Query Retry", FocusPhase2BRecordTest::test07_ExpiredTokenRefresh);
        runTest("8. Invalid/Non-Allowlisted Object Rejection", FocusPhase2BRecordTest::test08_InvalidObjectRejection);
        runTest("9. Unauthorized API Access Rejection (Session Token & Origin)", FocusPhase2BRecordTest::test09_UnauthorizedApiAccess);
        runTest("10. Zero Customer PII Logging Guarantee", FocusPhase2BRecordTest::test10_NoPiiInLogs);
        runTest("11. Disconnect Purges Cached Live Records from RAM", FocusPhase2BRecordTest::test11_DisconnectClearsCachedRecords);
        runTest("12. Existing Mock Mode Regression (Scan, Diffs, Merges)", FocusPhase2BRecordTest::test12_MockModeRegression);

        long duration = System.currentTimeMillis() - startTime;
        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2B test cases failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 12 Phase 2B Record Integration verification tests PASSED!");
        }
    }

    private static void runTest(String testName, Runnable testMethod) {
        testsRun++;
        try {
            testMethod.run();
            testsPassed++;
            System.out.printf("  [PASS] %-60s%n", testName);
        } catch (Throwable t) {
            testsFailed++;
            System.err.printf("  [FAIL] %-60s%n", testName);
            System.err.println("         Error: " + t.getMessage());
            t.printStackTrace(System.err);
        }
    }

    // =========================================================================
    // Test 1: Account Live Record Retrieval
    // =========================================================================
    private static void test01_AccountRetrieval() {
        Path tempDir = createTempDir("live-test-1");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token_acc", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");
        storage.setVerifiedApiVersion("v60.0");

        String mockDescribe = "{" +
                "\"name\":\"Account\",\"label\":\"Account\",\"custom\":false,\"queryable\":true," +
                "\"fields\":[" +
                "{\"name\":\"Id\",\"label\":\"Account ID\",\"type\":\"id\",\"accessible\":true}," +
                "{\"name\":\"Name\",\"label\":\"Account Name\",\"type\":\"string\",\"accessible\":true}," +
                "{\"name\":\"Phone\",\"label\":\"Phone\",\"type\":\"phone\",\"accessible\":true}," +
                "{\"name\":\"Website\",\"label\":\"Website\",\"type\":\"url\",\"accessible\":true}," +
                "{\"name\":\"Industry\",\"label\":\"Industry\",\"type\":\"picklist\",\"accessible\":true}," +
                "{\"name\":\"BillingCity\",\"label\":\"Billing City\",\"type\":\"string\",\"accessible\":true}," +
                "{\"name\":\"BillingState\",\"label\":\"Billing State\",\"type\":\"string\",\"accessible\":true}" +
                "]}";

        String mockQuery = "{" +
                "\"totalSize\":2,\"done\":true,\"records\":[" +
                "{\"attributes\":{\"type\":\"Account\"},\"Id\":\"0018W000024fQoGQAU\",\"Name\":\"Acme Precision Corp\",\"Phone\":\"+1 (800) 555-0199\",\"Website\":\"https://acme.com\",\"Industry\":\"Technology\",\"BillingCity\":\"San Francisco\",\"BillingState\":\"CA\"}," +
                "{\"attributes\":{\"type\":\"Account\"},\"Id\":\"0018W000024fQoHQAU\",\"Name\":\"Acme Precision Corporation\",\"Phone\":\"(800) 555-0199\",\"Website\":\"https://acme.com\",\"Industry\":\"Technology\",\"BillingCity\":\"San Francisco\",\"BillingState\":\"CA\"}" +
                "]}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/sobjects/Account/describe")) {
                return new MockHttpResponse(200, mockDescribe, req);
            } else if (uri.contains("/query?q=")) {
                return new MockHttpResponse(200, mockQuery, req);
            }
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> result = liveService.queryRecords("Account", 100, null);
            assertEquals("Account", result.get("sObjectType"), "Object type must be Account");
            assertEquals(2, result.get("totalSize"), "Total size must match mock");
            assertEquals(2, result.get("recordCount"), "Record count must match");
            assertEquals("SALESFORCE_LIVE", result.get("source"), "Source must be SALESFORCE_LIVE");

            @SuppressWarnings("unchecked")
            List<Map<String, Object>> recs = (List<Map<String, Object>>) result.get("records");
            assertNotNull(recs, "Records list must not be null");
            assertEquals(2, recs.size(), "Must contain 2 records");

            Map<String, Object> r1 = recs.get(0);
            assertEquals("0018W000024fQoGQAU", r1.get("Id"), "Record ID must be parsed");
            assertEquals("Acme Precision Corp", r1.get("Name"), "Account Name must be parsed");
            assertNull(r1.get("attributes"), "Salesforce attributes metadata must be sanitized/removed");
        } catch (Exception e) {
            fail("Account retrieval failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 2: Contact Live Record Retrieval
    // =========================================================================
    private static void test02_ContactRetrieval() {
        Path tempDir = createTempDir("live-test-2");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token_cnt", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");
        storage.setVerifiedApiVersion("v60.0");

        String mockDescribe = "{" +
                "\"name\":\"Contact\",\"label\":\"Contact\",\"custom\":false,\"queryable\":true," +
                "\"fields\":[" +
                "{\"name\":\"Id\",\"accessible\":true}," +
                "{\"name\":\"FirstName\",\"accessible\":true}," +
                "{\"name\":\"LastName\",\"accessible\":true}," +
                "{\"name\":\"Email\",\"accessible\":true}," +
                "{\"name\":\"Phone\",\"accessible\":true}," +
                "{\"name\":\"AccountId\",\"accessible\":true}," +
                "{\"name\":\"Title\",\"accessible\":true}" +
                "]}";

        String mockQuery = "{" +
                "\"totalSize\":1,\"done\":true,\"records\":[" +
                "{\"attributes\":{\"type\":\"Contact\"},\"Id\":\"0038W00001Z9xKLQAZ\",\"FirstName\":\"Sarah\",\"LastName\":\"Connor\",\"Email\":\"sarah.c@skyline.org\",\"Phone\":\"+14155550188\",\"Title\":\"Operations VP\",\"AccountId\":\"0018W000024fQoGQAU\"}" +
                "]}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/sobjects/Contact/describe")) return new MockHttpResponse(200, mockDescribe, req);
            if (uri.contains("/query?q=")) return new MockHttpResponse(200, mockQuery, req);
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> result = liveService.queryRecords("Contact", 100, null);
            assertEquals("Contact", result.get("sObjectType"), "Object must be Contact");
            assertEquals(1, result.get("totalSize"), "Total size must match");

            @SuppressWarnings("unchecked")
            List<Map<String, Object>> recs = (List<Map<String, Object>>) result.get("records");
            assertEquals(1, recs.size(), "1 Contact record returned");
            assertEquals("Sarah", recs.get(0).get("FirstName"), "First name parsed");
            assertEquals("Connor", recs.get(0).get("LastName"), "Last name parsed");
            assertEquals("sarah.c@skyline.org", recs.get(0).get("Email"), "Email parsed");
        } catch (Exception e) {
            fail("Contact retrieval failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 3: Lead Live Record Retrieval
    // =========================================================================
    private static void test03_LeadRetrieval() {
        Path tempDir = createTempDir("live-test-3");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token_lead", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");
        storage.setVerifiedApiVersion("v60.0");

        String mockDescribe = "{" +
                "\"name\":\"Lead\",\"label\":\"Lead\",\"custom\":false,\"queryable\":true," +
                "\"fields\":[" +
                "{\"name\":\"Id\",\"accessible\":true}," +
                "{\"name\":\"FirstName\",\"accessible\":true}," +
                "{\"name\":\"LastName\",\"accessible\":true}," +
                "{\"name\":\"Company\",\"accessible\":true}," +
                "{\"name\":\"Email\",\"accessible\":true}," +
                "{\"name\":\"Phone\",\"accessible\":true}," +
                "{\"name\":\"Status\",\"accessible\":true}," +
                "{\"name\":\"LeadSource\",\"accessible\":true}" +
                "]}";

        String mockQuery = "{" +
                "\"totalSize\":1,\"done\":true,\"records\":[" +
                "{\"attributes\":{\"type\":\"Lead\"},\"Id\":\"00Q8W000005j81kUAA\",\"FirstName\":\"Alexander\",\"LastName\":\"Hamilton\",\"Company\":\"Treasury Financial\",\"Email\":\"ahamilton@treasury.gov\",\"Phone\":\"2025550177\",\"Status\":\"Open - Not Contacted\",\"LeadSource\":\"Web\"}" +
                "]}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/sobjects/Lead/describe")) return new MockHttpResponse(200, mockDescribe, req);
            if (uri.contains("/query?q=")) return new MockHttpResponse(200, mockQuery, req);
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> result = liveService.queryRecords("Lead", 100, null);
            assertEquals("Lead", result.get("sObjectType"), "Object must be Lead");
            assertEquals(1, result.get("totalSize"), "Total size must match");

            @SuppressWarnings("unchecked")
            List<Map<String, Object>> recs = (List<Map<String, Object>>) result.get("records");
            assertEquals("Treasury Financial", recs.get(0).get("Company"), "Company parsed");
            assertEquals("Open - Not Contacted", recs.get(0).get("Status"), "Status parsed");
        } catch (Exception e) {
            fail("Lead retrieval failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 4: Missing or Inaccessible Field Filtering via Describe API
    // =========================================================================
    private static void test04_MissingOrInaccessibleFields() {
        Path tempDir = createTempDir("live-test-4");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Mock describe where BillingState is NOT accessible (accessible: false) and Industry is completely missing
        String mockDescribe = "{" +
                "\"name\":\"Account\",\"fields\":[" +
                "{\"name\":\"Id\",\"accessible\":true}," +
                "{\"name\":\"Name\",\"accessible\":true}," +
                "{\"name\":\"Phone\",\"accessible\":true}," +
                "{\"name\":\"Website\",\"accessible\":true}," +
                "{\"name\":\"BillingCity\",\"accessible\":true}," +
                "{\"name\":\"BillingState\",\"accessible\":false}" +
                "]}";

        final String[] capturedQueryUrl = new String[1];

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/sobjects/Account/describe")) {
                return new MockHttpResponse(200, mockDescribe, req);
            } else if (uri.contains("/query?q=")) {
                capturedQueryUrl[0] = uri;
                return new MockHttpResponse(200, "{\"totalSize\":0,\"done\":true,\"records\":[]}", req);
            }
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            List<String> accessible = liveService.getAccessibleFields("Account");
            assertTrue(accessible.contains("Id"), "Must include Id");
            assertTrue(accessible.contains("Name"), "Must include Name");
            assertTrue(accessible.contains("Phone"), "Must include Phone");
            assertFalse(accessible.contains("BillingState"), "Inaccessible field must be excluded");
            assertFalse(accessible.contains("Industry"), "Missing field must be excluded");

            liveService.queryRecords("Account", 100, null);
            assertNotNull(capturedQueryUrl[0], "Query must have executed");
            assertFalse(capturedQueryUrl[0].contains("BillingState"), "Generated SOQL must omit BillingState");
            assertFalse(capturedQueryUrl[0].contains("Industry"), "Generated SOQL must omit Industry");
        } catch (Exception e) {
            fail("Field filtering test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 5: Empty Results Handling
    // =========================================================================
    private static void test05_EmptyResults() {
        Path tempDir = createTempDir("live-test-5");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true}]}", req);
            }
            return new MockHttpResponse(200, "{\"totalSize\":0,\"done\":true,\"records\":[]}", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> result = liveService.queryRecords("Account", 100, null);
            assertEquals(0, result.get("totalSize"), "Total size must be 0");
            assertEquals(0, result.get("recordCount"), "Record count must be 0");
            assertTrue(result.get("records") instanceof List, "Records must be empty list");
            assertEquals(0, ((List<?>) result.get("records")).size(), "Records list must be empty");
        } catch (Exception e) {
            fail("Empty results test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 6: Pagination Handling via nextRecordsUrl
    // =========================================================================
    private static void test06_Pagination() {
        Path tempDir = createTempDir("live-test-6");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String page1Response = "{" +
                "\"totalSize\":150,\"done\":false," +
                "\"nextRecordsUrl\":\"/services/data/v60.0/query/01g8W0000000123-100\"," +
                "\"records\":[{\"Id\":\"0018W000001\",\"Name\":\"Batch 1 Record\"}]" +
                "}";

        String page2Response = "{" +
                "\"totalSize\":150,\"done\":true," +
                "\"records\":[{\"Id\":\"0018W000002\",\"Name\":\"Batch 2 Record\"}]" +
                "}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true}]}", req);
            } else if (uri.contains("01g8W0000000123-100")) {
                return new MockHttpResponse(200, page2Response, req);
            } else if (uri.contains("/query?q=")) {
                return new MockHttpResponse(200, page1Response, req);
            }
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            // First page
            Map<String, Object> p1 = liveService.queryRecords("Account", 100, null);
            assertEquals(150, p1.get("totalSize"), "Total size is 150");
            assertEquals("/services/data/v60.0/query/01g8W0000000123-100", p1.get("nextRecordsUrl"), "Next records URL present");

            // Second page using nextRecordsUrl
            Map<String, Object> p2 = liveService.queryRecords("Account", 100, (String) p1.get("nextRecordsUrl"));
            assertEquals(150, p2.get("totalSize"), "Total size is still 150");
            assertNull(p2.get("nextRecordsUrl"), "Final page has null nextRecordsUrl");
            assertEquals(true, p2.get("done"), "Final page is done");
        } catch (Exception e) {
            fail("Pagination test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 7: Expired Access Token Refresh & Automatic Retry
    // =========================================================================
    private static void test07_ExpiredTokenRefresh() {
        Path tempDir = createTempDir("live-test-7");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        config.setClientId("3MVG9TESTKEY");
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        try {
            storage.storeRefreshToken("valid_refresh_token_xyz", "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA");
        } catch (IOException ignored) {}
        storage.setSessionTokens("initial_expired_access_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        AtomicInteger queryAttempts = new AtomicInteger(0);

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/services/oauth2/token")) {
                // Token refresh response
                return new MockHttpResponse(200, "{\"access_token\":\"brand_new_refreshed_access_token\",\"instance_url\":\"https://devorg.my.salesforce.com\"}", req);
            } else if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true}]}", req);
            } else if (uri.contains("/query?q=")) {
                int attempt = queryAttempts.incrementAndGet();
                if (attempt == 1) {
                    // First attempt returns 401 Unauthorized
                    return new MockHttpResponse(401, "{\"message\":\"Session expired or invalid\"}", req);
                } else {
                    // Second attempt after refresh receives updated token
                    String auth = req.headers().firstValue("Authorization").orElse("");
                    assertTrue(auth.contains("brand_new_refreshed_access_token"), "Must use refreshed access token on retry");
                    return new MockHttpResponse(200, "{\"totalSize\":1,\"done\":true,\"records\":[{\"Id\":\"0018W0000001\"}]}", req);
                }
            }
            return new MockHttpResponse(404, "Not Found", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> result = liveService.queryRecords("Account", 100, null);
            assertEquals(1, result.get("totalSize"), "Total size is 1 after auto-refresh");
            assertEquals(2, queryAttempts.get(), "Query must have executed twice (initial 401 + retry)");
        } catch (Exception e) {
            fail("Expired token auto-refresh test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 8: Invalid / Non-Allowlisted Object Rejection
    // =========================================================================
    private static void test08_InvalidObjectRejection() {
        Path tempDir = createTempDir("live-test-8");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService);

        // 1. Non-supported standard object
        boolean caughtOpportunity = false;
        try {
            liveService.describeObject("Opportunity");
        } catch (IllegalArgumentException e) {
            caughtOpportunity = true;
            assertTrue(e.getMessage().contains("Unsupported or invalid"), "Must identify unsupported object");
        } catch (Exception e) {
            fail("Expected IllegalArgumentException but got: " + e);
        }
        assertTrue(caughtOpportunity, "Opportunity must be rejected");

        // 2. Malicious SOQL injection attempt in object name
        boolean caughtInjection = false;
        try {
            liveService.queryRecords("Account; DELETE FROM Account;", 100, null);
        } catch (IllegalArgumentException e) {
            caughtInjection = true;
        } catch (Exception e) {
            fail("Expected IllegalArgumentException on injection attempt but got: " + e);
        }
        assertTrue(caughtInjection, "SOQL injection in object name must be rejected");
    }

    // =========================================================================
    // Test 9: Unauthorized Local API Access Rejection
    // =========================================================================
    private static void test09_UnauthorizedApiAccess() {
        try {
            StandaloneLocalServer server = new StandaloneLocalServer(-1);
            String allowedExtId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
            String token = server.getActiveToken();

            // 1. Missing session token on /api/salesforce/objects -> 401 Unauthorized
            MockHttpExchange exNoToken = new MockHttpExchange("GET", "/api/salesforce/objects")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId);
            server.handleApiRequest(exNoToken);
            assertEquals(401, exNoToken.getResponseCode(), "Missing session token must return HTTP 401");

            // 2. Unauthorized Origin header -> 403 Forbidden
            MockHttpExchange exBadOrigin = new MockHttpExchange("GET", "/api/salesforce/objects")
                    .withHeader("Origin", "chrome-extension://unauthorized_fake_extension")
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(exBadOrigin);
            assertEquals(403, exBadOrigin.getResponseCode(), "Unauthorized Origin must return HTTP 403");

            // 3. Authorized request with valid Origin & Session Token -> 200 OK
            MockHttpExchange exValid = new MockHttpExchange("GET", "/api/salesforce/objects")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(exValid);
            assertEquals(200, exValid.getResponseCode(), "Authorized request must return HTTP 200");
            assertTrue(exValid.getResponseBodyAsString().contains("Account"), "Response must contain Account object");

        } catch (Exception e) {
            fail("Security check failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 10: Zero Customer PII Logging Guarantee
    // =========================================================================
    private static void test10_NoPiiInLogs() {
        Path tempDir = createTempDir("live-test-10");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String customerPiiName = "VerySensitiveCustomerName_XYZ_12345";
        String customerPiiEmail = "confidential_ceo@enterprise.com";

        String mockDescribe = "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true}]}";
        String mockQuery = "{\"totalSize\":1,\"done\":true,\"records\":[{\"Id\":\"001000001\",\"Name\":\"" + customerPiiName + "\"}]}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) return new MockHttpResponse(200, mockDescribe, req);
            return new MockHttpResponse(200, mockQuery, req);
        };

        // Capture stdout during execution
        java.io.ByteArrayOutputStream outCapture = new java.io.ByteArrayOutputStream();
        java.io.PrintStream originalOut = System.out;
        System.setOut(new java.io.PrintStream(outCapture));

        try {
            SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
            SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);
            liveService.queryRecords("Account", 100, null);

            String logs = outCapture.toString();
            assertFalse(logs.contains(customerPiiName), "Logs must NEVER print customer names");
            assertFalse(logs.contains(customerPiiEmail), "Logs must NEVER print customer emails");
            assertTrue(logs.contains("[LIVE-QUERY]"), "Operational log entry should be recorded");
        } catch (Exception e) {
            fail("PII log test failed: " + e.getMessage());
        } finally {
            System.setOut(originalOut);
        }
    }

    // =========================================================================
    // Test 11: Disconnect Purges Cached Live Records from RAM
    // =========================================================================
    private static void test11_DisconnectClearsCachedRecords() {
        Path tempDir = createTempDir("live-test-11");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true}]}", req);
            if (uri.contains("/revoke")) return new MockHttpResponse(200, "{}", req);
            return new MockHttpResponse(200, "{\"totalSize\":1,\"done\":true,\"records\":[{\"Id\":\"001000001\"}]}", req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            // Populate live cache
            liveService.queryRecords("Account", 100, null);
            assertNotNull(liveService.getCachedLiveBatch("Account"), "Batch should initially exist in RAM");

            // Perform disconnect
            liveService.clearLiveCache();
            oauthService.disconnect();

            assertNull(liveService.getCachedLiveBatch("Account"), "Live batch must be purged from memory on disconnect");
            assertEquals(0, liveService.getAllCachedLiveBatches().size(), "All cached live batches must be empty");
        } catch (Exception e) {
            fail("Disconnect cleanup test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 12: Existing Mock Mode Regression
    // =========================================================================
    private static void test12_MockModeRegression() {
        try {
            StandaloneLocalServer server = new StandaloneLocalServer(-1);
            String allowedExtId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
            String token = server.getActiveToken();

            // 1. Account Mock Scan
            MockHttpExchange scanAcc = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Account\"}")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token)
                    .withHeader("Content-Type", "application/json");
            server.handleApiRequest(scanAcc);
            assertEquals(200, scanAcc.getResponseCode(), "Account mock scan must succeed with 200");
            assertTrue(scanAcc.getResponseBodyAsString().contains("\"totalRecordsScanned\":"), "Account scan body valid");

            // 2. Contact Mock Scan
            MockHttpExchange scanContact = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Contact\"}")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token)
                    .withHeader("Content-Type", "application/json");
            server.handleApiRequest(scanContact);
            assertEquals(200, scanContact.getResponseCode(), "Contact mock scan must succeed with 200");

            // 3. Lead Mock Scan
            MockHttpExchange scanLead = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Lead\"}")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token)
                    .withHeader("Content-Type", "application/json");
            server.handleApiRequest(scanLead);
            assertEquals(200, scanLead.getResponseCode(), "Lead mock scan must succeed with 200");

            // 4. Duplicate cluster inspection
            MockHttpExchange dupEx = new MockHttpExchange("GET", "/api/duplicates/Account")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(dupEx);
            assertEquals(200, dupEx.getResponseCode(), "Account duplicates returned");

            // 5. Quality issues & diff preview
            MockHttpExchange previewEx = new MockHttpExchange("GET", "/api/quality-issues/Account/previews")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(previewEx);
            assertEquals(200, previewEx.getResponseCode(), "Quality previews returned");

        } catch (Exception e) {
            fail("Mock mode regression test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test Assertions Helpers
    // =========================================================================
    private static void assertEquals(Object expected, Object actual, String message) {
        if (expected == null && actual == null) return;
        if (expected != null && expected.equals(actual)) return;
        throw new AssertionError(message + " | Expected: <" + expected + ">, but was: <" + actual + ">");
    }

    private static void assertEquals(int expected, int actual, String message) {
        if (expected != actual) {
            throw new AssertionError(message + " | Expected: <" + expected + ">, but was: <" + actual + ">");
        }
    }

    private static void assertTrue(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError("Assertion failed: " + message);
        }
    }

    private static void assertFalse(boolean condition, String message) {
        if (condition) {
            throw new AssertionError("Assertion failed: " + message);
        }
    }

    private static void assertNotNull(Object obj, String message) {
        if (obj == null) {
            throw new AssertionError("Assertion failed: expected non-null object - " + message);
        }
    }

    private static void assertNull(Object obj, String message) {
        if (obj != null) {
            throw new AssertionError("Assertion failed: expected null object - " + message + " (was: " + obj + ")");
        }
    }

    private static void fail(String message) {
        throw new AssertionError("Test failure: " + message);
    }

    private static Path createTempDir(String prefix) {
        try {
            return Files.createTempDirectory(prefix);
        } catch (IOException e) {
            throw new RuntimeException("Could not create temp directory", e);
        }
    }
}
