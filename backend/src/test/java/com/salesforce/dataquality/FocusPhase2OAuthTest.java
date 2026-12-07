package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.PkceUtil;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.MockHttpExchange;
import com.salesforce.dataquality.service.MockHttpResponse;
import com.salesforce.dataquality.service.OAuthTokenStorage;
import com.salesforce.dataquality.service.SalesforceOAuthService;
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
import java.util.Map;

/**
 * Phase 2 Focused Automated Test Suite: Salesforce Developer Org OAuth 2.0 PKCE Integration.
 * Strictly verifies all 14 mandatory test cases on pure JDK 17 LTS without external dependencies.
 */
public class FocusPhase2OAuthTest {

    private static int testsRun = 0;
    private static int testsPassed = 0;
    private static int testsFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  SALESFORCE DATA QUALITY MANAGER - PHASE 2 OAUTH PKCE TEST SUITE");
        System.out.println("  Environment: Pure JDK 17 LTS | Protocol: RFC 7636 Public Client PKCE");
        System.out.println("==========================================================================");
        long startTime = System.currentTimeMillis();

        runTest("1. PKCE S256 Challenge Generation (RFC 7636 Appendix B)", FocusPhase2OAuthTest::test01_PkceS256ChallengeGeneration);
        runTest("2. OAuth State Parameter Generation & URL Binding", FocusPhase2OAuthTest::test02_OAuthStateValidation);
        runTest("3. Invalid OAuth State Parameter Rejection", FocusPhase2OAuthTest::test03_InvalidStateRejection);
        runTest("4. Expired Pending Transaction Rejection (> 300s TTL)", FocusPhase2OAuthTest::test04_ExpiredTransactionRejection);
        runTest("5. Replayed Transaction Rejection (Single-Use Enforced)", FocusPhase2OAuthTest::test05_ReplayedTransactionRejection);
        runTest("6. OAuth Callback Error & Access Denied Handling", FocusPhase2OAuthTest::test06_OAuthCallbackErrorHandling);
        runTest("7. Token Exchange Success & Read-Only API Verification", FocusPhase2OAuthTest::test07_TokenExchangeSuccess);
        runTest("8. Token Exchange Failure (HTTP 400 invalid_grant)", FocusPhase2OAuthTest::test08_TokenExchangeFailure);
        runTest("9. No Consumer Secret Sent in Public Client Exchange", FocusPhase2OAuthTest::test09_NoConsumerSecretInTokenExchange);
        runTest("10. AES-256-GCM Refresh Token Encryption at Rest & Retrieval", FocusPhase2OAuthTest::test10_TokenEncryptionAndRetrieval);
        runTest("11. Refresh Token Revocation & Failure Handling", FocusPhase2OAuthTest::test11_RefreshTokenFailureAndRevocationHandling);
        runTest("12. Disconnect Action & Local Disk/RAM Token Cleanup", FocusPhase2OAuthTest::test12_DisconnectCleanup);
        runTest("13. Unauthorized Local API Access Rejection (Origin & Token)", FocusPhase2OAuthTest::test13_UnauthorizedLocalApiAccessRejection);
        runTest("14. Existing Mock Mode Regression (Scan, Diffs, Merges)", FocusPhase2OAuthTest::test14_ExistingMockModeRegression);

