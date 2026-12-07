package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.SalesforceDomainUtil;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.fixtures.MockOrgFixtures;
import com.salesforce.dataquality.model.proposal.ExecutionProposal;
import com.salesforce.dataquality.service.*;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.*;

/**
 * Phase 2N: Multi-Org Architecture & Isolation Engine Test Suite.
 *
 * Verifies all 10 mandatory Phase 2N requirements on pure JDK 17 LTS:
 * 1. Real Developer Edition OrgA preservation and non-mock identification (isMock = false)
 * 2. Mock Org Fixtures loading, tagging, and metadata validation (isMock = true, [FIXTURE] prefix)
 * 3. Multi-Org Registry safe serialization (Zero token leakage in API responses)
 * 4. Multi-Org Token & Secret Isolation (RAM-only volatile tokens isolated per Org ID)
 * 5. Multi-Org Context Switching & Active Org Resolution
 * 6. Live Record Cache Isolation on Org Switch (Purging prevents cross-tenant data bleed)
 * 7. Proposal Multi-Tenant Isolation & Cross-Org Execution Prevention (ORG_MISMATCH)
 * 8. Mock Org Fixture Unloading & Clean Single-Org Graceful Usability
 * 9. HTTP REST Endpoints (/api/fixtures/mock-orgs, /api/fixtures/mock-orgs/load, /api/oauth/orgs, /api/oauth/switch-org, /api/fixtures/mock-orgs/unload)
 * 10. Strict Production Read-Only Safety Across All Orgs (HTTP 403 on live merge/cleanup)
 */
public class Phase2NMultiOrgTest {

    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    private static final String EXTENSION_ID = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
    private static final String ORIGIN = "chrome-extension://" + EXTENSION_ID;

    private static final String REAL_DEV_ORG_ID = "00Dak000018GKPAEA4";
    private static final String REAL_DEV_INSTANCE = "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com";
    private static final String REAL_DEV_NAME = "Developer Edition OrgA";

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2N TEST SUITE");
        System.out.println("  Multi-Org Architecture & Isolation with Mock Org Fixtures");
        System.out.println("  Environment: Pure JDK 17 LTS | Mode: STRICT PRODUCTION READ-ONLY");
        System.out.println("==========================================================================");

        long startTime = System.currentTimeMillis();

        runTest("1. Real Developer Edition OrgA Preservation & Non-Mock Identification", Phase2NMultiOrgTest::test01_RealOrgPreservation);
        runTest("2. Mock Org Fixtures Loading, Tagging & Metadata Validation", Phase2NMultiOrgTest::test02_MockOrgFixturesValidation);
        runTest("3. Multi-Org Registry Safe Serialization (Zero Secrets Exposed)", Phase2NMultiOrgTest::test03_SafeSerialization);
        runTest("4. Multi-Org Token & Secret Isolation (RAM-only per Org ID)", Phase2NMultiOrgTest::test04_TokenAndSecretIsolation);
        runTest("5. Multi-Org Context Switching & Active Org Resolution", Phase2NMultiOrgTest::test05_ContextSwitching);
        runTest("6. Live Record Cache Isolation on Org Switch (Anti-Bleed)", Phase2NMultiOrgTest::test06_CacheIsolationOnOrgSwitch);
        runTest("7. Proposal Multi-Tenant Isolation & Cross-Org Execution Prevention (ORG_MISMATCH)", Phase2NMultiOrgTest::test07_ProposalMultiTenantIsolation);
        runTest("8. Mock Org Fixture Unloading & Clean Single-Org Graceful Usability", Phase2NMultiOrgTest::test08_UnloadAndSingleOrgUsability);
        runTest("9. HTTP REST Endpoints for Multi-Org Management & Fixtures", Phase2NMultiOrgTest::test09_HttpApiEndpoints);
        runTest("10. Strict Production Read-Only Safety Across All Orgs (HTTP 403)", Phase2NMultiOrgTest::test10_ReadOnlySafetyAcrossAllOrgs);

        long duration = System.currentTimeMillis() - startTime;
        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2N test cases failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 10 Phase 2N Multi-Org Architecture & Isolation tests PASSED!");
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

