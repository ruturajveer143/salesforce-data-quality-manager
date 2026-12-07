package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.model.impact.RelatedRecordImpact;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;
import com.salesforce.dataquality.service.OAuthTokenStorage;
import com.salesforce.dataquality.service.PersistentAuditStore;
import com.salesforce.dataquality.service.SalesforceAuditSyncService;
import com.salesforce.dataquality.service.SalesforceOAuthService;

import javax.net.ssl.SSLSession;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

/**
 * Phase 2F Acceptance Test Suite: Salesforce Audit Persistence & Synchronization.
 * Pure JDK 17 test runner covering all 15 sync, idempotency, retry, and security scenarios.
 */
public class SalesforceAuditSyncServiceTest {

    private static int totalPassed = 0;
    private static int totalFailed = 0;

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  PHASE 2F ACCEPTANCE TEST SUITE: SALESFORCE AUDIT PERSISTENCE & SYNC");
        System.out.println("==========================================================================");

        try {
            testBuildAuditPayload();
            testSyncTransaction_SuccessfulSave201();
            testSyncTransaction_SuccessfulUpdate200();
            testSyncTransaction_401TokenExpiredAndRefreshed();
            testSyncTransaction_401RefreshFailed();
            testSyncTransaction_400ValidationErrorPermanent();
            testSyncTransaction_403PermissionDenied();
            testSyncTransaction_500TransientErrorExponentialBackoff();
            testSyncTransaction_MaxRetriesExceeded();
            testSyncTransaction_NetworkTimeoutException();
            testSyncTransaction_DisconnectedOffline();
            testSyncTransaction_NonExistentTransaction();
            testSyncAllPending();
            testGetSyncStatusSummary();
            testLocalStorePreservedOnSyncFailure();
        } catch (Exception e) {
            System.err.println("[FATAL] Test suite runner encountered unexpected error: " + e.getMessage());
            e.printStackTrace();
            totalFailed++;
        }

        System.out.println("==========================================================================");
        System.out.printf("  PHASE 2F TEST RESULTS: %d PASSED | %d FAILED%n", totalPassed, totalFailed);
        System.out.println("==========================================================================");

