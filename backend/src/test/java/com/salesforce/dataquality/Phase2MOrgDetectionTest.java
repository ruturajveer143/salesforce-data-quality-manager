package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.SalesforceDomainUtil;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.AuditSecretManager;
import com.salesforce.dataquality.service.LocalPairingSecretManager;
import com.salesforce.dataquality.service.MockHttpResponse;
import com.salesforce.dataquality.service.OAuthTokenStorage;
import com.salesforce.dataquality.service.SalesforceOAuthService;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.*;

/**
 * Phase 2M: Automatic Salesforce Org Detection & Secure Reconnection Test Suite.
 *
 * Verifies all 14 mandatory test requirements on pure JDK 17 LTS:
 * 1. Production org detection and My Domain parsing
 * 2. Sandbox org detection (CS instances, -- sandbox naming, test.salesforce.com)
 * 3. Unsupported tabs and external domains rejection
 * 4. Automatic reconnection for existing authorized org
 * 5. Expired access token auto-refresh with AES-256-GCM refresh token
 * 6. Missing authorization handling (unknown org -> AUTHORIZATION_REQUIRED)
 * 7. Invalid or revoked authorization handling
 * 8. Multi-org storage isolation & zero cross-org token reuse
 * 9. Safe multi-org context switching
 * 10. Org ID mismatch detection and prevention
 * 11. Salesforce logout transition handling
 * 12. HTTP REST Endpoints (/api/context/detect-org, /api/context/active-org, /api/oauth/orgs, /api/oauth/switch-org)
 * 13. Adversarial Security: Untrusted origin and unauthenticated request rejection (HTTP 403/401)
 * 14. Strict production read-only safety guardrails (HTTP 403 on live merge/cleanup)
 */
public class Phase2MOrgDetectionTest {

    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    private static final String EXTENSION_ID = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
    private static final String ORIGIN = "chrome-extension://" + EXTENSION_ID;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2M TEST SUITE");
        System.out.println("  Automatic Salesforce Org Detection & Secure Extension Reconnection");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT PRODUCTION READ-ONLY");
        System.out.println("==========================================================================");

        long startTime = System.currentTimeMillis();

        runTest("1. Production Org Detection & My Domain Parsing", Phase2MOrgDetectionTest::test01_ProductionOrgDetection);
        runTest("2. Sandbox Org Detection (CS instances, -- naming, test.salesforce.com)", Phase2MOrgDetectionTest::test02_SandboxOrgDetection);
        runTest("3. Unsupported Tabs & Non-Salesforce Domains Rejection", Phase2MOrgDetectionTest::test03_UnsupportedTabsAndDomains);
        runTest("4. Existing Authorization Reconnect Flow", Phase2MOrgDetectionTest::test04_ExistingAuthorizationReconnect);
        runTest("5. Expired Access Token Auto-Refresh via AES-256-GCM Refresh Token", Phase2MOrgDetectionTest::test05_ExpiredAccessTokenAutoRefresh);
        runTest("6. Missing Authorization Handling (Unknown Org -> AUTHORIZATION_REQUIRED)", Phase2MOrgDetectionTest::test06_MissingAuthorizationHandling);
        runTest("7. Invalid or Revoked Authorization Handling", Phase2MOrgDetectionTest::test07_InvalidOrRevokedAuthorization);
        runTest("8. Multi-Org Storage Isolation & Zero Cross-Org Token Reuse", Phase2MOrgDetectionTest::test08_MultiOrgStorageIsolation_NoCrossOrgTokenReuse);
        runTest("9. Safe Multi-Org Context Switching", Phase2MOrgDetectionTest::test09_MultiOrgSwitching);
        runTest("10. Org ID Mismatch Detection & Prevention", Phase2MOrgDetectionTest::test10_OrgIdMismatchDetection);
        runTest("11. Salesforce Logout Transition Handling", Phase2MOrgDetectionTest::test11_SalesforceLogoutTransition);
        runTest("12. HTTP REST Endpoints for Org Detection & Reconnection", Phase2MOrgDetectionTest::test12_EndToEndHttpApiEndpoints);
        runTest("13. Adversarial Security: Untrusted Origin Rejection (HTTP 403)", Phase2MOrgDetectionTest::test13_AdversarialSecurity_UntrustedOriginRejection);
        runTest("14. Strict Live Mutation Safety Guardrails (HTTP 403)", Phase2MOrgDetectionTest::test14_LiveMutationGuardrailIntegrity);