    private static void assertTrue(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static void assertEquals(Object expected, Object actual, String message) {
        if (!Objects.equals(expected, actual)) {
            throw new AssertionError(message + " (Expected: " + expected + ", Actual: " + actual + ")");
        }
    }

    // -------------------------------------------------------------------------
    // Test 1: Real Developer Edition OrgA Preservation & Non-Mock Identification
    // -------------------------------------------------------------------------
    private static void test01_RealOrgPreservation() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test1-");
            Path keystore = tempDir.resolve("keystore.properties");
            Path tokens = tempDir.resolve("tokens.properties");

            OAuthTokenStorage storage = new OAuthTokenStorage(keystore, tokens);

            // Register real Developer Edition OrgA
            OAuthTokenStorage.OrgAuthorization realOrg = new OAuthTokenStorage.OrgAuthorization(
                    REAL_DEV_ORG_ID, REAL_DEV_INSTANCE, "DEVELOPER");
            realOrg.setOrgName(REAL_DEV_NAME);
            realOrg.setMock(false);
            realOrg.setEncryptedRefreshToken(storage.encrypt("real_refresh_token_dev_ed_org_a_secure"));
            storage.storeOrgAuthorization(realOrg);

            // Verify real org properties
            OAuthTokenStorage.OrgAuthorization retrieved = storage.findOrgById(REAL_DEV_ORG_ID);
            assertTrue(retrieved != null, "Real OrgA must be retrievable from storage");
            assertEquals(REAL_DEV_ORG_ID, retrieved.getOrgId(), "Org ID must match real Dev Edition Org");
            assertEquals("DEVELOPER", retrieved.getEnvironment(), "Environment must be DEVELOPER");
            assertTrue(!retrieved.isMock(), "Real OrgA must have isMock = false");
            assertTrue(!MockOrgFixtures.isMockOrg(retrieved.getOrgId()), "Real Org ID must not be classified as mock fixture");

            // Verify active org default
            assertEquals(REAL_DEV_ORG_ID, storage.getActiveOrgId(), "Real OrgA must be set as active org");
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 2: Mock Org Fixtures Loading, Tagging & Metadata Validation
    // -------------------------------------------------------------------------
    private static void test02_MockOrgFixturesValidation() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test2-");
            OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("k.props"), tempDir.resolve("t.props"));

            // Load mock fixtures
            storage.loadMockFixtures();

            OAuthTokenStorage.OrgAuthorization sandbox = storage.findOrgById(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
            assertTrue(sandbox != null, "Mock Sandbox fixture must be loaded");
            assertTrue(sandbox.isMock(), "Mock Sandbox must have isMock = true");
            assertTrue(sandbox.getOrgName().contains("[FIXTURE]"), "Mock Sandbox name must contain [FIXTURE] prefix");
            assertEquals("SANDBOX", sandbox.getEnvironment(), "Mock Sandbox environment must be SANDBOX");
            assertEquals(MockOrgFixtures.FIXTURE_SANDBOX_MY_DOMAIN, sandbox.getMyDomain(), "My Domain must match fixture");

            OAuthTokenStorage.OrgAuthorization emeaProd = storage.findOrgById(MockOrgFixtures.FIXTURE_PROD_ORG_ID);
            assertTrue(emeaProd != null, "Mock EMEA Prod fixture must be loaded");
            assertTrue(emeaProd.isMock(), "Mock EMEA Prod must have isMock = true");
            assertTrue(emeaProd.getOrgName().contains("[FIXTURE]"), "Mock EMEA Prod name must contain [FIXTURE] prefix");
            assertEquals("PRODUCTION", emeaProd.getEnvironment(), "Mock EMEA Prod environment must be PRODUCTION");

            List<Map<String, Object>> defs = MockOrgFixtures.getFixtureDefinitions();
            assertEquals(2, defs.size(), "Exactly 2 mock org fixture definitions must be defined");
            for (Map<String, Object> def : defs) {
                assertTrue(Boolean.TRUE.equals(def.get("isMock")), "Fixture definition must have isMock = true");
                assertTrue(Boolean.TRUE.equals(def.get("isFixture")), "Fixture definition must have isFixture = true");
            }
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 3: Multi-Org Registry Safe Serialization (Zero Secrets Exposed)
    // -------------------------------------------------------------------------
    private static void test03_SafeSerialization() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test3-");
            OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("k.props"), tempDir.resolve("t.props"));

            OAuthTokenStorage.OrgAuthorization auth = MockOrgFixtures.createSandboxFixture(storage);
            auth.setVolatileAccessToken("super_secret_access_token_12345", 3600);

            Map<String, Object> safeMap = auth.toSafeMap();

