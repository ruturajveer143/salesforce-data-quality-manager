package com.salesforce.dataquality;

import com.salesforce.dataquality.service.AuditSecretManager;
import com.salesforce.dataquality.service.LocalPairingSecretManager;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Comparator;

/**
 * End-to-End Automated Technical Verification Suite (Standalone HTTP Integration).
 * 
 * Safety & Isolation Guarantees:
 * 1. Port Collision Detection: Asserts 127.0.0.1:8080 is available before starting; halts safely if occupied.
 * 2. Guaranteed Lifecycle Cleanup: Server startup, test execution, and directory cleanup wrapped in try/finally.
 * 3. Zero external network access: All HTTP calls target strictly http://127.0.0.1:8080 (local loopback).
 * 4. Zero host secret tampering: Uses ephemeral test directory in %TEMP% (zero access to ~/.salesforce-dqm).
 * 5. Adversarial SEC-07 Test Coverage:
 *    - Java HttpClient Origin spoofing rejection (403 Forbidden when client secret is missing)
 *    - Invalid client secret rejection (403 Forbidden)
 *    - Guessing / invalid OTP rejection (403 Forbidden)
 *    - Expired OTP rejection (403 Forbidden)
 *    - Legitimate user-approved pairing (200 OK with client secret & token)
 *    - OTP replay prevention (403 Forbidden on already consumed OTP)
 *    - Paired client handshake (200 OK with session token)
 *    - Strict token leak prevention: sessionToken NEVER leaked in 401/403 responses.
 */
public class ComprehensiveVerificationSuite {

    private static final String BASE_URL = "http://127.0.0.1:8080";
    private static int totalTests = 0;
    private static int passedTests = 0;
    private static int failedTests = 0;