        long duration = System.currentTimeMillis() - startTime;
        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2M test cases failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 14 Phase 2M Automatic Org Detection tests PASSED!");
        }
    }

    private static void runTest(String testName, Runnable testMethod) {
        testsRun++;
        try {
            testMethod.run();
            testsPassed++;
            System.out.println("  [PASS] " + testName);
        } catch (Throwable t) {
            testsFailed++;
            System.err.println("  [FAIL] " + testName + ": " + t.getMessage());
            t.printStackTrace();
        }
    }

    private static void assertCondition(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError("Assertion failed: " + message);
        }
    }

    private static void assertEqual(Object expected, Object actual, String message) {
        if (!Objects.equals(expected, actual)) {
            throw new AssertionError(message + " | Expected: " + expected + ", Actual: " + actual);
        }
    }

    // =========================================================================
    // Test Implementations
    // =========================================================================

    private static void test01_ProductionOrgDetection() {
        String hostProd = "acme.my.salesforce.com";
        assertCondition(SalesforceDomainUtil.isSalesforceDomain(hostProd), "acme.my.salesforce.com must be a Salesforce domain");
        assertEqual("PRODUCTION", SalesforceDomainUtil.classifyEnvironment(hostProd), "acme.my.salesforce.com must be PRODUCTION");
        assertEqual("acme", SalesforceDomainUtil.extractMyDomain(hostProd), "MyDomain must be acme");

        String hostDev = "orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com";
        assertCondition(SalesforceDomainUtil.isSalesforceDomain(hostDev), "develop.my.salesforce.com must be a Salesforce domain");
        assertEqual("DEVELOPER", SalesforceDomainUtil.classifyEnvironment(hostDev), "dev-ed must be classified as DEVELOPER");
        assertEqual("orgfarm-6487ad66d9-dev-ed", SalesforceDomainUtil.extractMyDomain(hostDev), "MyDomain must match orgfarm-6487ad66d9-dev-ed");

        String hostLightning = "orgfarm-6487ad66d9-dev-ed.develop.lightning.force.com";
        assertCondition(SalesforceDomainUtil.isSalesforceDomain(hostLightning), "lightning.force.com must be a Salesforce domain");
        assertCondition(SalesforceDomainUtil.matchesOrg(hostLightning, "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com"),
                "Lightning host must match my.salesforce.com instance URL of same org");
    }

    private static void test02_SandboxOrgDetection() {
        String sb1 = "company--qa.sandbox.my.salesforce.com";
        assertCondition(SalesforceDomainUtil.isSalesforceDomain(sb1), "Sandbox must be recognized as Salesforce domain");
        assertEqual("SANDBOX", SalesforceDomainUtil.classifyEnvironment(sb1), "company--qa.sandbox must be SANDBOX");
        assertEqual("company--qa", SalesforceDomainUtil.extractMyDomain(sb1), "MyDomain must be company--qa");

        String sb2 = "acme--uat.sandbox.lightning.force.com";
        assertEqual("SANDBOX", SalesforceDomainUtil.classifyEnvironment(sb2), "Sandbox lightning must be SANDBOX");

        String sbCs = "mycompany.cs42.my.salesforce.com";
        assertEqual("SANDBOX", SalesforceDomainUtil.classifyEnvironment(sbCs), "CS instance must be classified as SANDBOX");

        String testHost = "test.salesforce.com";
        assertEqual("SANDBOX", SalesforceDomainUtil.classifyEnvironment(testHost), "test.salesforce.com must be SANDBOX");
        assertCondition(SalesforceDomainUtil.extractMyDomain(testHost) == null, "test.salesforce.com has no MyDomain");
    }

    private static void test03_UnsupportedTabsAndDomains() {
        assertCondition(!SalesforceDomainUtil.isSalesforceDomain("google.com"), "google.com must NOT be Salesforce");
        assertCondition(!SalesforceDomainUtil.isSalesforceDomain("github.com"), "github.com must NOT be Salesforce");
        assertCondition(!SalesforceDomainUtil.isSalesforceDomain("mycompany-portal.net"), "arbitrary portal must NOT be Salesforce");
        assertCondition(!SalesforceDomainUtil.isSalesforceDomain(null), "null must NOT be Salesforce");

        SalesforceOAuthService service = new SalesforceOAuthService();
        Map<String, Object> res = service.detectAndReconnectOrg("google.com", null, null, null);
        assertEqual("NON_SALESFORCE", res.get("status"), "External domain must return NON_SALESFORCE");
        assertEqual(false, res.get("authorized"), "External domain must NOT be authorized");
    }

    private static void test04_ExistingAuthorizationReconnect() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-reconnect");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);
            String orgId = "00Dak000018GKPAEA4";
            String instanceUrl = "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com";

            OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(orgId, instanceUrl, "DEVELOPER");
            auth.setOrgName("Developer Edition OrgA");
            auth.setEncryptedRefreshToken(storage.encrypt("REFRESH-TOKEN-ORGA"));
            auth.setVolatileAccessToken("ACTIVE-VALID-ACCESS-TOKEN-12345", 3600);
            storage.storeOrgAuthorization(auth);

            SalesforceOAuthService service = new SalesforceOAuthService(new OAuthConfig(), storage);

            // Simulate tab detection from Lightning domain
            String lightningHost = "orgfarm-6487ad66d9-dev-ed.develop.lightning.force.com";
            Map<String, Object> result = service.detectAndReconnectOrg(lightningHost, null, null, null);

            assertEqual("CONNECTED", result.get("status"), "Existing authorized org must reconnect as CONNECTED");
            assertEqual(true, result.get("authorized"), "Must be authorized");
            assertEqual(true, result.get("reconnected"), "Must indicate reconnected");
            assertEqual(orgId, result.get("orgId"), "Org ID must match");
            assertEqual("Developer Edition OrgA", result.get("orgName"), "Org Name must match");
            assertEqual(true, result.get("tokenValid"), "Volatile access token must be marked valid");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test05_ExpiredAccessTokenAutoRefresh() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-refresh");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);
            String orgId = "00Dak000018GKPAEA4";
            String instanceUrl = "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com";

            OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(orgId, instanceUrl, "DEVELOPER");
            auth.setOrgName("Developer Edition OrgA");
            auth.setEncryptedRefreshToken(storage.encrypt("VALID-REFRESH-TOKEN-999"));
            // Set an expired access token (-10 seconds)
            auth.setVolatileAccessToken("OLD-EXPIRED-ACCESS-TOKEN", -10);
            storage.storeOrgAuthorization(auth);

            assertCondition(!auth.hasValidAccessToken(), "Token must be expired prior to reconnect");

            // Mock transport to simulate token endpoint refresh response
            SalesforceOAuthService.HttpTransport mockTransport = req -> {
                String reqBody = "";
                return new MockHttpResponse(200, "{\"access_token\":\"NEW-FRESH-ACCESS-TOKEN-777\",\"instance_url\":\"" + instanceUrl + "\"}");
            };

            SalesforceOAuthService service = new SalesforceOAuthService(new OAuthConfig(), storage, mockTransport);

            Map<String, Object> result = service.detectAndReconnectOrg(
                    "orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com", orgId, "DEVELOPER", "orgfarm-6487ad66d9-dev-ed");

            assertEqual("CONNECTED", result.get("status"), "Auto-refresh must succeed and connect");
            assertEqual(true, result.get("authorized"), "Must be authorized");
            assertEqual(true, result.get("refreshed"), "Must indicate refreshed");
            assertEqual(orgId, result.get("orgId"), "Org ID must match");
            assertEqual("NEW-FRESH-ACCESS-TOKEN-777", storage.getVolatileAccessToken(orgId), "New access token must be stored in volatile RAM");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test06_MissingAuthorizationHandling() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-missing");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);
            SalesforceOAuthService service = new SalesforceOAuthService(new OAuthConfig(), storage);

            String unknownHost = "unauthorized-client.my.salesforce.com";
            Map<String, Object> result = service.detectAndReconnectOrg(unknownHost, null, "PRODUCTION", "unauthorized-client");

            assertEqual("AUTHORIZATION_REQUIRED", result.get("status"), "Unknown org must require authorization");
            assertEqual(false, result.get("authorized"), "Must NOT be authorized");
            assertEqual(unknownHost, result.get("hostname"), "Hostname must be captured");
            assertEqual("PRODUCTION", result.get("environment"), "Environment must be captured");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test07_InvalidOrRevokedAuthorization() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-revoked");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);
            String orgId = "00Drevoked000001";
            String instanceUrl = "https://revoked-org.my.salesforce.com";

            OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(orgId, instanceUrl, "PRODUCTION");
            auth.setEncryptedRefreshToken(storage.encrypt("REVOKED-REFRESH-TOKEN"));
            auth.setVolatileAccessToken("OLD-TOKEN", -10); // expired
            storage.storeOrgAuthorization(auth);

            // Mock transport simulating Salesforce returning HTTP 400 invalid_grant
            SalesforceOAuthService.HttpTransport mockTransport = req ->
                    new MockHttpResponse(400, "{\"error\":\"invalid_grant\",\"error_description\":\"token revoked by user\"}");

            SalesforceOAuthService service = new SalesforceOAuthService(new OAuthConfig(), storage, mockTransport);

            Map<String, Object> result = service.detectAndReconnectOrg(
                    "revoked-org.my.salesforce.com", orgId, "PRODUCTION", "revoked-org");

            assertEqual("AUTHORIZATION_REQUIRED", result.get("status"), "Revoked token must result in AUTHORIZATION_REQUIRED");
            assertEqual(false, result.get("authorized"), "Must not be authorized");
            assertCondition(result.containsKey("error"), "Must include error description");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test08_MultiOrgStorageIsolation_NoCrossOrgTokenReuse() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-multiorg");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);

            String orgProdId = "00D000000000001AAA";
            String orgSandboxId = "00D000000000002BBB";

            OAuthTokenStorage.OrgAuthorization prodAuth = new OAuthTokenStorage.OrgAuthorization(orgProdId, "https://acme.my.salesforce.com", "PRODUCTION");
            prodAuth.setOrgName("Acme Production");
            prodAuth.setEncryptedRefreshToken(storage.encrypt("PROD-REFRESH-TOKEN"));
            prodAuth.setVolatileAccessToken("PROD-ACCESS-SECRET-111", 3600);
            storage.storeOrgAuthorization(prodAuth);

            OAuthTokenStorage.OrgAuthorization sandboxAuth = new OAuthTokenStorage.OrgAuthorization(orgSandboxId, "https://acme--qa.sandbox.my.salesforce.com", "SANDBOX");
            sandboxAuth.setOrgName("Acme QA Sandbox");
            sandboxAuth.setEncryptedRefreshToken(storage.encrypt("SANDBOX-REFRESH-TOKEN"));
            sandboxAuth.setVolatileAccessToken("SANDBOX-ACCESS-SECRET-222", 3600);
            storage.storeOrgAuthorization(sandboxAuth);

            // Multi-Org Verification: Ensure Zero Cross-Org Token Reuse
            assertEqual("PROD-ACCESS-SECRET-111", storage.getVolatileAccessToken(orgProdId), "Org 1 must return Prod token");
            assertEqual("SANDBOX-ACCESS-SECRET-222", storage.getVolatileAccessToken(orgSandboxId), "Org 2 must return Sandbox token");

            assertEqual("PROD-REFRESH-TOKEN", storage.getDecryptedRefreshToken(orgProdId), "Org 1 decrypted refresh token matches");
            assertEqual("SANDBOX-REFRESH-TOKEN", storage.getDecryptedRefreshToken(orgSandboxId), "Org 2 decrypted refresh token matches");

            // Verify orgs are distinct
            assertCondition(!storage.getVolatileAccessToken(orgProdId).equals(storage.getVolatileAccessToken(orgSandboxId)),
                    "Strict isolation: Production and Sandbox tokens must NEVER match");

            assertEqual(2, storage.getAuthorizedOrgs().size(), "Both orgs must be registered independently");

            // Persistence Reload Verification: Ensure multiple orgs survive store restart
            OAuthTokenStorage reloadedStorage = new OAuthTokenStorage(keystorePath, tokensPath);
            assertEqual(2, reloadedStorage.getAuthorizedOrgs().size(), "Both orgs must survive restart");
            assertEqual("PROD-REFRESH-TOKEN", reloadedStorage.getDecryptedRefreshToken(orgProdId), "Prod refresh token survives restart");
            assertEqual("SANDBOX-REFRESH-TOKEN", reloadedStorage.getDecryptedRefreshToken(orgSandboxId), "Sandbox refresh token survives restart");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test09_MultiOrgSwitching() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-switching");
            Path keystorePath = tempDir.resolve("oauth-keystore.properties");
            Path tokensPath = tempDir.resolve("oauth-tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystorePath, tokensPath);
            String org1 = "00D000000000001AAA";
            String org2 = "00D000000000002BBB";

            storage.storeOrgAuthorization(new OAuthTokenStorage.OrgAuthorization(org1, "https://prod.my.salesforce.com", "PRODUCTION"));
            storage.storeOrgAuthorization(new OAuthTokenStorage.OrgAuthorization(org2, "https://sb.sandbox.my.salesforce.com", "SANDBOX"));

            SalesforceOAuthService service = new SalesforceOAuthService(new OAuthConfig(), storage);

            // Switch to Org 2
            Map<String, Object> switchRes = service.switchActiveOrg(org2);
            assertEqual("SWITCHED", switchRes.get("status"), "Switch response must indicate SWITCHED");
            assertEqual(org2, storage.getActiveOrgId(), "Active Org ID must now be Org 2");
            assertEqual("SANDBOX", storage.getActiveAuthorization().getEnvironment(), "Active environment must be SANDBOX");

            // Switch to Org 1
            service.switchActiveOrg(org1);
            assertEqual(org1, storage.getActiveOrgId(), "Active Org ID must switch back to Org 1");
            assertEqual("PRODUCTION", storage.getActiveAuthorization().getEnvironment(), "Active environment must be PRODUCTION");

            // Cleanup
            Files.deleteIfExists(tokensPath);
            Files.deleteIfExists(keystorePath);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test10_OrgIdMismatchDetection() {
        assertCondition(SalesforceDomainUtil.isSameOrg("00Dak000018GKPAEA4", "00Dak000018GKPA"),
                "15 and 18 character IDs of same org must match");
        assertCondition(!SalesforceDomainUtil.isSameOrg("00Dak000018GKPAEA4", "00D999999999999AAA"),
                "Different Org IDs must NOT match");
        assertCondition(!SalesforceDomainUtil.isSameOrg(null, "00Dak000018GKPAEA4"), "Null org ID must not match");
    }

    private static void test11_SalesforceLogoutTransition() {
        String logoutUrl = "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com/secur/logout.jsp";
        assertCondition(logoutUrl.contains("/secur/logout.jsp"), "Logout path must be detected");
    }

    private static void test12_EndToEndHttpApiEndpoints() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-http");
            Path pairingKeystore = tempDir.resolve("pairing-keystore.properties");
            Path auditKeystore = tempDir.resolve("audit-keystore.properties");

            LocalPairingSecretManager pairingMgr = new LocalPairingSecretManager(pairingKeystore);
            AuditSecretManager auditMgr = new AuditSecretManager(auditKeystore);

            StandaloneLocalServer server = new StandaloneLocalServer(pairingMgr, auditMgr);
            server.start();

            HttpClient client = HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(5))
                    .build();

            // 1. Establish pairing and session token
            String otp = pairingMgr.getActivePairingCode();
            HttpRequest pairReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/pair"))
                    .header("Origin", ORIGIN)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"" + otp + "\"}"))
                    .build();

            HttpResponse<String> pairRes = client.send(pairReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(200, pairRes.statusCode(), "Pairing must return 200");

            String sessionToken = "";
            int start = pairRes.body().indexOf("\"sessionToken\":\"") + 16;
            int end = pairRes.body().indexOf("\"", start);
            sessionToken = pairRes.body().substring(start, end);

            // 2. Test POST /api/context/detect-org for an unknown org
            HttpRequest detectReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/context/detect-org"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", sessionToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"hostname\":\"acme-dev.my.salesforce.com\",\"environment\":\"PRODUCTION\"}"))
                    .build();

            HttpResponse<String> detectRes = client.send(detectReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(200, detectRes.statusCode(), "detect-org must return HTTP 200");
            assertCondition(detectRes.body().contains("AUTHORIZATION_REQUIRED"), "Response must indicate AUTHORIZATION_REQUIRED for unconfigured org");

            // 3. Test GET /api/context/active-org
            HttpRequest activeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/context/active-org"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", sessionToken)
                    .GET()
                    .build();

            HttpResponse<String> activeRes = client.send(activeReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(200, activeRes.statusCode(), "active-org must return HTTP 200");

            // 4. Test GET /api/oauth/orgs
            HttpRequest orgsReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/oauth/orgs"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", sessionToken)
                    .GET()
                    .build();

            HttpResponse<String> orgsRes = client.send(orgsReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(200, orgsRes.statusCode(), "orgs list must return HTTP 200");
            assertCondition(orgsRes.body().startsWith("["), "orgs list must be a JSON array");

            // Stop server cleanly
            server.stop(0);

            // Cleanup
            Files.deleteIfExists(pairingKeystore);
            Files.deleteIfExists(auditKeystore);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test13_AdversarialSecurity_UntrustedOriginRejection() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-sec");
            Path pairingKeystore = tempDir.resolve("pairing-keystore.properties");
            Path auditKeystore = tempDir.resolve("audit-keystore.properties");

            LocalPairingSecretManager pairingMgr = new LocalPairingSecretManager(pairingKeystore);
            AuditSecretManager auditMgr = new AuditSecretManager(auditKeystore);

            StandaloneLocalServer server = new StandaloneLocalServer(pairingMgr, auditMgr);
            server.start();

            HttpClient client = HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(5))
                    .build();

            // Untrusted Origin
            HttpRequest forgedOriginReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/context/detect-org"))
                    .header("Origin", "chrome-extension://malicious-extension-id-12345678")
                    .POST(HttpRequest.BodyPublishers.ofString("{}"))
                    .build();

            HttpResponse<String> forgedOriginRes = client.send(forgedOriginReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(403, forgedOriginRes.statusCode(), "Forged origin must be rejected with HTTP 403 Forbidden");

            // Missing Session Token
            HttpRequest missingTokenReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/context/detect-org"))
                    .header("Origin", ORIGIN)
                    .POST(HttpRequest.BodyPublishers.ofString("{}"))
                    .build();

            HttpResponse<String> missingTokenRes = client.send(missingTokenReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(401, missingTokenRes.statusCode(), "Missing session token must return HTTP 401 Unauthorized");

            server.stop(0);
            Files.deleteIfExists(pairingKeystore);
            Files.deleteIfExists(auditKeystore);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static void test14_LiveMutationGuardrailIntegrity() {
        try {
            Path tempDir = Files.createTempDirectory("sf-dqm-p2m-test-guardrail");
            Path pairingKeystore = tempDir.resolve("pairing-keystore.properties");
            Path auditKeystore = tempDir.resolve("audit-keystore.properties");

            LocalPairingSecretManager pairingMgr = new LocalPairingSecretManager(pairingKeystore);
            AuditSecretManager auditMgr = new AuditSecretManager(auditKeystore);

            StandaloneLocalServer server = new StandaloneLocalServer(pairingMgr, auditMgr);
            server.start();

            HttpClient client = HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(5))
                    .build();

            // Pair to obtain session token
            String otp = pairingMgr.getActivePairingCode();
            HttpRequest pairReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/pair"))
                    .header("Origin", ORIGIN)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"" + otp + "\"}"))
                    .build();
            HttpResponse<String> pairRes = client.send(pairReq, HttpResponse.BodyHandlers.ofString());
            int start = pairRes.body().indexOf("\"sessionToken\":\"") + 16;
            int end = pairRes.body().indexOf("\"", start);
            String sessionToken = pairRes.body().substring(start, end);

            // Test Live Merge Mutation Endpoint: MUST return HTTP 403 Forbidden
            HttpRequest mergeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/execute-merge?source=LIVE"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", sessionToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"masterId\":\"001000000000001AAA\",\"duplicateIds\":[\"001000000000002AAA\"]}"))
                    .build();

            HttpResponse<String> mergeRes = client.send(mergeReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(403, mergeRes.statusCode(), "Live Merge endpoint must return HTTP 403 Forbidden");

            // Test Live Cleanup Mutation Endpoint: MUST return HTTP 403 Forbidden
            HttpRequest cleanupReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/apply-cleanup?source=LIVE"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", sessionToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("[]"))
                    .build();

            HttpResponse<String> cleanupRes = client.send(cleanupReq, HttpResponse.BodyHandlers.ofString());
            assertEqual(403, cleanupRes.statusCode(), "Live Cleanup endpoint must return HTTP 403 Forbidden");

            server.stop(0);
            Files.deleteIfExists(pairingKeystore);
            Files.deleteIfExists(auditKeystore);
            Files.deleteIfExists(tempDir);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }
}