            assertTrue(!safeMap.containsKey("volatileAccessToken"), "Safe map must NEVER contain volatileAccessToken");
            assertTrue(!safeMap.containsKey("encryptedRefreshToken"), "Safe map must NEVER contain encryptedRefreshToken");
            assertTrue(!safeMap.containsKey("refreshToken"), "Safe map must NEVER contain refreshToken");
            assertTrue(Boolean.TRUE.equals(safeMap.get("hasValidAccessToken")), "Safe map must contain hasValidAccessToken indicator");
            assertTrue(Boolean.TRUE.equals(safeMap.get("hasRefreshToken")), "Safe map must contain hasRefreshToken indicator");
            assertTrue(Boolean.TRUE.equals(safeMap.get("isMock")), "Safe map must contain isMock flag");
            assertTrue(Boolean.TRUE.equals(safeMap.get("isFixture")), "Safe map must contain isFixture flag");
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 4: Multi-Org Token & Secret Isolation (RAM-only per Org ID)
    // -------------------------------------------------------------------------
    private static void test04_TokenAndSecretIsolation() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test4-");
            OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("k.props"), tempDir.resolve("t.props"));

            // Register Real OrgA
            OAuthTokenStorage.OrgAuthorization orgA = new OAuthTokenStorage.OrgAuthorization(
                    REAL_DEV_ORG_ID, REAL_DEV_INSTANCE, "DEVELOPER");
            orgA.setEncryptedRefreshToken(storage.encrypt("refresh_token_org_a_secret"));
            storage.storeOrgAuthorization(orgA);
            storage.setSessionTokens(REAL_DEV_ORG_ID, "access_token_org_a_vol", 3600);

            // Load Mock Fixtures
            storage.loadMockFixtures();
            storage.setSessionTokens(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID, "access_token_sandbox_b_vol", 3600);
            storage.setSessionTokens(MockOrgFixtures.FIXTURE_PROD_ORG_ID, "access_token_emea_c_vol", 3600);

            // Verify strict volatile token isolation
            assertEquals("access_token_org_a_vol", storage.getVolatileAccessToken(REAL_DEV_ORG_ID),
                    "OrgA volatile token must match OrgA token");
            assertEquals("access_token_sandbox_b_vol", storage.getVolatileAccessToken(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID),
                    "Sandbox volatile token must match Sandbox token");
            assertEquals("access_token_emea_c_vol", storage.getVolatileAccessToken(MockOrgFixtures.FIXTURE_PROD_ORG_ID),
                    "EMEA Prod volatile token must match EMEA token");

            // Verify refresh token decryption isolation
            assertEquals("refresh_token_org_a_secret", storage.getDecryptedRefreshToken(REAL_DEV_ORG_ID),
                    "Decrypted refresh token for OrgA must be OrgA secret");
            assertEquals("mock_refresh_token_sandbox_cs88_secure_99182", storage.getDecryptedRefreshToken(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID),
                    "Decrypted refresh token for Sandbox must be Sandbox fixture secret");

            // Unknown org must return null
            assertTrue(storage.getVolatileAccessToken("00D000000000UNKNOWN") == null,
                    "Unknown Org ID must return null access token");
            assertTrue(storage.getDecryptedRefreshToken("00D000000000UNKNOWN") == null,
                    "Unknown Org ID must return null refresh token");
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 5: Multi-Org Context Switching & Active Org Resolution
    // -------------------------------------------------------------------------
    private static void test05_ContextSwitching() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test5-");
            OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("k.props"), tempDir.resolve("t.props"));

            OAuthTokenStorage.OrgAuthorization orgA = new OAuthTokenStorage.OrgAuthorization(
                    REAL_DEV_ORG_ID, REAL_DEV_INSTANCE, "DEVELOPER");
            storage.storeOrgAuthorization(orgA);
            storage.loadMockFixtures();

            OAuthConfig config = new OAuthConfig();
            SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, null);

            // Initial active org should be OrgA
            assertEquals(REAL_DEV_ORG_ID, storage.getActiveOrgId(), "Default active org must be OrgA");

            // Switch to Mock Sandbox
            Map<String, Object> switchRes1 = oauthService.switchActiveOrg(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
            assertEquals("SWITCHED", switchRes1.get("status"), "Switch response status must be SWITCHED");
            assertEquals(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID, switchRes1.get("activeOrgId"), "Active Org ID must be Sandbox");
            assertEquals(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID, storage.getActiveOrgId(), "Storage active org must be updated to Sandbox");

            // Switch back to Real OrgA
            Map<String, Object> switchRes2 = oauthService.switchActiveOrg(REAL_DEV_ORG_ID);
            assertEquals(REAL_DEV_ORG_ID, switchRes2.get("activeOrgId"), "Active Org ID must be OrgA");
            assertEquals(REAL_DEV_ORG_ID, storage.getActiveOrgId(), "Storage active org must be OrgA");

            // Attempt switch to invalid org -> IllegalArgumentException
            try {
                oauthService.switchActiveOrg("00D999999999INVALID");
                throw new AssertionError("Switching to unknown org must throw IllegalArgumentException");
            } catch (IllegalArgumentException expected) {
                assertTrue(expected.getMessage().contains("Unknown Org ID"), "Exception message must state unknown org ID");
            }
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 6: Live Record Cache Isolation on Org Switch (Anti-Bleed)
    // -------------------------------------------------------------------------
    private static void test06_CacheIsolationOnOrgSwitch() {
        try {
            OAuthConfig config = new OAuthConfig();
            OAuthTokenStorage storage = new OAuthTokenStorage();
            SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage, null);
            SalesforceLiveRecordService liveRecordService = new SalesforceLiveRecordService(oauthService);

            // Simulate population of live cache under active org
            Map<String, Object> dummyAccount = new LinkedHashMap<>();
            dummyAccount.put("Id", "001ak000001DEMOORG");
            dummyAccount.put("Name", "OrgA Test Account");

            liveRecordService.getLiveRecordCache().put("ACCOUNT", new SalesforceLiveRecordService.LiveRecordBatch(
                    "Account", 1, List.of(dummyAccount), null));
            liveRecordService.getDescribeCache().put("ACCOUNT", Map.of("fields", List.of("Id", "Name")));

            assertTrue(!liveRecordService.getLiveRecordCache().isEmpty(), "Live cache must be populated before switch");
            assertTrue(!liveRecordService.getDescribeCache().isEmpty(), "Describe cache must be populated before switch");

            // Simulate org switch event with cache purge
            liveRecordService.clearLiveCache();

            assertTrue(liveRecordService.getLiveRecordCache().isEmpty(), "Live record cache must be completely empty after purge");
            assertTrue(liveRecordService.getDescribeCache().isEmpty(), "Describe cache must be completely empty after purge");
            assertTrue(liveRecordService.getCachedLiveBatch("Account") == null, "Cached batch for Account must be null after switch");
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 7: Proposal Multi-Tenant Isolation & Cross-Org Execution Prevention
    // -------------------------------------------------------------------------
    private static void test07_ProposalMultiTenantIsolation() {
        try {
            ApprovalGatedExecutionEngine engine = new ApprovalGatedExecutionEngine();

            List<Map<String, Object>> records = new ArrayList<>();
            Map<String, Object> r1 = new LinkedHashMap<>();
            r1.put("Id", "001000000000001AAA");
            r1.put("Name", "Acme Master");
            r1.put("Phone", "555-1000");
            r1.put("LastModifiedDate", Instant.now().toString());

            Map<String, Object> r2 = new LinkedHashMap<>();
            r2.put("Id", "001000000000002AAA");
            r2.put("Name", "Acme Secondary");
            r2.put("Phone", "555-2000");
            r2.put("LastModifiedDate", Instant.now().toString());

            records.add(r1);
            records.add(r2);

            // Create proposal tagged with Real OrgA
            ExecutionProposal proposal = engine.createMergeProposal(
                    "Account", "001000000000001AAA", List.of("001000000000002AAA"),
                    records, "ATTRIBUTE_CONSOLIDATION", 15, REAL_DEV_ORG_ID);

            assertEquals(REAL_DEV_ORG_ID, proposal.getOrgId(), "Proposal must hold OrgA orgId");

            // 1. Preview under matching org (OrgA) -> succeeds
            ExecutionProposal previewed = engine.previewProposal(proposal.getProposalId(), REAL_DEV_ORG_ID);
            assertTrue(previewed != null, "Preview under matching org must succeed");

            // 2. Preview under different org (Mock Sandbox) -> throws ORG_MISMATCH
            try {
                engine.previewProposal(proposal.getProposalId(), MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
                throw new AssertionError("Previewing proposal under mismatched org must fail");
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                assertEquals(400, ee.getHttpStatus(), "HTTP status must be 400");
                assertEquals("ORG_MISMATCH", ee.getErrorCode(), "Error code must be ORG_MISMATCH");
            }

            // 3. Approve under mismatched org -> throws ORG_MISMATCH
            try {
                engine.approveProposal(proposal.getProposalId(), "AdminUser", "Approve", MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
                throw new AssertionError("Approving proposal under mismatched org must fail");
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                assertEquals(400, ee.getHttpStatus(), "HTTP status must be 400");
                assertEquals("ORG_MISMATCH", ee.getErrorCode(), "Error code must be ORG_MISMATCH");
            }

            // 4. Approve under correct org (OrgA) -> succeeds
            ExecutionProposal approved = engine.approveProposal(proposal.getProposalId(), "AdminUser", "Approved for OrgA", REAL_DEV_ORG_ID);
            assertTrue(approved.isUserApproved(), "Proposal must be approved");

            // 5. Execute under mismatched org -> throws ORG_MISMATCH
            try {
                engine.executeMergeProposal(proposal.getProposalId(), records, "Description", "Merged", false, false, MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
                throw new AssertionError("Executing proposal under mismatched org must fail");
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                assertEquals(400, ee.getHttpStatus(), "HTTP status must be 400");
                assertEquals("ORG_MISMATCH", ee.getErrorCode(), "Error code must be ORG_MISMATCH");
            }
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 8: Mock Org Fixture Unloading & Clean Single-Org Graceful Usability
    // -------------------------------------------------------------------------
    private static void test08_UnloadAndSingleOrgUsability() {
        try {
            Path tempDir = Files.createTempDirectory("phase2n-test8-");
            OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("k.props"), tempDir.resolve("t.props"));

            // Real OrgA registered
            OAuthTokenStorage.OrgAuthorization orgA = new OAuthTokenStorage.OrgAuthorization(
                    REAL_DEV_ORG_ID, REAL_DEV_INSTANCE, "DEVELOPER");
            orgA.setMock(false);
            storage.storeOrgAuthorization(orgA);

            // Load mock fixtures
            storage.loadMockFixtures();
            assertEquals(3, storage.getAuthorizedOrgs().size(), "Must have 3 orgs when fixtures are loaded");

            // Switch to mock fixture
            storage.setActiveOrgId(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
            assertEquals(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID, storage.getActiveOrgId(), "Active org must be Sandbox fixture");

            // Unload mock fixtures
            storage.unloadMockFixtures();

            assertEquals(1, storage.getAuthorizedOrgs().size(), "Must have exactly 1 org after unloading fixtures");
            assertTrue(storage.findOrgById(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID) == null, "Sandbox fixture must be removed");
            assertTrue(storage.findOrgById(MockOrgFixtures.FIXTURE_PROD_ORG_ID) == null, "EMEA Prod fixture must be removed");
            assertTrue(storage.findOrgById(REAL_DEV_ORG_ID) != null, "Real OrgA must be completely intact");

            // Active org must automatically revert to Real OrgA
            assertEquals(REAL_DEV_ORG_ID, storage.getActiveOrgId(), "Active org must revert cleanly to Real OrgA");
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    // -------------------------------------------------------------------------
    // Test 9: HTTP REST Endpoints for Multi-Org Management & Fixtures
    // -------------------------------------------------------------------------
    private static void test09_HttpApiEndpoints() {
        StandaloneLocalServer server = null;
        try {
            server = new StandaloneLocalServer(EXTENSION_ID);
            server.start();

            HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
            LocalPairingSecretManager secretMgr = new LocalPairingSecretManager();
            String clientSecret = secretMgr.getPairedClientSecret();

            // Handshake for session token
            HttpRequest handshakeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/handshake"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Client-Secret", clientSecret)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();
            HttpResponse<String> handshakeRes = client.send(handshakeReq, HttpResponse.BodyHandlers.ofString());
            String token = extractField(handshakeRes.body(), "sessionToken");

            // 1. GET /api/fixtures/mock-orgs
            HttpRequest fixturesReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/fixtures/mock-orgs"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .GET()
                    .build();
            HttpResponse<String> fixturesRes = client.send(fixturesReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, fixturesRes.statusCode(), "GET /api/fixtures/mock-orgs must return 200");
            assertTrue(fixturesRes.body().contains("FIXTURE"), "Response must list fixtures");
            assertTrue(fixturesRes.body().contains("isMock\":true"), "Response must flag isMock = true");

            // 2. POST /api/fixtures/mock-orgs/load
            HttpRequest loadReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/fixtures/mock-orgs/load"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();
            HttpResponse<String> loadRes = client.send(loadReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, loadRes.statusCode(), "POST /api/fixtures/mock-orgs/load must return 200");
            assertTrue(loadRes.body().contains("LOADED"), "Response must indicate LOADED status");

            // 3. GET /api/oauth/orgs
            HttpRequest orgsReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/oauth/orgs"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .GET()
                    .build();
            HttpResponse<String> orgsRes = client.send(orgsReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, orgsRes.statusCode(), "GET /api/oauth/orgs must return 200");
            assertTrue(orgsRes.body().contains(MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID), "Orgs list must include Sandbox fixture");

            // 4. POST /api/oauth/switch-org to Mock Sandbox
            HttpRequest switchReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/oauth/switch-org"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(
                            "{\"orgId\":\"" + MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID + "\"}"))
                    .build();
            HttpResponse<String> switchRes = client.send(switchReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, switchRes.statusCode(), "Switching to mock sandbox must return 200");
            assertTrue(switchRes.body().contains("SWITCHED"), "Status must be SWITCHED");

            // 5. POST /api/fixtures/mock-orgs/unload
            HttpRequest unloadReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/fixtures/mock-orgs/unload"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();
            HttpResponse<String> unloadRes = client.send(unloadReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(200, unloadRes.statusCode(), "POST /api/fixtures/mock-orgs/unload must return 200");
            assertTrue(unloadRes.body().contains("UNLOADED"), "Response must indicate UNLOADED status");
        } catch (Exception e) {
            throw new RuntimeException(e);
        } finally {
            if (server != null) server.stop();
        }
    }

    // -------------------------------------------------------------------------
    // Test 10: Strict Production Read-Only Safety Across All Orgs
    // -------------------------------------------------------------------------
    private static void test10_ReadOnlySafetyAcrossAllOrgs() {
        StandaloneLocalServer server = null;
        try {
            server = new StandaloneLocalServer(EXTENSION_ID);
            server.start();

            HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
            LocalPairingSecretManager secretMgr = new LocalPairingSecretManager();
            String clientSecret = secretMgr.getPairedClientSecret();

            HttpRequest handshakeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/handshake"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Client-Secret", clientSecret)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();
            HttpResponse<String> handshakeRes = client.send(handshakeReq, HttpResponse.BodyHandlers.ofString());
            String token = extractField(handshakeRes.body(), "sessionToken");

            // Live merge execution attempt -> MUST return HTTP 403 Forbidden
            HttpRequest mergeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/execute-merge?source=LIVE"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .POST(HttpRequest.BodyPublishers.ofString("{\"masterId\":\"001000000000001AAA\"}"))
                    .build();
            HttpResponse<String> mergeRes = client.send(mergeReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(403, mergeRes.statusCode(), "Live merge must return HTTP 403 Forbidden");
            assertTrue(mergeRes.body().contains("Read-only mode active") || mergeRes.body().contains("Strict Production Read-Only Mode") || mergeRes.body().contains("prohibited"),
                    "Response body must state read-only mode is active");

            // Live cleanup execution attempt -> MUST return HTTP 403 Forbidden
            HttpRequest cleanReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/apply-cleanup?source=LIVE"))
                    .header("Origin", ORIGIN)
                    .header("X-Extension-Session-Token", token)
                    .POST(HttpRequest.BodyPublishers.ofString("{\"items\":[]}"))
                    .build();
            HttpResponse<String> cleanRes = client.send(cleanReq, HttpResponse.BodyHandlers.ofString());
            assertEquals(403, cleanRes.statusCode(), "Live cleanup must return HTTP 403 Forbidden");
            assertTrue(cleanRes.body().contains("Read-only mode active") || cleanRes.body().contains("Strict Production Read-Only Mode") || cleanRes.body().contains("prohibited"),
                    "Response body must state read-only mode is active");
        } catch (Exception e) {
            throw new RuntimeException(e);
        } finally {
            if (server != null) server.stop();
        }
    }

    private static String extractField(String json, String field) {
        if (json == null) return null;
        String needle = "\"" + field + "\":\"";
        int idx = json.indexOf(needle);
        if (idx == -1) return null;
        int start = idx + needle.length();
        int end = json.indexOf("\"", start);
        return end != -1 ? json.substring(start, end) : null;
    }
}