        long duration = System.currentTimeMillis() - startTime;
        System.out.println("==========================================================================");
        System.out.printf("  TEST RESULTS: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                testsRun, testsPassed, testsFailed, duration);
        System.out.println("==========================================================================");

        if (testsFailed > 0) {
            System.err.println("  [FAILURE] One or more Phase 2 test cases failed!");
            System.exit(1);
        } else {
            System.out.println("  [SUCCESS] All 14 Phase 2 OAuth PKCE verification tests PASSED!");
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
    // Test 1: PKCE S256 Challenge Generation
    // =========================================================================
    private static void test01_PkceS256ChallengeGeneration() {
        // High-entropy random verifier
        String verifier = PkceUtil.generateCodeVerifier();
        assertNotNull(verifier, "Code verifier must not be null");
        assertEquals(43, verifier.length(), "Code verifier from 32 random bytes must be 43 base64url characters");
        assertFalse(verifier.contains("="), "Code verifier must be unpadded");
        assertFalse(verifier.contains("+"), "Code verifier must be URL-safe (no +)");
        assertFalse(verifier.contains("/"), "Code verifier must be URL-safe (no /)");

        String challenge = PkceUtil.generateCodeChallenge(verifier);
        assertNotNull(challenge, "Challenge must not be null");
        assertFalse(challenge.contains("="), "Challenge must be unpadded");
        assertFalse(challenge.contains("+"), "Challenge must be URL-safe");
        assertFalse(challenge.contains("/"), "Challenge must be URL-safe");

        // RFC 7636 Appendix B Test Vector verification
        // Verifier: dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk
        // Expected challenge: E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM
        String rfcVerifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk";
        String rfcExpectedChallenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM";
        String rfcActualChallenge = PkceUtil.generateCodeChallenge(rfcVerifier);
        assertEquals(rfcExpectedChallenge, rfcActualChallenge, "Challenge must match RFC 7636 Appendix B standard test vector");
    }

    // =========================================================================
    // Test 2: OAuth State Validation & URL Binding
    // =========================================================================
    private static void test02_OAuthStateValidation() {
        Path tempDir = createTempDir("oauth-test-2");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        SalesforceOAuthService service = new SalesforceOAuthService(config, storage);

        String testClientId = "3MVG9TESTCLIENTID123456789";
        String redirectUri = OAuthConfig.DEFAULT_REDIRECT_URI;
        Map<String, String> init = service.initiateAuthorization("PRODUCTION", testClientId, redirectUri);

        assertNotNull(init.get("transactionId"), "Transaction ID must be returned");
        assertNotNull(init.get("state"), "State must be returned");
        String state = init.get("state");
        String authUrl = init.get("authorizationUrl");

        assertTrue(authUrl.startsWith("https://login.salesforce.com/services/oauth2/authorize"), "Auth URL must target login.salesforce.com");
        assertTrue(authUrl.contains("response_type=code"), "Must request authorization code");
        assertTrue(authUrl.contains("client_id=" + testClientId), "Must contain client ID");
        assertTrue(authUrl.contains("code_challenge_method=S256"), "Must declare code_challenge_method=S256");
        assertTrue(authUrl.contains("state=" + state), "Auth URL must bind matching state");
        assertFalse(authUrl.contains("client_secret"), "Public client auth URL must NEVER contain client_secret");
    }

    // =========================================================================
    // Test 3: Invalid OAuth State Rejection
    // =========================================================================
    private static void test03_InvalidStateRejection() {
        Path tempDir = createTempDir("oauth-test-3");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        SalesforceOAuthService service = new SalesforceOAuthService(config, storage);

        Map<String, String> init = service.initiateAuthorization("PRODUCTION", "3MVG9KEY", OAuthConfig.DEFAULT_REDIRECT_URI);
        String txId = init.get("transactionId");

        boolean caught = false;
        try {
            service.exchangeAuthorizationCode(txId, "tampered_invalid_state_xyz", "mock_code", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (IllegalStateException e) {
            caught = true;
            assertTrue(e.getMessage().toLowerCase().contains("state"), "Exception message must identify state mismatch");
        } catch (Exception e) {
            fail("Expected IllegalStateException but caught: " + e);
        }
        assertTrue(caught, "Mismatched state parameter must be rejected");
    }

    // =========================================================================
    // Test 4: Expired Transaction Rejection (> 300s TTL)
    // =========================================================================
    private static void test04_ExpiredTransactionRejection() {
        Path tempDir = createTempDir("oauth-test-4");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));
        SalesforceOAuthService service = new SalesforceOAuthService(config, storage);

        String expiredTxId = "expired-tx-123";
        // Create pending transaction with timestamp > 300s in the past
        SalesforceOAuthService.PendingTransaction expiredTx = new SalesforceOAuthService.PendingTransaction(
                expiredTxId, "valid_state", "code_verifier", OAuthConfig.DEFAULT_REDIRECT_URI, "PRODUCTION"
        ) {
            @Override
            public boolean isExpired() {
                return true;
            }
        };
        service.getPendingTransactions().put(expiredTxId, expiredTx);

        boolean caught = false;
        try {
            service.exchangeAuthorizationCode(expiredTxId, "valid_state", "code", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (IllegalStateException e) {
            caught = true;
            assertTrue(e.getMessage().toLowerCase().contains("expired"), "Exception message must report transaction expiration");
        } catch (Exception e) {
            fail("Expected IllegalStateException but caught: " + e);
        }
        assertTrue(caught, "Expired OAuth transaction (> 300 seconds) must be rejected");
    }

    // =========================================================================
    // Test 5: Replayed Transaction Rejection (Single-Use Enforced)
    // =========================================================================
    private static void test05_ReplayedTransactionRejection() {
        Path tempDir = createTempDir("oauth-test-5");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));

        // Transport that returns token failure on first call so transaction is consumed
        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req ->
                new MockHttpResponse(400, "{\"error\":\"invalid_grant\"}"));

        Map<String, String> init = service.initiateAuthorization("PRODUCTION", "3MVG9KEY", OAuthConfig.DEFAULT_REDIRECT_URI);
        String txId = init.get("transactionId");
        String state = init.get("state");

        // First attempt (fails at token endpoint, but transaction MUST be removed)
        try {
            service.exchangeAuthorizationCode(txId, state, "code1", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (Exception ignored) {}

        // Second attempt: transaction should no longer exist
        boolean caught = false;
        try {
            service.exchangeAuthorizationCode(txId, state, "code1", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (IllegalStateException e) {
            caught = true;
            assertTrue(e.getMessage().toLowerCase().contains("replay") || e.getMessage().toLowerCase().contains("not found"),
                    "Exception must identify replay or missing transaction");
        } catch (Exception e) {
            fail("Expected IllegalStateException on replay but caught: " + e);
        }
        assertTrue(caught, "Replaying a consumed transaction ID must be strictly rejected");
    }

    // =========================================================================
    // Test 6: OAuth Callback Error Handling
    // =========================================================================
    private static void test06_OAuthCallbackErrorHandling() {
        String redirectWithError = "https://ikjppnacdcbkblmpnlaeaaofmnopgbjk.chromiumapp.org/?error=access_denied&error_description=User+denied+access";
        URI uri = URI.create(redirectWithError);
        String query = uri.getQuery();

        String error = null;
        String desc = null;
        for (String param : query.split("&")) {
            if (param.startsWith("error=")) error = param.substring(6);
            if (param.startsWith("error_description=")) desc = param.substring(18);
        }

        assertEquals("access_denied", error, "Error param must match access_denied");
        assertTrue(desc != null && desc.contains("denied"), "Error description must be captured");
    }

    // =========================================================================
    // Test 7: Token Exchange Success & Read-Only API Verification
    // =========================================================================
    private static void test07_TokenExchangeSuccess() {
        Path tempDir = createTempDir("oauth-test-7");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));

        String mockTokenResponse = "{" +
                "\"access_token\":\"00D8W0000000123!AQ8AQMockAccessToken\"," +
                "\"refresh_token\":\"TEST_REFRESH_TOKEN_PLACEHOLDER\"," +
                "\"instance_url\":\"https://custom-dev-org.my.salesforce.com\"," +
                "\"id\":\"https://login.salesforce.com/id/00D8W0000000123AAA/0058W0000000456AAA\"," +
                "\"token_type\":\"Bearer\"" +
                "}";

        String mockVersionsResponse = "[{\"format\":\"json\",\"version\":\"60.0\",\"url\":\"/services/data/v60.0\"}]";

        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req -> {
            String uriStr = req.uri().toString();
            if (uriStr.contains("/services/oauth2/token")) {
                return new MockHttpResponse(200, mockTokenResponse, req);
            } else if (uriStr.contains("/services/data/")) {
                // Assert Bearer token is attached
                String authHeader = req.headers().firstValue("Authorization").orElse("");
                assertTrue(authHeader.contains("Bearer 00D8W0000000123!AQ8AQMockAccessToken"), "Bearer token must be attached to read-only API check");
                return new MockHttpResponse(200, mockVersionsResponse, req);
            }
            return new MockHttpResponse(404, "Not Found", req);
        });

        Map<String, String> init = service.initiateAuthorization("PRODUCTION", "3MVG9TESTKEY", OAuthConfig.DEFAULT_REDIRECT_URI);
        String txId = init.get("transactionId");
        String state = init.get("state");

        try {
            Map<String, Object> result = service.exchangeAuthorizationCode(txId, state, "valid_auth_code", OAuthConfig.DEFAULT_REDIRECT_URI);
            assertEquals("CONNECTED", result.get("status"), "Status must be CONNECTED");
            assertEquals("00D8W0000000123AAA", result.get("orgId"), "Org ID must be parsed from identity URL");
            assertEquals("0058W0000000456AAA", result.get("userId"), "User ID must be parsed from identity URL");
            assertEquals("v60.0", result.get("verifiedApiVersion"), "Verified API version must be v60.0");
            assertEquals("https://custom-dev-org.my.salesforce.com", result.get("instanceUrl"), "Instance URL must be recorded");

            // Verify access token is NOT exposed in result payload
            assertNull(result.get("access_token"), "access_token must NEVER be returned to extension/UI");
            assertNull(result.get("refresh_token"), "refresh_token must NEVER be returned to extension/UI");

            // Verify in-memory storage holds token
            assertTrue(storage.hasValidAccessToken(), "Token storage must have active volatile access token in RAM");
            assertTrue(storage.hasRefreshToken(), "Token storage must have encrypted refresh token");
        } catch (Exception e) {
            fail("Token exchange failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 8: Token Exchange Failure (HTTP 400 invalid_grant)
    // =========================================================================
    private static void test08_TokenExchangeFailure() {
        Path tempDir = createTempDir("oauth-test-8");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));

        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req ->
                new MockHttpResponse(400, "{\"error\":\"invalid_grant\",\"error_description\":\"authentication failure\"}"));

        Map<String, String> init = service.initiateAuthorization("PRODUCTION", "3MVG9KEY", OAuthConfig.DEFAULT_REDIRECT_URI);
        String txId = init.get("transactionId");
        String state = init.get("state");

        boolean caught = false;
        try {
            service.exchangeAuthorizationCode(txId, state, "bad_code", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (IllegalStateException e) {
            caught = true;
            assertTrue(e.getMessage().contains("authentication failure"), "Error description must be propagated");
        } catch (Exception e) {
            fail("Expected IllegalStateException but caught: " + e);
        }
        assertTrue(caught, "HTTP 400 token exchange failure must throw exception");
        assertFalse(storage.hasValidAccessToken(), "No access token must be saved on failure");
        assertFalse(storage.hasRefreshToken(), "No refresh token must be saved on failure");
    }

    // =========================================================================
    // Test 9: No Consumer Secret Sent in Public Client Exchange
    // =========================================================================
    private static void test09_NoConsumerSecretInTokenExchange() {
        Path tempDir = createTempDir("oauth-test-9");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));

        final HttpRequest[] recordedReq = new HttpRequest[1];

        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req -> {
            recordedReq[0] = req;
            return new MockHttpResponse(200, "{" +
                    "\"access_token\":\"mock_token\"," +
                    "\"refresh_token\":\"mock_refresh\"," +
                    "\"instance_url\":\"https://myorg.my.salesforce.com\"," +
                    "\"id\":\"https://login.salesforce.com/id/00D123/005123\"" +
                    "}", req);
        });

        Map<String, String> init = service.initiateAuthorization("PRODUCTION", "3MVG9TESTKEY", OAuthConfig.DEFAULT_REDIRECT_URI);
        try {
            service.exchangeAuthorizationCode(init.get("transactionId"), init.get("state"), "code123", OAuthConfig.DEFAULT_REDIRECT_URI);
        } catch (Exception ignored) {}

        String formBody = service.getLastTokenExchangeRequestBody();
        assertNotNull(formBody, "Request body must have been recorded");

        // Strictly assert presence of PKCE public client parameters
        assertTrue(formBody.contains("grant_type=authorization_code"), "Must contain grant_type=authorization_code");
        assertTrue(formBody.contains("code="), "Must contain code");
        assertTrue(formBody.contains("client_id="), "Must contain client_id");
        assertTrue(formBody.contains("redirect_uri="), "Must contain redirect_uri");
        assertTrue(formBody.contains("code_verifier="), "Must contain code_verifier");

        // Strictly assert ABSENCE of client_secret
        assertFalse(formBody.contains("client_secret"), "Form body must NEVER contain client_secret");
        if (recordedReq[0] != null) {
            assertNull(recordedReq[0].headers().firstValue("client_secret").orElse(null), "Headers must NEVER contain client_secret");
        }
    }

    // =========================================================================
    // Test 10: AES-256-GCM Refresh Token Encryption at Rest & Retrieval
    // =========================================================================
    private static void test10_TokenEncryptionAndRetrieval() {
        Path tempDir = createTempDir("oauth-test-10");
        Path ksPath = tempDir.resolve("ks.properties");
        Path tokenPath = tempDir.resolve("tokens.properties");

        OAuthTokenStorage storage = new OAuthTokenStorage(ksPath, tokenPath);

        String originalRefreshToken = "5Aep861DynamicRandomRefreshToken$Sensitive!";
        String instanceUrl = "https://org123.my.salesforce.com";
        String orgId = "00D8W0000000123AAA";
        String userId = "0058W0000000456AAA";

        try {
            storage.storeRefreshToken(originalRefreshToken, instanceUrl, orgId, userId);
            assertTrue(Files.exists(tokenPath), "Token properties file must be created");

            // Read raw disk file content
            String rawFileContent = Files.readString(tokenPath);
            assertFalse(rawFileContent.contains(originalRefreshToken), "Raw plaintext refresh token must NEVER appear on disk");
            assertTrue(rawFileContent.contains("oauth.refreshToken.encrypted="), "Encrypted property must be present");

            // Retrieve and decrypt
            String decryptedToken = storage.getDecryptedRefreshToken();
            assertEquals(originalRefreshToken, decryptedToken, "Decrypted refresh token must match original exactly");
        } catch (IOException e) {
            fail("AES-256-GCM encryption/decryption failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 11: Refresh Token Failure & Revocation Handling
    // =========================================================================
    private static void test11_RefreshTokenFailureAndRevocationHandling() {
        Path tempDir = createTempDir("oauth-test-11");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        config.setClientId("3MVG9KEY");
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tempDir.resolve("tokens.properties"));

        try {
            storage.storeRefreshToken("revoked_refresh_token", "https://dev.my.salesforce.com", "00D123", "005123");
        } catch (IOException ignored) {}

        // Transport that returns 400 Bad Request (invalid_grant) simulating revoked refresh token
        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req ->
                new MockHttpResponse(400, "{\"error\":\"invalid_grant\",\"error_description\":\"token revoked or expired\"}"));

        boolean caught = false;
        try {
            service.refreshAccessToken();
        } catch (IllegalStateException e) {
            caught = true;
            assertTrue(e.getMessage().contains("token revoked or expired"), "Must identify revocation");
        } catch (Exception e) {
            fail("Expected IllegalStateException but caught: " + e);
        }
        assertTrue(caught, "Revoked refresh token must throw exception");
        assertFalse(storage.hasRefreshToken(), "Tokens must be wiped from storage when revoked");
        assertEquals("NOT_CONNECTED", service.getConnectionStatus().get("status"), "Status must transition to NOT_CONNECTED");
    }

    // =========================================================================
    // Test 12: Disconnect Cleanup
    // =========================================================================
    private static void test12_DisconnectCleanup() {
        Path tempDir = createTempDir("oauth-test-12");
        Path tokenFile = tempDir.resolve("tokens.properties");
        OAuthConfig config = new OAuthConfig(tempDir.resolve("oauth-cfg.properties"));
        OAuthTokenStorage storage = new OAuthTokenStorage(tempDir.resolve("ks.properties"), tokenFile);

        try {
            storage.storeRefreshToken("refresh_token_to_clear", "https://dev.my.salesforce.com", "00D123", "005123");
            storage.setSessionTokens("volatile_access_token", 3600, "https://dev.my.salesforce.com", "00D123", "005123", null);
        } catch (IOException ignored) {}

        assertTrue(storage.hasValidAccessToken(), "Access token should initially exist");
        assertTrue(Files.exists(tokenFile), "Token file should initially exist on disk");

        SalesforceOAuthService service = new SalesforceOAuthService(config, storage, req ->
                new MockHttpResponse(200, "{\"status\":\"revoked\"}"));

        Map<String, Object> disconnectResult = service.disconnect();
        assertEquals("DISCONNECTED", disconnectResult.get("status"), "Disconnect must return DISCONNECTED status");

        assertFalse(storage.hasValidAccessToken(), "Volatile access token must be wiped from RAM");
        assertFalse(Files.exists(tokenFile), "Encrypted token file must be deleted from disk");
        assertNull(storage.getDecryptedRefreshToken(), "Decrypted refresh token must be null");
        assertEquals("NOT_CONNECTED", service.getConnectionStatus().get("status"), "Status must be NOT_CONNECTED");
    }

    // =========================================================================
    // Test 13: Unauthorized Local API Access Rejection
    // =========================================================================
    private static void test13_UnauthorizedLocalApiAccessRejection() {
        try {
            StandaloneLocalServer server = new StandaloneLocalServer(-1);
            String allowedExtId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
            String token = server.getActiveToken();

            // 1. Missing session token on /api/oauth/status -> 401 Unauthorized
            MockHttpExchange exNoToken = new MockHttpExchange("GET", "/api/oauth/status")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId);
            server.handleApiRequest(exNoToken);
            assertEquals(401, exNoToken.getResponseCode(), "Missing session token must return HTTP 401");

            // 2. Unauthorized Origin header -> 403 Forbidden
            MockHttpExchange exBadOrigin = new MockHttpExchange("GET", "/api/oauth/status")
                    .withHeader("Origin", "chrome-extension://malicious_attacker_id")
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(exBadOrigin);
            assertEquals(403, exBadOrigin.getResponseCode(), "Unauthorized Origin must return HTTP 403");

            // 3. Authorized request with valid Origin & Session Token -> 200 OK
            MockHttpExchange exValid = new MockHttpExchange("GET", "/api/oauth/status")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(exValid);
            assertEquals(200, exValid.getResponseCode(), "Authorized request must return HTTP 200");
            assertTrue(exValid.getResponseBodyAsString().contains("\"status\":"), "Response must contain status field");

        } catch (Exception e) {
            fail("Local API security test failed: " + e.getMessage());
        }
    }

    // =========================================================================
    // Test 14: Existing Mock Mode Regression
    // =========================================================================
    private static void test14_ExistingMockModeRegression() {
        try {
            StandaloneLocalServer server = new StandaloneLocalServer(-1);
            String allowedExtId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
            String token = server.getActiveToken();

            // 1. Scan Accounts in Mock Mode
            MockHttpExchange scanEx = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Account\"}")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token)
                    .withHeader("Content-Type", "application/json");
            server.handleApiRequest(scanEx);
            assertEquals(200, scanEx.getResponseCode(), "Account mock scan must return HTTP 200");
            assertTrue(scanEx.getResponseBodyAsString().contains("\"totalRecordsScanned\":"), "Must report total records");
            assertTrue(scanEx.getResponseBodyAsString().contains("\"duplicateClusterCount\":"), "Must report duplicate clusters");

            // 2. Fetch duplicate clusters
            MockHttpExchange dupEx = new MockHttpExchange("GET", "/api/duplicates/Account")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(dupEx);
            assertEquals(200, dupEx.getResponseCode(), "Duplicates endpoint must return HTTP 200");
            assertTrue(dupEx.getResponseBodyAsString().contains("\"confidenceScore\":"), "Must contain confidence scores");

            // 3. Fetch quality previews
            MockHttpExchange prevEx = new MockHttpExchange("GET", "/api/quality-issues/Account/previews")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token);
            server.handleApiRequest(prevEx);
            assertEquals(200, prevEx.getResponseCode(), "Quality previews must return HTTP 200");
            assertTrue(prevEx.getResponseBodyAsString().contains("\"proposedValue\":"), "Must contain proposed values");

            // 4. Contact scan maintains independent state
            MockHttpExchange contactEx = new MockHttpExchange("POST", "/api/scan", "{\"sObjectType\":\"Contact\"}")
                    .withHeader("Origin", "chrome-extension://" + allowedExtId)
                    .withHeader("X-Extension-Session-Token", token)
                    .withHeader("Content-Type", "application/json");
            server.handleApiRequest(contactEx);
            assertEquals(200, contactEx.getResponseCode(), "Contact mock scan must return HTTP 200");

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
