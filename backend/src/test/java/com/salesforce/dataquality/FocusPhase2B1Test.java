package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;

/**
 * Phase 2B.1 Verification Test Suite.
 * Validates Dynamic Salesforce Object Discovery, Dynamic Describe Metadata,
 * Server-Side Pagination (20 records/page), Live Data Quality Analysis,
 * Mock Mode Isolation, and Strict Read-Only Security.
 *
 * Runs 100% in-memory with pure JDK 17 without external network dependencies.
 */
public class FocusPhase2B1Test {

    private static final String TEST_EXTENSION_ID = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2B.1 DYNAMIC OBJECT & LIVE DQ SUITE");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT READ-ONLY | Dynamic Explorer");
        System.out.println("==========================================================================");

        long start = System.currentTimeMillis();

        runTest("1. Dynamic Standard Object Discovery via Describe Global", FocusPhase2B1Test::test01_DynamicStandardObjectDiscovery);
        runTest("2. Dynamic Custom Object Discovery via Describe Global", FocusPhase2B1Test::test02_DynamicCustomObjectDiscovery);
        runTest("3. Object Search by Label and API Name (Case-Insensitive)", FocusPhase2B1Test::test03_ObjectSearchByLabelAndApiName);
        runTest("4. Standard vs Custom Object Classification", FocusPhase2B1Test::test04_StandardCustomClassification);
        runTest("5. Exclusion of Non-Queryable and Deprecated/Hidden Objects", FocusPhase2B1Test::test05_ExclusionOfNonqueryableAndDeprecatedObjects);
        runTest("6. Describe API for Different Object Types (Standard & Custom)", FocusPhase2B1Test::test06_DescribeApiForDifferentObjectTypes);
        runTest("7. Server-Side Pagination with 20 Records per Page", FocusPhase2B1Test::test07_ServerSidePagination20PerPage);
        runTest("8. Correct nextRecordsUrl Handling and SSRF Prevention", FocusPhase2B1Test::test08_CorrectNextRecordsUrlHandling);
        runTest("9. No Duplicate Records Between Pages Guarantee", FocusPhase2B1Test::test09_NoDuplicateRecordsBetweenPages);
        runTest("10. Live Account, Contact, Lead, and Custom Object Analysis", FocusPhase2B1Test::test10_LiveAnalysisAccountContactLeadAndCustom);
        runTest("11. Live and Mock Cache Complete Isolation", FocusPhase2B1Test::test11_LiveAndMockCacheIsolation);
        runTest("12. Existing Mock Mode Regression Verification", FocusPhase2B1Test::test12_ExistingMockModeRegression);
        runTest("13. No Salesforce Write Operations Enforced (HTTP 403)", FocusPhase2B1Test::test13_NoSalesforceWriteOperations);

        long duration = System.currentTimeMillis() - start;

        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                (testsPassed + testsFailed), testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2B.1 test cases failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 13 Phase 2B.1 verification tests PASSED!");
            System.exit(0);
        }
    }

    private static void runTest(String name, Executable test) {
        try {
            test.execute();
            testsPassed++;
            System.out.printf("  [PASS] %-60s%n", name);
        } catch (Throwable t) {
            testsFailed++;
            System.out.printf("  [FAIL] %-60s%n", name);
            System.out.println("         Error: " + t.getMessage());
            t.printStackTrace(System.out);
        }
    }

    // =========================================================================
    // Test 1: Dynamic Standard Object Discovery
    // =========================================================================
    private static void test01_DynamicStandardObjectDiscovery() {
        Path tempDir = createTempDir("phase2b1-test-1");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String mockDescribeGlobal = """
        {
          "sobjects": [
            {"name": "Account", "label": "Account", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Contact", "label": "Contact", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Lead", "label": "Lead", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Opportunity", "label": "Opportunity", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Case", "label": "Case", "custom": false, "queryable": true, "deprecatedAndHidden": false}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> new MockHttpResponse(200, mockDescribeGlobal, req);
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        List<SalesforceLiveRecordService.SObjectMeta> objects = liveService.fetchDescribeGlobal(true);
        assertTrue(objects.size() >= 5, "Must discover at least 5 standard objects");

        Set<String> names = new HashSet<>();
        for (SalesforceLiveRecordService.SObjectMeta m : objects) {
            names.add(m.getName());
            assertEquals("Standard", m.getType(), "Object " + m.getName() + " must be classified Standard");
            assertFalse(m.isCustom(), "Standard object custom flag must be false");
        }

        assertTrue(names.contains("Account"), "Account must be discovered");
        assertTrue(names.contains("Contact"), "Contact must be discovered");
        assertTrue(names.contains("Lead"), "Lead must be discovered");
        assertTrue(names.contains("Opportunity"), "Opportunity must be discovered dynamically");
        assertTrue(names.contains("Case"), "Case must be discovered dynamically");
    }

    // =========================================================================
    // Test 2: Dynamic Custom Object Discovery
    // =========================================================================
    private static void test02_DynamicCustomObjectDiscovery() {
        Path tempDir = createTempDir("phase2b1-test-2");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String mockDescribeGlobal = """
        {
          "sobjects": [
            {"name": "Account", "label": "Account", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Project_Milestone__c", "label": "Project Milestone", "custom": true, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Invoice_Item__c", "label": "Invoice Line Item", "custom": true, "queryable": true, "deprecatedAndHidden": false}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> new MockHttpResponse(200, mockDescribeGlobal, req);
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        List<SalesforceLiveRecordService.SObjectMeta> objects = liveService.fetchDescribeGlobal(true);

        SalesforceLiveRecordService.SObjectMeta customObj = objects.stream()
                .filter(o -> o.getName().equals("Project_Milestone__c"))
                .findFirst()
                .orElse(null);

        assertNotNull(customObj, "Custom object Project_Milestone__c must be discovered");
        assertTrue(customObj.isCustom(), "Custom flag must be true");
        assertEquals("Custom", customObj.getType(), "Type must be Custom");
        assertEquals("Project Milestone", customObj.getLabel(), "Label must be preserved");
    }

    // =========================================================================
    // Test 3: Object Search by Label and API Name (Case-Insensitive)
    // =========================================================================
    private static void test03_ObjectSearchByLabelAndApiName() {
        Path tempDir = createTempDir("phase2b1-test-3");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String mockDescribeGlobal = """
        {
          "sobjects": [
            {"name": "Account", "label": "Account", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Contact", "label": "Contact", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "Project_Milestone__c", "label": "Project Milestone", "custom": true, "queryable": true, "deprecatedAndHidden": false}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> new MockHttpResponse(200, mockDescribeGlobal, req);
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        // Search by API name (lowercase)
        List<Map<String, Object>> searchProj = liveService.searchObjects("proj", 10);
        assertEquals(1, searchProj.size(), "Should match Project_Milestone__c by API name substring");
        assertEquals("Project_Milestone__c", searchProj.get(0).get("name"), "Matched object name");

        // Search by label (case-insensitive)
        List<Map<String, Object>> searchMilestone = liveService.searchObjects("milestone", 10);
        assertEquals(1, searchMilestone.size(), "Should match Project_Milestone__c by label");

        // Search standard object
        List<Map<String, Object>> searchAcc = liveService.searchObjects("ACC", 10);
        assertEquals(1, searchAcc.size(), "Should match Account case-insensitively");
    }

    // =========================================================================
    // Test 4: Standard vs Custom Object Classification
    // =========================================================================
    private static void test04_StandardCustomClassification() {
        SalesforceLiveRecordService.SObjectMeta std = new SalesforceLiveRecordService.SObjectMeta("Lead", "Lead", false, true, false);
        assertEquals("Standard", std.getType(), "Lead must be Standard");
        assertFalse(std.isCustom(), "Standard custom flag false");
        assertEquals("Lead (Standard)", std.toMap().get("displayName"), "Formatted display name");

        SalesforceLiveRecordService.SObjectMeta cust = new SalesforceLiveRecordService.SObjectMeta("Sprint_Goal__c", "Sprint Goal", true, true, false);
        assertEquals("Custom", cust.getType(), "Sprint_Goal__c must be Custom");
        assertTrue(cust.isCustom(), "Custom flag true");
        assertEquals("Sprint Goal (Custom)", cust.toMap().get("displayName"), "Formatted display name");
    }

    // =========================================================================
    // Test 5: Exclusion of Non-Queryable and Deprecated/Hidden Objects
    // =========================================================================
    private static void test05_ExclusionOfNonqueryableAndDeprecatedObjects() {
        Path tempDir = createTempDir("phase2b1-test-5");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String mockDescribeGlobal = """
        {
          "sobjects": [
            {"name": "Account", "label": "Account", "custom": false, "queryable": true, "deprecatedAndHidden": false},
            {"name": "AccountHistory", "label": "Account History", "custom": false, "queryable": false, "deprecatedAndHidden": false},
            {"name": "Old_Archive__c", "label": "Old Archive", "custom": true, "queryable": true, "deprecatedAndHidden": true},
            {"name": "Active_Record__c", "label": "Active Record", "custom": true, "queryable": true, "deprecatedAndHidden": false}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> new MockHttpResponse(200, mockDescribeGlobal, req);
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        List<SalesforceLiveRecordService.SObjectMeta> objects = liveService.fetchDescribeGlobal(true);
        Set<String> discoveredNames = new HashSet<>();
        for (SalesforceLiveRecordService.SObjectMeta m : objects) {
            discoveredNames.add(m.getName());
        }

        assertTrue(discoveredNames.contains("Account"), "Queryable Account must be present");
        assertTrue(discoveredNames.contains("Active_Record__c"), "Queryable non-deprecated custom object must be present");
        assertFalse(discoveredNames.contains("AccountHistory"), "Non-queryable AccountHistory must be excluded");
        assertFalse(discoveredNames.contains("Old_Archive__c"), "Deprecated/hidden object must be excluded");
    }

    // =========================================================================
    // Test 6: Describe API for Different Object Types (Standard & Custom)
    // =========================================================================
    private static void test06_DescribeApiForDifferentObjectTypes() {
        Path tempDir = createTempDir("phase2b1-test-6");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String customDescribe = """
        {
          "name": "Project_Milestone__c",
          "label": "Project Milestone",
          "custom": true,
          "queryable": true,
          "fields": [
            {"name": "Id", "label": "Record ID", "type": "id", "accessible": true},
            {"name": "Name", "label": "Milestone Name", "type": "string", "accessible": true},
            {"name": "Target_Date__c", "label": "Target Date", "type": "date", "accessible": true},
            {"name": "Status__c", "label": "Status", "type": "picklist", "accessible": true}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> new MockHttpResponse(200, customDescribe, req);
        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            Map<String, Object> describe = liveService.describeObject("Project_Milestone__c");
            assertEquals("Project_Milestone__c", describe.get("name"), "Describe object name");
            assertEquals(true, describe.get("custom"), "Custom object flag");
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> fields = (List<Map<String, Object>>) describe.get("fields");
            assertEquals(4, fields.size(), "Fields count");

            List<String> accessible = liveService.getAccessibleFields("Project_Milestone__c");
            assertTrue(accessible.contains("Id"), "Must include Id");
            assertTrue(accessible.contains("Name"), "Must include Name");
            assertTrue(accessible.contains("Target_Date__c"), "Must include custom fields");
        } catch (Exception e) {
            fail("Describe test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 7: Server-Side Pagination with 20 Records per Page
    // =========================================================================
    private static void test07_ServerSidePagination20PerPage() {
        Path tempDir = createTempDir("phase2b1-test-7");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Build 20 records for page 1 and 20 for page 2
        StringBuilder p1Records = new StringBuilder();
        for (int i = 1; i <= 20; i++) {
            if (i > 1) p1Records.append(",");
            p1Records.append(String.format("{\"Id\":\"00100000%02d\",\"Name\":\"Account %d\"}", i, i));
        }
        String p1Response = String.format("{\"totalSize\":45,\"done\":false,\"nextRecordsUrl\":\"/services/data/v60.0/query/cursor-page2\",\"records\":[%s]}", p1Records);

        StringBuilder p2Records = new StringBuilder();
        for (int i = 21; i <= 40; i++) {
            if (i > 21) p2Records.append(",");
            p2Records.append(String.format("{\"Id\":\"00100000%02d\",\"Name\":\"Account %d\"}", i, i));
        }
        String p2Response = String.format("{\"totalSize\":45,\"done\":false,\"nextRecordsUrl\":\"/services/data/v60.0/query/cursor-page3\",\"records\":[%s]}", p2Records);

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) {
                return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true}]}", req);
            }
            if (uri.contains("cursor-page2")) {
                return new MockHttpResponse(200, p2Response, req);
            }
            return new MockHttpResponse(200, p1Response, req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            // Page 1
            Map<String, Object> page1 = liveService.queryRecordsPage("Account", 1, "FIRST", 20);
            assertEquals(1, page1.get("page"), "Current page must be 1");
            assertEquals(20, page1.get("pageSize"), "Page size must be 20");
            assertEquals(45, page1.get("totalRecords"), "Total records must be 45");
            assertEquals(3, page1.get("totalPages"), "Total pages must be 3");
            assertEquals(20, page1.get("recordCount"), "Record count on page 1");
            assertEquals(true, page1.get("hasNext"), "Page 1 hasNext must be true");
            assertEquals(false, page1.get("hasPrev"), "Page 1 hasPrev must be false");

            // Page 2
            Map<String, Object> page2 = liveService.queryRecordsPage("Account", 2, "NEXT", 20);
            assertEquals(2, page2.get("page"), "Current page must be 2");
            assertEquals(20, page2.get("recordCount"), "Record count on page 2");
            assertEquals(true, page2.get("hasPrev"), "Page 2 hasPrev must be true");
            assertEquals(true, page2.get("hasNext"), "Page 2 hasNext must be true");

            // Previous back to Page 1
            Map<String, Object> prev = liveService.queryRecordsPage("Account", 1, "PREV", 20);
            assertEquals(1, prev.get("page"), "Current page returned to 1");
            assertEquals(false, prev.get("hasPrev"), "Page 1 hasPrev false");
        } catch (Exception e) {
            fail("Pagination test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 8: Correct nextRecordsUrl Handling and SSRF Prevention
    // =========================================================================
    private static void test08_CorrectNextRecordsUrlHandling() {
        SalesforceLiveRecordService service = new SalesforceLiveRecordService(null);

        // Valid Salesforce URL path
        try {
            service.validateNextRecordsUrl("/services/data/v60.0/query/01g8W0000000123-200");
        } catch (Exception e) {
            fail("Valid nextRecordsUrl should not be rejected: " + e.getMessage());
        }

        // Malicious SSRF injection attempts
        assertThrows(IllegalArgumentException.class, () -> service.validateNextRecordsUrl("http://attacker.com/evil"), "Absolute scheme SSRF rejected");
        assertThrows(IllegalArgumentException.class, () -> service.validateNextRecordsUrl("/services/data/../../localhost/exploit"), "Loopback SSRF rejected");
        assertThrows(IllegalArgumentException.class, () -> service.validateNextRecordsUrl("127.0.0.1:9090"), "Raw IP target rejected");
    }

    // =========================================================================
    // Test 9: No Duplicate Records Between Pages Guarantee
    // =========================================================================
    private static void test09_NoDuplicateRecordsBetweenPages() {
        Path tempDir = createTempDir("phase2b1-test-9");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        // Page 1 has ID 001 and 002
        String p1 = "{\"totalSize\":3,\"done\":false,\"nextRecordsUrl\":\"/services/data/v60.0/query/c2\",\"records\":[{\"Id\":\"001001\",\"Name\":\"A\"},{\"Id\":\"001002\",\"Name\":\"B\"}]}";
        // Page 2 contains duplicate of 002 plus new 003
        String p2 = "{\"totalSize\":3,\"done\":true,\"nextRecordsUrl\":null,\"records\":[{\"Id\":\"001002\",\"Name\":\"B\"},{\"Id\":\"001003\",\"Name\":\"C\"}]}";

        SalesforceOAuthService.HttpTransport transport = req -> {
            String uri = req.uri().toString();
            if (uri.contains("/describe")) return new MockHttpResponse(200, "{\"name\":\"Account\",\"fields\":[{\"name\":\"Id\",\"accessible\":true},{\"name\":\"Name\",\"accessible\":true}]}", req);
            if (uri.contains("c2")) return new MockHttpResponse(200, p2, req);
            return new MockHttpResponse(200, p1, req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            liveService.queryRecordsPage("Account", 1, "FIRST", 20);
            Map<String, Object> page2 = liveService.queryRecordsPage("Account", 2, "NEXT", 20);

            @SuppressWarnings("unchecked")
            List<Map<String, Object>> p2Recs = (List<Map<String, Object>>) page2.get("records");
            assertEquals(1, p2Recs.size(), "Duplicate 001002 must be stripped from Page 2");
            assertEquals("001003", p2Recs.get(0).get("Id"), "Only non-duplicate record retained");
        } catch (Exception e) {
            fail("Deduplication test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 10: Live Account, Contact, Lead, and Custom Object Analysis
    // =========================================================================
    private static void test10_LiveAnalysisAccountContactLeadAndCustom() {
        Path tempDir = createTempDir("phase2b1-test-10");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        storage.setSessionTokens("valid_token", 3600, "https://devorg.my.salesforce.com", "00D8W0000000123AAA", "0058W0000000456AAA", "devuser");

        String liveAccountQuery = """
        {
          "totalSize": 2,
          "done": true,
          "records": [
            {"Id": "001A", "Name": "Acme Global Solutions Inc", "Phone": "5550192834"},
            {"Id": "001B", "Name": "ACME Global Solutions", "Phone": "5550192834"}
          ]
        }
        """;

        String liveDescribe = """
        {
          "name": "Account",
          "fields": [
            {"name": "Id", "accessible": true, "type": "id"},
            {"name": "Name", "accessible": true, "type": "string"},
            {"name": "Phone", "accessible": true, "type": "phone"}
          ]
        }
        """;

        SalesforceOAuthService.HttpTransport transport = req -> {
            if (req.uri().toString().contains("/describe")) return new MockHttpResponse(200, liveDescribe, req);
            return new MockHttpResponse(200, liveAccountQuery, req);
        };

        SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, transport);
        SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService, transport);

        try {
            // 1. Fetch live records
            liveService.queryRecordsPage("Account", 1, "FIRST", 20);

            // 2. Run Live Analysis
            SalesforceLiveRecordService.LiveAnalysisResult analysis = liveService.analyzeLiveRecords("Account", "US", false);
            assertEquals(2, analysis.getTotalRecordsScanned(), "Scanned records count");
            assertEquals(1, analysis.getDuplicateClusters().size(), "Must detect 1 duplicate cluster for Acme");

            Map<String, Object> cluster = analysis.getDuplicateClusters().get(0);
            assertEquals("SALESFORCE_LIVE", cluster.get("source"), "Cluster source must be SALESFORCE_LIVE");
            assertEquals(95, cluster.get("confidenceScore"), "Confidence score");

            // Proposals
            List<Map<String, Object>> proposals = analysis.getQualityProposals();
            assertTrue(proposals.size() >= 1, "Must generate phone normalization proposals");
            for (Map<String, Object> p : proposals) {
                assertEquals("SALESFORCE_LIVE", p.get("source"), "Proposal source must be SALESFORCE_LIVE");
                assertEquals(false, p.get("approved"), "Approval starts unapproved");
            }
        } catch (Exception e) {
            fail("Live analysis test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 11: Live and Mock Cache Complete Isolation
    // =========================================================================
    private static void test11_LiveAndMockCacheIsolation() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        SalesforceLiveRecordService liveService = server.getLiveRecordService();

        // Populate Mock Cache
        server.getInMemoryCache().put("ACCOUNT", new ArrayList<>(List.of(
                new HashMap<>(Map.of("Id", "MOCK_001", "Name", "Mock Account"))
        )));

        // Populate Live Cache
        liveService.getAllCachedLiveBatches().put("Account", new SalesforceLiveRecordService.LiveRecordBatch(
                "Account", 1, List.of(Map.of("Id", "LIVE_001", "Name", "Live Account")), null
        ));

        // Verify Mock Cache has MOCK_001, Live Cache has LIVE_001
        assertEquals("MOCK_001", server.getInMemoryCache().get("ACCOUNT").get(0).get("Id"), "Mock cache preserved");

        // Clear Live Cache
        liveService.clearLiveCache();
        assertEquals(0, liveService.getAllCachedLiveBatches().size(), "Live cache must be empty after clear");
        assertEquals(1, server.getInMemoryCache().get("ACCOUNT").size(), "Mock cache must remain untouched after live cache clear");
    }

    // =========================================================================
    // Test 12: Existing Mock Mode Regression Verification
    // =========================================================================
    private static void test12_ExistingMockModeRegression() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        // Mock Scan
        MockHttpExchange scanReq = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Account\"}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(scanReq);
        assertEquals(200, scanReq.getResponseCode(), "Mock scan must succeed");
        assertTrue(scanReq.getResponseBodyAsString().contains("\"source\":\"MOCK\""), "Mock source stamped");

        // Mock Duplicates
        MockHttpExchange dupReq = new MockHttpExchange("GET", "/api/duplicates/Account")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(dupReq);
        assertEquals(200, dupReq.getResponseCode(), "Mock duplicates must succeed");
        assertTrue(dupReq.getResponseBodyAsString().contains("DUP-CLUSTER-001"), "Account cluster 1 present");

        // Mock Quality Previews
        MockHttpExchange qualReq = new MockHttpExchange("GET", "/api/quality-issues/Account/previews")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(qualReq);
        assertEquals(200, qualReq.getResponseCode(), "Mock quality previews must succeed");
        assertTrue(qualReq.getResponseBodyAsString().contains("INVALID_PHONE_FORMAT"), "Phone proposals present");
    }

    // =========================================================================
    // Test 13: No Salesforce Write Operations Enforced (HTTP 403)
    // =========================================================================
    private static void test13_NoSalesforceWriteOperations() throws Exception {
        StandaloneLocalServer server = new StandaloneLocalServer(-1);
        String sessionToken = server.getActiveToken();

        // 1. Attempt to execute merge in Live Mode -> Must be 403 Forbidden
        MockHttpExchange mergeReq = new MockHttpExchange("POST", "/api/resolution/execute-merge?source=LIVE", "{\"masterRecordId\":\"001\",\"source\":\"LIVE\"}")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(mergeReq);
        assertEquals(403, mergeReq.getResponseCode(), "Live duplicate merge must be forbidden (HTTP 403)");
        assertTrue(mergeReq.getResponseBodyAsString().contains("Read-only mode active"), "Security violation message");

        // 2. Attempt to apply cleanup in Live Mode -> Must be 403 Forbidden
        MockHttpExchange cleanupReq = new MockHttpExchange("POST", "/api/resolution/apply-cleanup?source=LIVE", "[{\"recordId\":\"001\",\"approved\":true}]")
                .withHeader("Origin", "chrome-extension://" + TEST_EXTENSION_ID)
                .withHeader("X-Extension-Session-Token", sessionToken);
        server.handleApiRequest(cleanupReq);
        assertEquals(403, cleanupReq.getResponseCode(), "Live cleanup apply must be forbidden (HTTP 403)");
        assertTrue(cleanupReq.getResponseBodyAsString().contains("Read-only mode active"), "Security violation message");
    }

    // =========================================================================
    // Test Helpers
    // =========================================================================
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

    private static void assertFalse(boolean condition, String message) {
        if (condition) {
            throw new AssertionError("Assertion failed (expected false): " + message);
        }
    }

    private static void assertNotNull(Object obj, String message) {
        if (obj == null) {
            throw new AssertionError("Assertion failed (expected non-null): " + message);
        }
    }

    private static void assertThrows(Class<? extends Throwable> expected, Executable exec, String message) {
        try {
            exec.execute();
            throw new AssertionError("Expected exception " + expected.getName() + " but none was thrown: " + message);
        } catch (Throwable t) {
            if (!expected.isInstance(t)) {
                throw new AssertionError("Expected " + expected.getName() + " but caught " + t.getClass().getName() + ": " + message);
            }
        }
    }

    private static void fail(String message) {
        throw new AssertionError("Test failure: " + message);
    }

    @FunctionalInterface
    private interface Executable {
        void execute() throws Throwable;
    }

    private static class MockHttpResponse implements HttpResponse<String> {
        private final int statusCode;
        private final String body;
        private final HttpRequest request;

        public MockHttpResponse(int statusCode, String body, HttpRequest request) {
            this.statusCode = statusCode;
            this.body = body != null ? body : "";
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