    public static void main(String[] args) throws Exception {
        System.out.println("==========================================================================");
        System.out.println("  STANDALONE HTTP ADVERSARIAL SECURITY & REGRESSION TEST SUITE (JDK 17 LTS)");
        System.out.println("  Target: Local Loopback Server binding exclusively to 127.0.0.1:8080");
        System.out.println("==========================================================================");
        long start = System.currentTimeMillis();

        // Safety Pre-Check: Port 8080 Collision Detection
        if (!isPortAvailable(8080)) {
            System.err.println("  [ERROR] Port 8080 is already in use by another process.");
            System.err.println("  [SAFETY] Aborting test suite safely to prevent modifying or killing existing processes.");
            System.exit(1);
        }

        // 1. Create Isolated Temporary Test Directory (guarantees zero access to ~/.salesforce-dqm)
        Path tempTestDir = Files.createTempDirectory("salesforce-dqm-test-");
        Path testPairingFile = tempTestDir.resolve("test-pairing-keystore.properties");
        Path testAuditKeystoreFile = tempTestDir.resolve("test-audit-keystore.properties");

        System.out.printf("  [ISOLATION] Using ephemeral test directory: %s%n", tempTestDir.toAbsolutePath());
        System.out.println("  [ISOLATION] Real directory ~/.salesforce-dqm/ is strictly bypassed.");

        LocalPairingSecretManager testPairingManager = new LocalPairingSecretManager(testPairingFile);
        AuditSecretManager testAuditManager = new AuditSecretManager(testAuditKeystoreFile);

        StandaloneLocalServer server = null;
        try {
            // 2. Start Live Local Server on 127.0.0.1:8080 using isolated test managers
            final StandaloneLocalServer liveServer = new StandaloneLocalServer(testPairingManager, testAuditManager);
            server = liveServer;
            liveServer.start();
            System.out.println("  [SERVER] Live Server started on 127.0.0.1:8080");

            HttpClient client = HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(3))
                    .build();

            String configuredExtId = liveServer.getAllowedExtensionId();
            String validExtensionOrigin = "chrome-extension://" + configuredExtId;

            // =========================================================================
            // PART 1: SEC-07 ADVERSARIAL TESTS - LOCAL PROCESS ORIGIN SPOOFING DEFENSE
            // =========================================================================

            // Test 1: Adversarial Origin Spoofing without Client Secret -> 403 Forbidden
            runTest("SEC-07 Adversarial: Origin spoofing by local process without Client Secret returns 403", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", validExtensionOrigin) // Forged Origin header!
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Forged Origin, No Secret]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403 Forbidden");
                assertTrue(resp.body().contains("not paired"), "Body indicates client is not paired");
                assertFalse(resp.body().contains("sessionToken"), "sessionToken must NEVER be leaked to unpaired caller");
            });

            // Test 2: Adversarial Handshake with Invalid Client Secret -> 403 Forbidden
            runTest("SEC-07 Adversarial: Handshake with forged Origin and invalid Client Secret returns 403", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", validExtensionOrigin)
                        .header("X-Extension-Client-Secret", "fake-client-secret-000000000000000000000000000000000000000000000000")
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Invalid Client Secret]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403 Forbidden");
                assertFalse(resp.body().contains("sessionToken"), "sessionToken must NOT be leaked");
            });

            // Test 3: Adversarial Pairing Guess with Incorrect OTP -> 403 Forbidden
            runTest("SEC-07 Adversarial: POST /api/security/pair with incorrect OTP returns 403", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/pair"))
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"PAIR-0000-0000\"}"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/security/pair [Invalid OTP Guess]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403 Forbidden");
                assertTrue(resp.body().contains("INVALID_CODE"), "Body indicates INVALID_CODE");
                assertFalse(resp.body().contains("sessionToken"), "sessionToken must NOT be leaked");
                assertFalse(resp.body().contains("pairedClientSecret"), "pairedClientSecret must NOT be generated");
            });

            // Test 4: Adversarial Pairing with Expired OTP -> 403 Forbidden
            runTest("SEC-07 Adversarial: POST /api/security/pair with expired OTP returns 403", () -> {
                testPairingManager.expirePairingCodeNow();
                String expiredOtp = testPairingManager.getActivePairingCode();
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/pair"))
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"" + expiredOtp + "\"}"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/security/pair [Expired OTP]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403 Forbidden");
                assertTrue(resp.body().contains("EXPIRED"), "Body indicates EXPIRED");
                assertFalse(resp.body().contains("sessionToken"), "sessionToken must NOT be leaked");
            });

            // Test 5: Legitimate User-Approved Pairing with Valid OTP -> 200 OK
            final String[] clientSecretHolder = new String[1];
            runTest("SEC-07 Pairing: Legitimate user-approved pairing with valid OTP returns 200 OK", () -> {
                String freshOtp = testPairingManager.generateNewPairingCode(300);
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/pair"))
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"" + freshOtp + "\"}"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/security/pair [Valid OTP]", resp);
                assertEquals(200, resp.statusCode(), "Status code must be 200 OK");
                assertTrue(resp.body().contains("\"status\":\"PAIRED\""), "Status is PAIRED");
                assertTrue(resp.body().contains("\"pairedClientSecret\":\""), "Contains pairedClientSecret");
                assertTrue(resp.body().contains("\"sessionToken\":\""), "Contains sessionToken");

                int idx = resp.body().indexOf("\"pairedClientSecret\":\"") + 22;
                clientSecretHolder[0] = resp.body().substring(idx, idx + 64);
                assertEquals(64, clientSecretHolder[0].length(), "Client secret must be 64 hex chars");
            });

            String pairedClientSecret = clientSecretHolder[0];

            // Test 6: Adversarial OTP Replay Attack -> 403 Forbidden (Already Consumed)
            runTest("SEC-07 Adversarial: Replay of consumed OTP returns 403 Forbidden", () -> {
                String consumedOtp = testPairingManager.getActivePairingCode();
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/pair"))
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{\"pairingCode\":\"" + consumedOtp + "\"}"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/security/pair [Consumed OTP Replay]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403 Forbidden");
                assertTrue(resp.body().contains("ALREADY_CONSUMED"), "Body indicates ALREADY_CONSUMED");
                assertFalse(resp.body().contains("sessionToken"), "sessionToken must NOT be leaked");
            });

            // Test 7: Legitimate Paired Handshake with Valid Client Secret -> 200 OK
            runTest("SEC-07 Handshake: Paired extension with valid Client Secret returns 200 OK", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", validExtensionOrigin)
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Paired Extension]", resp);
                assertEquals(200, resp.statusCode(), "Status code must be 200 OK");
                assertTrue(resp.body().contains("\"sessionToken\":\""), "Contains sessionToken");
                assertTrue(resp.body().contains("\"tokenType\":\"256-bit-hex\""), "Token type 256-bit-hex");
                assertTrue(resp.body().contains("\"status\":\"CONNECTED\""), "Status CONNECTED");
            });

            // =========================================================================
            // PART 2: SEC-06 ORIGIN RESTRICTION & BROWSER SPOOFING TESTS
            // =========================================================================

            // Test 8: SEC-06 Prefix-Match Extension Origin Rejection
            runTest("SEC-06: Prefix match extension Origin (" + validExtensionOrigin + "-malicious) returns 403", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", validExtensionOrigin + "-malicious")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Prefix-Only Match]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403");
                assertTrue(resp.body().contains("Forbidden: Unauthorized request origin"), "Error message");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 9: SEC-06 Unauthorized Extension ID Rejection
            runTest("SEC-06: Different Extension ID (chrome-extension://unauthorized-id) returns 403", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", "chrome-extension://unauthorized-extension-id-12345678")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Different Extension ID]", resp);
                assertEquals(403, resp.statusCode(), "Status code must be 403");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 10: Section 1 Rejection of http://localhost:8080 Origin
            runTest("Section 1: Localhost browser Origin (http://localhost:8080) returns 403 Forbidden", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", "http://localhost:8080")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Origin: http://localhost:8080]", resp);
                assertEquals(403, resp.statusCode(), "Localhost browser origin must be rejected with 403");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 11: Section 1 Rejection of http://127.0.0.1:8080 Origin
            runTest("Section 1: Localhost loopback Origin (http://127.0.0.1:8080) returns 403 Forbidden", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", "http://127.0.0.1:8080")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Origin: http://127.0.0.1:8080]", resp);
                assertEquals(403, resp.statusCode(), "127.0.0.1 browser origin must be rejected with 403");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 12: Section 1 Rejection of Other Local Port (http://localhost:3000)
            runTest("Section 1: Other local port Origin (http://localhost:3000) returns 403 Forbidden", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", "http://localhost:3000")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Origin: http://localhost:3000]", resp);
                assertEquals(403, resp.statusCode(), "Localhost:3000 origin must be rejected with 403");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 13: Section 1 Rejection of External Web Origin
            runTest("Section 1: External web Origin (http://evil-website.com) returns 403 Forbidden", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/handshake"))
                        .header("Origin", "http://evil-website.com")
                        .header("X-Extension-Client-Secret", pairedClientSecret)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/security/handshake [Origin: http://evil-website.com]", resp);
                assertEquals(403, resp.statusCode(), "External origin must be rejected with 403");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            String sessionToken = server.getActiveToken();

            // =========================================================================
            // PART 3: PROTECTED REST API & FUNCTIONAL VERIFICATION
            // =========================================================================

            // Test 14: Security - Missing Session Token on Protected Route (401)
            runTest("Security: Missing X-Extension-Session-Token on protected route returns 401", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/context/org"))
                        .header("Origin", validExtensionOrigin)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/context/org [Missing Session Token]", resp);
                assertEquals(401, resp.statusCode(), "Status code must be 401");
                assertTrue(resp.body().contains("Unauthorized"), "Body explains unauthorized");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 15: Security - Invalid Session Token on Protected Route (401)
            runTest("Security: Invalid Session Token on protected route returns 401", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/context/org"))
                        .header("Origin", validExtensionOrigin)
                        .header("X-Extension-Session-Token", "fake-token-0000000000000000000000000000000000000000000000000000000000000000")
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/context/org [Invalid Session Token]", resp);
                assertEquals(401, resp.statusCode(), "Status code must be 401");
                assertFalse(resp.body().contains("sessionToken"), "Token must NOT be leaked");
            });

            // Test 16: Context - Supported Objects with Authorized Token & Origin
            runTest("Endpoint: GET /api/context/supported-objects returns supported objects", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/context/supported-objects"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/context/supported-objects", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("Account"), "Contains Account");
                assertTrue(resp.body().contains("Project_Milestone__c"), "Contains Custom Object");
            });

            // Test 17: Scan - POST /api/scan executes in-memory scan
            runTest("Endpoint: POST /api/scan executes in-memory scan", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/scan"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("{\"sObjectType\":\"Account\"}"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/scan", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"totalRecordsScanned\":5"), "5 records scanned");
                assertTrue(resp.body().contains("\"duplicateClusterCount\":2"), "2 clusters detected");
            });

            // Test 18: Duplicates - GET /api/duplicates/Account returns clusters & match reasons
            runTest("Endpoint: GET /api/duplicates/Account returns duplicate clusters", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/duplicates/Account"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/duplicates/Account", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("DUP-CLUSTER-001"), "Cluster 1");
                assertTrue(resp.body().contains("Fuzzy name match"), "Match reasons");
            });

            // Test 19: Quality Previews - GET /api/quality-issues/Account/previews
            runTest("Endpoint: GET /api/quality-issues/Account/previews returns diffs", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/quality-issues/Account/previews"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/quality-issues/Account/previews", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("+1 (555) 019-2834"), "Normalized phone preview");
                assertTrue(resp.body().contains("\"approved\": false") || resp.body().contains("\"approved\":false"), "Unapproved default");
            });

            // Test 20: Merge Proposal - POST /api/resolution/merge-proposal (Condition 3)
            runTest("Condition 3: POST /api/resolution/merge-proposal skips archival when null", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/resolution/merge-proposal?sObjectType=Project_Milestone__c"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .POST(HttpRequest.BodyPublishers.noBody())
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/resolution/merge-proposal", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"archiveField\":null"), "Archive field is null");
                assertTrue(resp.body().contains("\"archivalUpdateWillBePerformed\":false"), "Archival update skipped");
            });

            // Test 21: Apply Cleanup - POST /api/resolution/apply-cleanup
            runTest("Endpoint: POST /api/resolution/apply-cleanup logs non-PII audit entry", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/resolution/apply-cleanup"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString("[]"))
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/resolution/apply-cleanup", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"status\":\"APPLIED_IN_MEMORY\""), "Applied in memory");
                assertTrue(resp.body().contains("\"auditLogged\":true"), "Audit logged");
            });

            // Test 22: SEC-11 Audit Logs HMAC Versioned Pseudonymization Check
            runTest("SEC-11: GET /api/audit/logs verifies versioned HMAC IDs, persistence & zero PII", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/audit/logs"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .GET()
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("GET /api/audit/logs", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"storageMode\":\"HASHED\""), "Storage mode is HASHED");
                assertTrue(resp.body().contains("v1:"), "Hash representation contains version prefix v1:");
                assertFalse(resp.body().contains("0018W000024fQoHQAU"), "Raw record ID not exposed");
                assertFalse(resp.body().contains("Acme"), "Customer names not exposed in audit log");
                assertTrue(testAuditManager.isSecretPersisted(), "HMAC keystore must exist on disk");
            });

            // Test 23: EXT-08 Compensating Action Reversal Preflight - Valid Reversal
            runTest("EXT-08: POST /api/audit/reversal-preflight validates record for compensating update", () -> {
                String recentTimestamp = Instant.now().toString();
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/audit/reversal-preflight?sObjectType=Account&recordId=0018W000024fQoHQAU&operationTimestampIso=" + recentTimestamp))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .POST(HttpRequest.BodyPublishers.noBody())
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/audit/reversal-preflight [Fresh]", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"canAttemptReversal\":true"), "Reversal can be attempted");
                assertTrue(resp.body().contains("\"concurrentModificationDetected\":false"), "No concurrent modification");
            });

            // Test 24: EXT-08 Compensating Action Reversal Preflight - Concurrent Modification Detected
            runTest("EXT-08: POST /api/audit/reversal-preflight blocks reversal on concurrent modifications", () -> {
                String staleTimestamp = Instant.now().minus(Duration.ofHours(2)).toString();
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/audit/reversal-preflight?sObjectType=Account&recordId=0018W000024fQoHQAU&operationTimestampIso=" + staleTimestamp))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .POST(HttpRequest.BodyPublishers.noBody())
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/audit/reversal-preflight [Concurrent Edit]", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"canAttemptReversal\":false"), "Reversal MUST be halted");
                assertTrue(resp.body().contains("\"concurrentModificationDetected\":true"), "Concurrent edit flagged");
            });

            // Test 25: Token Rotation - POST /api/security/rotate (Condition 2)
            runTest("Condition 2: Token rotation validates new token and grace period", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/security/rotate"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .POST(HttpRequest.BodyPublishers.noBody())
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/security/rotate", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("\"status\":\"ROTATED\""), "Status rotated");

                int idx = resp.body().indexOf("\"sessionToken\":\"") + 16;
                String newToken = resp.body().substring(idx, idx + 64);

                HttpRequest newReq = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/context/org"))
                        .header("X-Extension-Session-Token", newToken)
                        .header("Origin", validExtensionOrigin)
                        .GET().build();
                assertEquals(200, client.send(newReq, HttpResponse.BodyHandlers.ofString()).statusCode(), "New token works");

                HttpRequest oldReq = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/context/org"))
                        .header("X-Extension-Session-Token", sessionToken)
                        .header("Origin", validExtensionOrigin)
                        .GET().build();
                assertEquals(200, client.send(oldReq, HttpResponse.BodyHandlers.ofString()).statusCode(), "Old token works during grace period");
            });

            // Test 26: Audit Purge - POST /api/audit/purge
            runTest("Retention: POST /api/audit/purge executes purge", () -> {
                HttpRequest req = HttpRequest.newBuilder()
                        .uri(URI.create(BASE_URL + "/api/audit/purge"))
                        .header("X-Extension-Session-Token", liveServer.getActiveToken())
                        .header("Origin", validExtensionOrigin)
                        .POST(HttpRequest.BodyPublishers.noBody())
                        .build();
                HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                printHttpEvidence("POST /api/audit/purge", resp);
                assertEquals(200, resp.statusCode(), "Status code");
                assertTrue(resp.body().contains("PURGE_COMPLETE"), "Purge completed");
            });

        } finally {
            // Test 27: Clean Server Shutdown
            if (server != null) {
                final StandaloneLocalServer s = server;
                runTest("Lifecycle: Clean Server Shutdown on 127.0.0.1:8080", () -> {
                    s.stop(0);
                    System.out.println("  [SERVER] Live Server stopped cleanly.");
                });
            }

            // Ephemeral Directory Cleanup (Zero residual test files on host)
            try {
                if (Files.exists(tempTestDir)) {
                    Files.walk(tempTestDir)
                            .sorted(Comparator.reverseOrder())
                            .forEach(p -> {
                                try { Files.deleteIfExists(p); } catch (IOException ignored) {}
                            });
                    System.out.printf("  [CLEANUP] Ephemeral test directory deleted cleanly: %s%n", tempTestDir.toAbsolutePath());
                }
            } catch (Exception ignored) {}
        }

        long duration = System.currentTimeMillis() - start;
        System.out.println("==========================================================================");
        System.out.printf("  VERIFICATION SUMMARY: Total: %d | Passed: %d | Failed: %d | Time: %d ms%n",
                totalTests, passedTests, failedTests, duration);
        System.out.println("==========================================================================");

        if (failedTests > 0) {
            System.exit(1);
        } else {
            System.exit(0);
        }
    }

    private static boolean isPortAvailable(int port) {
        try (ServerSocket ss = new ServerSocket(port, 1, InetAddress.getByName("127.0.0.1"))) {
            ss.setReuseAddress(true);
            return true;
        } catch (IOException e) {
            return false;
        }
    }

    private static void runTest(String name, TestLogic logic) {
        totalTests++;
        try {
            logic.run();
            passedTests++;
            System.out.printf("  [PASS] %s%n", name);
        } catch (Throwable t) {
            failedTests++;
            System.err.printf("  [FAIL] %s - %s%n", name, t.getMessage());
        }
    }

    private static void printHttpEvidence(String callName, HttpResponse<String> resp) {
        System.out.printf("       -> HTTP Call: %s | Status: %d | Body: %s%n",
                callName, resp.statusCode(),
                resp.body().length() > 90 ? resp.body().substring(0, 87) + "..." : resp.body());
    }

    private static void assertEquals(Object expected, Object actual, String msg) {
        if (!expected.equals(actual)) {
            throw new AssertionError(msg + " - Expected: " + expected + ", Got: " + actual);
        }
    }

    private static void assertTrue(boolean val, String msg) {
        if (!val) throw new AssertionError("Failed: " + msg);
    }

    private static void assertFalse(boolean val, String msg) {
        if (val) throw new AssertionError("Failed: " + msg);
    }

    @FunctionalInterface
    interface TestLogic {
        void run() throws Throwable;
    }
}