        if (totalFailed > 0) {
            System.exit(1);
        }
    }

    private static void assertTrue(String testName, boolean condition, String message) {
        if (condition) {
            totalPassed++;
            System.out.printf("  [PASS] %s%n", testName);
        } else {
            totalFailed++;
            System.err.printf("  [FAIL] %s - %s%n", testName, message);
        }
    }

    private static void assertEquals(String testName, Object expected, Object actual) {
        if (Objects.equals(expected, actual)) {
            totalPassed++;
            System.out.printf("  [PASS] %s%n", testName);
        } else {
            totalFailed++;
            System.err.printf("  [FAIL] %s - Expected <%s>, but was <%s>%n", testName, expected, actual);
        }
    }

    private static MergeTransaction createSampleTransaction(String txId) {
        MergeTransaction tx = new MergeTransaction(txId, "Account", "001000000000001AAA",
                List.of("001000000000002BBB", "001000000000003CCC"));
        tx.setMasterRecordName("Acme Global Master");
        tx.setDuplicateRecordNames(List.of("Acme Corp", "Acme Ltd"));
        tx.setStatus(TransactionStatus.SUCCESS);
        tx.setSummary("Merged 2 duplicate accounts.");
        tx.setDurationMs(250);
        tx.setSuccessfulOperations(4);

        tx.addFieldChange(new FieldAuditEntry(txId, "Account", "001000000000001AAA",
                "Phone", "Phone", "(555) 123-4567", "(555) 987-6543",
                "001000000000002BBB", "MOST_RECENT", "APPLIED"));

        tx.addRelatedRecordImpact(new RelatedRecordImpact("Contact", "003000000000001AAA",
                "John Doe", "001000000000002BBB", "001000000000001AAA", "REPARENTED"));

        return tx;
    }

    private static class MockHttpResponse<T> implements HttpResponse<T> {
        private final int statusCode;
        private final T body;

        public MockHttpResponse(int statusCode, T body) {
            this.statusCode = statusCode;
            this.body = body;
        }

        @Override public int statusCode() { return statusCode; }
        @Override public T body() { return body; }
        @Override public HttpRequest request() { return null; }
        @Override public Optional<HttpResponse<T>> previousResponse() { return Optional.empty(); }
        @Override public HttpHeaders headers() { return HttpHeaders.of(Map.of(), (k, v) -> true); }
        @Override public Optional<SSLSession> sslSession() { return Optional.empty(); }
        @Override public URI uri() { return URI.create("https://mock.salesforce.com"); }
        @Override public HttpClient.Version version() { return HttpClient.Version.HTTP_1_1; }
    }

    // 1. Payload Mapping Test
    static void testBuildAuditPayload() throws Exception {
        Path tempFile = Files.createTempFile("p2f-test-", ".json");
        PersistentAuditStore store = new PersistentAuditStore(tempFile);
        MergeTransaction tx = createSampleTransaction("TX-PAYLOAD-001");
        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, null, null);

        String json = service.buildAuditPayload(tx);
        assertTrue("Payload contains transactionId", json.contains("\"transactionId\":\"TX-PAYLOAD-001\""), "Missing txId");
        assertTrue("Payload contains sObjectType", json.contains("\"sObjectType\":\"Account\""), "Missing sObjectType");
        assertTrue("Payload contains masterRecordId", json.contains("\"masterRecordId\":\"001000000000001AAA\""), "Missing masterId");
        assertTrue("Payload contains fieldChanges", json.contains("\"fieldChanges\":[") && json.contains("\"Phone\""), "Missing fieldChanges");
        assertTrue("Payload contains relatedRecordImpacts", json.contains("\"relatedRecordImpacts\":[") && json.contains("\"John Doe\""), "Missing impacts");
        Files.deleteIfExists(tempFile);
    }

    // 2. Successful Save (HTTP 201 Created)
    static void testSyncTransaction_SuccessfulSave201() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-201");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(201, "{\"success\":true,\"salesforceRecordId\":\"a00000000001AAA\",\"message\":\"Created\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-201");

        assertTrue("Sync returns success", res.success, "Should succeed");
        assertEquals("Sync status is SYNCED", "SYNCED", res.salesforceSyncStatus);
        assertEquals("SF Record ID mapped", "a00000000001AAA", res.salesforceRecordId);
        assertEquals("Local store updated to SYNCED", "SYNCED", store.getTransaction("TX-SYNC-201").getSalesforceSyncStatus());
    }

    // 3. Successful Idempotent Update (HTTP 200 OK)
    static void testSyncTransaction_SuccessfulUpdate200() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-200");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(200, "{\"success\":true,\"salesforceRecordId\":\"a00000000001AAA\",\"message\":\"Updated\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-200");

        assertTrue("Idempotent update succeeds", res.success, "Should succeed");
        assertEquals("Sync status is SYNCED", "SYNCED", res.salesforceSyncStatus);
    }

    // 4. Token Expired (HTTP 401) and Automatically Refreshed
    static void testSyncTransaction_401TokenExpiredAndRefreshed() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));

        MergeTransaction tx = createSampleTransaction("TX-SYNC-401");
        store.saveTransaction(tx);
        tokenStorage.storeRefreshToken("valid-refresh-token", "https://test.my.salesforce.com", "00D001", "005001");
        tokenStorage.setSessionTokens("stale-access-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        List<HttpRequest> capturedRequests = new ArrayList<>();
        SalesforceOAuthService.HttpTransport mockTransport = req -> {
            capturedRequests.add(req);
            String authHeader = req.headers().firstValue("Authorization").orElse("");
            String uriStr = req.uri().toString();

            if (uriStr.contains("/services/oauth2/token")) {
                return new MockHttpResponse<>(200, "{\"access_token\":\"fresh-access-token\",\"instance_url\":\"https://test.my.salesforce.com\"}");
            }
            if (authHeader.contains("stale-access-token")) {
                return new MockHttpResponse<>(401, "{\"message\":\"Session expired\"}");
            }
            if (authHeader.contains("fresh-access-token")) {
                return new MockHttpResponse<>(200, "{\"success\":true,\"salesforceRecordId\":\"a00000000002BBB\"}");
            }
            return new MockHttpResponse<>(500, "Unknown request");
        };

        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage, mockTransport);
        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);

        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-401");

        assertTrue("Sync succeeds after refresh", res.success, "Should succeed after token refresh");
        assertEquals("Status is SYNCED", "SYNCED", res.salesforceSyncStatus);
        assertEquals("New SF Record ID stored", "a00000000002BBB", res.salesforceRecordId);
        assertEquals("Three HTTP requests executed", 3, capturedRequests.size());
    }

    // 5. Token Refresh Failure on 401
    static void testSyncTransaction_401RefreshFailed() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));

        MergeTransaction tx = createSampleTransaction("TX-SYNC-401FAIL");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("stale-access-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");
        // No refresh token configured

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(401, "{\"message\":\"Session expired\"}");

        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage, mockTransport);
        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);

        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-401FAIL");

        assertTrue("Sync fails on revoked session", !res.success, "Should fail when token cannot refresh");
        assertEquals("Status is FAILED", "FAILED", res.salesforceSyncStatus);
    }

    // 6. Validation Error (HTTP 400 Bad Request) - Permanent Failure
    static void testSyncTransaction_400ValidationErrorPermanent() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-400");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(400, "{\"errorCode\":\"VALIDATION_ERROR\",\"message\":\"Field sObjectType contains invalid characters\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-400");

        assertTrue("Sync fails on validation error", !res.success, "Should fail on 400");
        assertEquals("Status is FAILED", "FAILED", res.salesforceSyncStatus);
        assertEquals("HTTP 400 recorded", 400, res.statusCode);
        assertTrue("Error message preserved", res.errorMessage.contains("Field sObjectType contains invalid characters"), "Missing message");
    }

    // 7. Permission Denied (HTTP 403 Forbidden)
    static void testSyncTransaction_403PermissionDenied() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-403");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(403, "{\"errorCode\":\"FORBIDDEN\",\"message\":\"Object access denied\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-403");

        assertTrue("Sync fails on 403", !res.success, "Should fail on 403");
        assertEquals("Status is FAILED", "FAILED", res.salesforceSyncStatus);
        assertTrue("Guidance mentions DQM_Audit_Writer", res.errorMessage.contains("DQM_Audit_Writer"), "Should mention permission set");
    }

    // 8. Transient 500 Error with Exponential Backoff
    static void testSyncTransaction_500TransientErrorExponentialBackoff() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-500");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(503, "{\"message\":\"Service Temporarily Unavailable\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-500");

        assertTrue("Sync returns unsuccessful for 503", !res.success, "Should fail");
        assertEquals("Status is PENDING_RETRY", "PENDING_RETRY", res.salesforceSyncStatus);
        assertTrue("Backoff delay calculated >= 5s", res.retryDelaySeconds >= 5, "Delay should be at least 5s");
        assertEquals("Retry count incremented to 1", 1, store.getTransaction("TX-SYNC-500").getSyncRetryCount());
    }

    // 9. Max Retries Exceeded
    static void testSyncTransaction_MaxRetriesExceeded() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-MAX");
        tx.setSyncRetryCount(5);
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(500, "{\"message\":\"Internal Server Error\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-MAX");

        assertTrue("Fails when max retries exceeded", !res.success, "Should fail");
        assertEquals("Status marked FAILED", "FAILED", res.salesforceSyncStatus);
        assertTrue("Error message indicates max retries", res.errorMessage.contains("Maximum synchronization retries exceeded"), "Missing max retry notice");
    }

    // 10. Network Timeout Exception
    static void testSyncTransaction_NetworkTimeoutException() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-NET");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req -> {
            throw new IOException("Connection timed out after 30000ms");
        };

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-NET");

        assertTrue("Network error marks retry", !res.success, "Should fail");
        assertEquals("Status is PENDING_RETRY", "PENDING_RETRY", res.salesforceSyncStatus);
        assertTrue("Error details capture timeout", res.errorMessage.contains("Connection timed out"), "Should mention timeout");
    }

    // 11. Disconnected / Offline Mode
    static void testSyncTransaction_DisconnectedOffline() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-SYNC-OFFLINE");
        store.saveTransaction(tx);

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage);
        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-SYNC-OFFLINE");

        assertTrue("Disconnected sync handled safely", !res.success, "Should fail safely");
        assertEquals("Status is FAILED", "FAILED", res.salesforceSyncStatus);
        assertTrue("Notice indicates Salesforce disconnected", res.errorMessage.contains("Salesforce is disconnected"), "Should note disconnect");
    }

    // 12. Non-Existent Transaction
    static void testSyncTransaction_NonExistentTransaction() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, null, null);

        SalesforceAuditSyncService.SyncResult res = service.syncTransaction("TX-NON-EXISTENT");
        assertTrue("404 for unknown transaction", !res.success && res.statusCode == 404, "Should return 404");
    }

    // 13. Batch Sync of All Pending Transactions
    static void testSyncAllPending() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        store.saveTransaction(createSampleTransaction("TX-BATCH-001"));
        store.saveTransaction(createSampleTransaction("TX-BATCH-002"));
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(201, "{\"success\":true,\"salesforceRecordId\":\"a00000000009ZZZ\"}");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        List<SalesforceAuditSyncService.SyncResult> results = service.syncAllPending();

        assertEquals("Two transactions synchronized in batch", 2, results.size());
        assertTrue("First batch transaction succeeded", results.get(0).success, "Batch item 1 failed");
        assertTrue("Second batch transaction succeeded", results.get(1).success, "Batch item 2 failed");
        assertEquals("Store tx 1 updated", "SYNCED", store.getTransaction("TX-BATCH-001").getSalesforceSyncStatus());
        assertEquals("Store tx 2 updated", "SYNCED", store.getTransaction("TX-BATCH-002").getSalesforceSyncStatus());
    }

    // 14. Sync Status Summary Aggregation
    static void testGetSyncStatusSummary() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        PersistentAuditStore store = new PersistentAuditStore(tempDir.resolve("audit.json"));

        MergeTransaction tx1 = createSampleTransaction("TX-SUMM-001");
        tx1.setSalesforceSyncStatus("SYNCED");
        MergeTransaction tx2 = createSampleTransaction("TX-SUMM-002");
        tx2.setSalesforceSyncStatus("PENDING");
        MergeTransaction tx3 = createSampleTransaction("TX-SUMM-003");
        tx3.setSalesforceSyncStatus("FAILED");

        store.saveTransaction(tx1);
        store.saveTransaction(tx2);
        store.saveTransaction(tx3);

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, null, null);
        Map<String, Object> summary = service.getSyncStatusSummary();

        assertEquals("Total transactions count correct", 3, summary.get("totalTransactions"));
        assertEquals("Synced count correct", 1, summary.get("syncedCount"));
        assertEquals("Pending count correct", 1, summary.get("pendingCount"));
        assertEquals("Failed count correct", 1, summary.get("failedCount"));
    }

    // 15. Local Store Preserved on Sync Failure (Local-First Guarantee)
    static void testLocalStorePreservedOnSyncFailure() throws Exception {
        Path tempDir = Files.createTempDirectory("p2f-test-sync-");
        Path auditJson = tempDir.resolve("audit.json");
        PersistentAuditStore store = new PersistentAuditStore(auditJson);
        OAuthTokenStorage tokenStorage = new OAuthTokenStorage(tempDir.resolve("keystore.prop"), tempDir.resolve("tokens.prop"));
        SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), tokenStorage);

        MergeTransaction tx = createSampleTransaction("TX-PRESERVE-001");
        store.saveTransaction(tx);
        tokenStorage.setSessionTokens("valid-token", 7200, "https://test.my.salesforce.com", "00D001", "005001", "user@test.com");

        SalesforceOAuthService.HttpTransport mockTransport = req ->
                new MockHttpResponse<>(500, "Fatal Salesforce Server Crash");

        SalesforceAuditSyncService service = new SalesforceAuditSyncService(store, oauth, tokenStorage, mockTransport);
        service.syncTransaction("TX-PRESERVE-001");

        // Reload audit store directly from the physical disk file
        PersistentAuditStore reloadedStore = new PersistentAuditStore(auditJson);
        MergeTransaction reloadedTx = reloadedStore.getTransaction("TX-PRESERVE-001");

        assertTrue("Local transaction preserved on disk", reloadedTx != null, "Transaction lost from disk");
        assertEquals("Master record name preserved", "Acme Global Master", reloadedTx.getMasterRecordName());
        assertEquals("Field changes preserved", 1, reloadedTx.getFieldChanges().size());
        assertEquals("Related impacts preserved", 1, reloadedTx.getRelatedRecordImpacts().size());
        assertEquals("Status updated to PENDING_RETRY", "PENDING_RETRY", reloadedTx.getSalesforceSyncStatus());
    }
}
