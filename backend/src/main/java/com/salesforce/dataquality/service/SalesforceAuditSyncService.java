package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.impact.RelatedRecordImpact;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Enterprise Salesforce Audit Synchronization Service.
 * Synchronizes local-first JSON audit transactions with Salesforce org custom objects
 * via the secure Apex REST service (/services/apexrest/dqm/v1/audit).
 *
 * Guarantees:
 * 1. Local JSON audit store is primary and never lost or blocked by Salesforce downtime.
 * 2. Idempotent synchronization prevents duplicate records in Salesforce.
 * 3. Bounded exponential backoff retry for transient network/server failures.
 * 4. Automatic token refresh on HTTP 401 without credential exposure.
 * 5. Strict read-only on Salesforce CRM business records (zero POST/PATCH/DELETE on Account/Contact/Lead).
 */
public class SalesforceAuditSyncService {

    public static final int MAX_RETRY_ATTEMPTS = 5;
    public static final String AUDIT_REST_ENDPOINT = "/services/apexrest/dqm/v1/audit";

    private final PersistentAuditStore auditStore;
    private final SalesforceOAuthService oauthService;
    private final OAuthTokenStorage tokenStorage;
    private final SalesforceOAuthService.HttpTransport transport;

    public static class SyncResult {
        public boolean success;
        public String transactionId;
        public String salesforceSyncStatus; // SYNCED, PENDING, PENDING_RETRY, FAILED
        public String salesforceRecordId;
        public int statusCode;
        public String message;
        public String errorMessage;
        public long retryDelaySeconds;

        public SyncResult() {}

        public SyncResult(boolean success, String transactionId, String status, String sfRecordId, int statusCode, String message) {
            this.success = success;
            this.transactionId = transactionId;
            this.salesforceSyncStatus = status;
            this.salesforceRecordId = sfRecordId;
            this.statusCode = statusCode;
            this.message = message;
        }
    }

    public SalesforceAuditSyncService(PersistentAuditStore auditStore,
                                      SalesforceOAuthService oauthService,
                                      OAuthTokenStorage tokenStorage) {
        this(auditStore, oauthService, tokenStorage, null);
    }

    public SalesforceAuditSyncService(PersistentAuditStore auditStore,
                                      SalesforceOAuthService oauthService,
                                      OAuthTokenStorage tokenStorage,
                                      SalesforceOAuthService.HttpTransport transport) {
        this.auditStore = auditStore != null ? auditStore : new PersistentAuditStore();
        this.oauthService = oauthService;
        this.tokenStorage = tokenStorage != null ? tokenStorage : (oauthService != null ? oauthService.getTokenStorage() : new OAuthTokenStorage());
        this.transport = transport;
    }

    private SalesforceOAuthService.HttpTransport getEffectiveTransport() {
        if (this.transport != null) {
            return this.transport;
        }
        if (this.oauthService != null) {
            return this.oauthService.getEffectiveTransport();
        }
        HttpClient client = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(15))
                .build();
        return req -> client.send(req, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
    }

    /**
     * Synchronizes a single transaction by ID with the Salesforce Apex REST audit service.
     */
    public SyncResult syncTransaction(String txId) {
        if (txId == null || txId.trim().isEmpty()) {
            return new SyncResult(false, null, "FAILED", null, 400, "Missing transaction ID");
        }

        MergeTransaction tx = auditStore.getTransactionByAnyId(txId.trim());
        if (tx == null) {
            tx = auditStore.getTransaction(txId.trim());
        }
        if (tx == null) {
            return new SyncResult(false, txId, "FAILED", null, 404, "Transaction " + txId + " not found in local audit store");
        }

        // Simulated operations remain strictly local
        if (tx.isMock()) {
            String msg = "Simulated merge recorded in local audit store. Remote Salesforce sync skipped.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "SKIPPED_SIMULATED", null, null);
            return new SyncResult(true, tx.getTransactionId(), "SKIPPED_SIMULATED", null, 200, msg);
        }

        // Outbound Guard: Mock Fixtures can NEVER sync to remote Salesforce
        String activeOrgId = tokenStorage != null ? tokenStorage.getActiveOrgId() : null;
        if ((activeOrgId != null && com.salesforce.dataquality.fixtures.MockOrgFixtures.isMockOrg(activeOrgId))
                || (tx.getOrgId() != null && com.salesforce.dataquality.fixtures.MockOrgFixtures.isMockOrg(tx.getOrgId()))
                || (tokenStorage != null && tokenStorage.getActiveAuthorization() != null && tokenStorage.getActiveAuthorization().isMock())) {
            String errMsg = "Security Guard: Audit sync to remote Salesforce is blocked for mock org fixtures.";
            auditStore.updateSyncStatus(txId, "SKIPPED_MOCK", null, errMsg);
            SyncResult res = new SyncResult(false, txId, "SKIPPED_MOCK", null, 403, errMsg);
            res.errorMessage = errMsg;
            return res;
        }

        // Check OAuth connection and token validity
        String accessToken = getValidAccessToken();
        String instanceUrl = tokenStorage != null ? tokenStorage.getInstanceUrl() : null;

        if (accessToken == null || instanceUrl == null || instanceUrl.trim().isEmpty()) {
            String errMsg = "Salesforce is disconnected. Connect to Salesforce to synchronize audit logs.";
            auditStore.updateSyncStatus(txId, "FAILED", null, errMsg);
            SyncResult res = new SyncResult(false, txId, "FAILED", null, 401, errMsg);
            res.errorMessage = errMsg;
            return res;
        }

        String payloadJson = buildAuditPayload(tx);

        try {
            return executeSyncPost(tx, payloadJson, instanceUrl, accessToken, true);
        } catch (Exception ex) {
            return handleSyncException(tx, ex);
        }
    }

    /**
     * Executes the HTTP POST request to the Apex REST service with optional token refresh retry on 401.
     */
    private SyncResult executeSyncPost(MergeTransaction tx, String payloadJson, String instanceUrl, String accessToken, boolean allowTokenRefresh) throws Exception {
        String cleanInstanceUrl = instanceUrl.replaceAll("/+$", "");
        String fullUrl = cleanInstanceUrl + AUDIT_REST_ENDPOINT;

        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create(fullUrl))
                .header("Authorization", "Bearer " + accessToken)
                .header("Content-Type", "application/json")
                .header("Accept", "application/json")
                .timeout(Duration.ofSeconds(30))
                .POST(HttpRequest.BodyPublishers.ofString(payloadJson, StandardCharsets.UTF_8))
                .build();

        HttpResponse<String> response = getEffectiveTransport().send(request);
        int statusCode = response.statusCode();
        String responseBody = response.body();

        // 1. Success (200 OK or 201 Created)
        if (statusCode == 200 || statusCode == 201) {
            String sfRecordId = extractJsonString(responseBody, "salesforceRecordId");
            auditStore.updateSyncStatus(tx.getTransactionId(), "SYNCED", sfRecordId, null);
            SyncResult res = new SyncResult(true, tx.getTransactionId(), "SYNCED", sfRecordId, statusCode,
                    statusCode == 201 ? "Audit transaction created in Salesforce" : "Audit transaction updated in Salesforce");
            return res;
        }

        // 2. Token Expired (401 Unauthorized)
        if (statusCode == 401 && allowTokenRefresh && oauthService != null) {
            try {
                Map<String, Object> refreshRes = oauthService.refreshAccessToken();
                if ("CONNECTED".equals(refreshRes.get("status"))) {
                    String refreshedToken = tokenStorage.getVolatileAccessToken();
                    String refreshedInstanceUrl = tokenStorage.getInstanceUrl();
                    if (refreshedToken != null && refreshedInstanceUrl != null) {
                        return executeSyncPost(tx, payloadJson, refreshedInstanceUrl, refreshedToken, false);
                    }
                }
            } catch (Exception refreshEx) {
                // Token refresh failed
            }
            String errMsg = "Salesforce session expired (HTTP 401). Re-authentication required.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "FAILED", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "FAILED", null, 401, errMsg);
            res.errorMessage = errMsg;
            return res;
        }

        // 3. Validation Failure (400 Bad Request) - permanent failure, do not retry indefinitely
        if (statusCode == 400) {
            String errMsg = extractJsonString(responseBody, "message");
            if (errMsg == null) errMsg = "Salesforce audit validation rejected the payload.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "FAILED", null, "Validation error: " + errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "FAILED", null, 400, errMsg);
            res.errorMessage = errMsg;
            return res;
        }

        // 4. Permission Denied (403 Forbidden)
        if (statusCode == 403) {
            String errMsg = "Permission denied: Ensure DQM_Audit_Writer permission set is assigned to the connected user.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "FAILED", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "FAILED", null, 403, errMsg);
            res.errorMessage = errMsg;
            return res;
        }

        // 5. Remote Apex Endpoint Not Found (404) - treat gracefully as local-only audit
        if (statusCode == 404) {
            String notice = "Remote Apex REST audit endpoint not found in Salesforce Org. Local audit preserved safely.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "LOCAL_ONLY", tx.getMasterRecordId(), notice);
            return new SyncResult(true, tx.getTransactionId(), "LOCAL_ONLY", tx.getMasterRecordId(), 200, notice);
        }

        // 5. Transient Server Errors (5xx or others)
        return handleTransientFailure(tx, statusCode, responseBody);
    }

    private SyncResult handleTransientFailure(MergeTransaction tx, int statusCode, String responseBody) {
        int currentRetry = tx.getSyncRetryCount();
        long delaySeconds = calculateBackoffDelay(currentRetry);

        if (currentRetry >= MAX_RETRY_ATTEMPTS) {
            String errMsg = "Maximum synchronization retries exceeded (" + MAX_RETRY_ATTEMPTS + "/" + MAX_RETRY_ATTEMPTS + "). HTTP " + statusCode;
            auditStore.updateSyncStatus(tx.getTransactionId(), "FAILED", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "FAILED", null, statusCode, errMsg);
            res.errorMessage = errMsg;
            return res;
        } else {
            String errMsg = "Salesforce HTTP " + statusCode + " error. Next retry in " + delaySeconds + " seconds.";
            auditStore.updateSyncStatus(tx.getTransactionId(), "PENDING_RETRY", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "PENDING_RETRY", null, statusCode, errMsg);
            res.retryDelaySeconds = delaySeconds;
            res.errorMessage = errMsg;
            return res;
        }
    }

    private SyncResult handleSyncException(MergeTransaction tx, Exception ex) {
        int currentRetry = tx.getSyncRetryCount();
        long delaySeconds = calculateBackoffDelay(currentRetry);

        if (currentRetry >= MAX_RETRY_ATTEMPTS) {
            String errMsg = "Maximum retries exceeded. Network error: " + ex.getMessage();
            auditStore.updateSyncStatus(tx.getTransactionId(), "FAILED", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "FAILED", null, 500, errMsg);
            res.errorMessage = errMsg;
            return res;
        } else {
            String errMsg = "Network timeout/connection error: " + ex.getMessage() + ". Next retry in " + delaySeconds + "s";
            auditStore.updateSyncStatus(tx.getTransactionId(), "PENDING_RETRY", null, errMsg);
            SyncResult res = new SyncResult(false, tx.getTransactionId(), "PENDING_RETRY", null, 500, errMsg);
            res.retryDelaySeconds = delaySeconds;
            res.errorMessage = errMsg;
            return res;
        }
    }

    /**
     * Exponential backoff calculation: min(300s, 5 * 2^retryCount)
     */
    public long calculateBackoffDelay(int retryCount) {
        return Math.min(300, (long) (5 * Math.pow(2, Math.max(0, retryCount))));
    }

    /**
     * Synchronizes all transactions in PENDING, PENDING_RETRY, or FAILED status.
     */
    public List<SyncResult> syncAllPending() {
        List<MergeTransaction> pendingList = auditStore.getPendingOrFailedSyncTransactions();
        List<SyncResult> results = new ArrayList<>();
        for (MergeTransaction tx : pendingList) {
            results.add(syncTransaction(tx.getTransactionId()));
        }
        return results;
    }

    /**
     * Returns a summary of sync statuses across all persisted audit transactions.
     */
    public Map<String, Object> getSyncStatusSummary() {
        List<MergeTransaction> all = auditStore.getAllTransactions();
        int synced = 0;
        int pending = 0;
        int pendingRetry = 0;
        int failed = 0;

        List<Map<String, Object>> unsyncedList = new ArrayList<>();

        for (MergeTransaction tx : all) {
            String st = tx.getSalesforceSyncStatus();
            if ("SYNCED".equalsIgnoreCase(st)) {
                synced++;
            } else if ("FAILED".equalsIgnoreCase(st)) {
                failed++;
                unsyncedList.add(summarizeTx(tx));
            } else if ("PENDING_RETRY".equalsIgnoreCase(st)) {
                pendingRetry++;
                unsyncedList.add(summarizeTx(tx));
            } else {
                pending++;
                unsyncedList.add(summarizeTx(tx));
            }
        }

        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("totalTransactions", all.size());
        summary.put("syncedCount", synced);
        summary.put("pendingCount", pending);
        summary.put("pendingRetryCount", pendingRetry);
        summary.put("failedCount", failed);
        summary.put("unsyncedTransactions", unsyncedList);
        summary.put("salesforceConnected", getValidAccessToken() != null);
        return summary;
    }

    private Map<String, Object> summarizeTx(MergeTransaction tx) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("transactionId", tx.getTransactionId());
        m.put("sObjectType", tx.getSObjectType());
        m.put("status", tx.getStatus() != null ? tx.getStatus().name() : "DRAFT");
        m.put("syncStatus", tx.getSalesforceSyncStatus());
        m.put("retryCount", tx.getSyncRetryCount());
        m.put("lastSyncAttemptAt", tx.getLastSyncAttemptAt());
        m.put("errorMessage", tx.getSyncErrorMessage());
        return m;
    }

    private String getValidAccessToken() {
        if (tokenStorage == null) return null;
        String token = tokenStorage.getVolatileAccessToken();
        if (token != null && !token.trim().isEmpty()) {
            return token;
        }
        // Try refresh token if available
        if (oauthService != null && tokenStorage.getDecryptedRefreshToken() != null) {
            try {
                Map<String, Object> ref = oauthService.refreshAccessToken();
                if ("CONNECTED".equals(ref.get("status"))) {
                    return tokenStorage.getVolatileAccessToken();
                }
            } catch (Exception ignored) {}
        }
        return null;
    }

    /**
     * Serializes a MergeTransaction into the JSON payload format expected by DqmAuditService.
     */
    public String buildAuditPayload(MergeTransaction tx) {
        StringBuilder sb = new StringBuilder("{");

        appendJsonProp(sb, "transactionId", tx.getTransactionId());
        appendJsonProp(sb, "sObjectType", tx.getSObjectType() != null ? tx.getSObjectType() : "Account");
        appendJsonProp(sb, "masterRecordId", tx.getMasterRecordId());
        appendJsonProp(sb, "masterRecordName", tx.getMasterRecordName());

        // duplicateRecordIds
        sb.append("\"duplicateRecordIds\":[");
        List<String> dupIds = tx.getDuplicateRecordIds();
        if (dupIds != null) {
            for (int i = 0; i < dupIds.size(); i++) {
                sb.append("\"").append(PersistentAuditStore.escapeJson(dupIds.get(i))).append("\"");
                if (i < dupIds.size() - 1) sb.append(",");
            }
        }
        sb.append("],");

        // duplicateRecordNames
        sb.append("\"duplicateRecordNames\":[");
        List<String> dupNames = tx.getDuplicateRecordNames();
        if (dupNames != null) {
            for (int i = 0; i < dupNames.size(); i++) {
                sb.append("\"").append(PersistentAuditStore.escapeJson(dupNames.get(i))).append("\"");
                if (i < dupNames.size() - 1) sb.append(",");
            }
        }
        sb.append("],");

        appendJsonProp(sb, "executedBy", tx.getExecutedBy());
        appendJsonProp(sb, "startedAt", tx.getStartedAt());
        appendJsonProp(sb, "completedAt", tx.getCompletedAt());
        appendJsonProp(sb, "status", tx.getStatus() != null ? tx.getStatus().name() : "SUCCESS");
        appendJsonProp(sb, "summary", tx.getSummary());
        appendJsonProp(sb, "errorDetails", tx.getErrorDetails());

        sb.append("\"durationMs\":").append(tx.getDurationMs()).append(",");
        sb.append("\"totalRecordsProcessed\":").append(tx.getTotalRecordsProcessed()).append(",");
        sb.append("\"successfulOperations\":").append(tx.getSuccessfulOperations()).append(",");
        sb.append("\"failedOperations\":").append(tx.getFailedOperations()).append(",");
        sb.append("\"mock\":").append(tx.isMock()).append(",");
        appendJsonProp(sb, "source", "LOCAL_SYNC");
        appendJsonProp(sb, "idempotencyKey", "KEY-" + tx.getTransactionId());

        // fieldChanges
        sb.append("\"fieldChanges\":[");
        List<FieldAuditEntry> fList = tx.getFieldChanges();
        if (fList != null) {
            for (int i = 0; i < fList.size(); i++) {
                FieldAuditEntry f = fList.get(i);
                sb.append("{");
                appendJsonProp(sb, "recordId", f.getRecordId());
                appendJsonProp(sb, "fieldApiName", f.getFieldApiName());
                appendJsonProp(sb, "fieldLabel", f.getFieldLabel());
                appendJsonProp(sb, "oldValue", f.getOldValue());
                appendJsonProp(sb, "newValue", f.getNewValue());
                appendJsonProp(sb, "sourceRecordId", f.getSourceRecordId());
                appendJsonProp(sb, "survivorshipStrategy", f.getSurvivorshipStrategy());
                appendJsonProp(sb, "status", f.getStatus());
                sb.append("\"errorMessage\":").append(f.getErrorMessage() == null ? "null" : "\"" + PersistentAuditStore.escapeJson(f.getErrorMessage()) + "\"");
                sb.append("}");
                if (i < fList.size() - 1) sb.append(",");
            }
        }
        sb.append("],");

        // relatedRecordImpacts
        sb.append("\"relatedRecordImpacts\":[");
        List<RelatedRecordImpact> rList = tx.getRelatedRecordImpacts();
        if (rList != null) {
            for (int i = 0; i < rList.size(); i++) {
                RelatedRecordImpact r = rList.get(i);
                sb.append("{");
                appendJsonProp(sb, "relatedObjectApiName", r.getRelatedObjectApiName());
                appendJsonProp(sb, "childRecordId", r.getChildRecordId());
                appendJsonProp(sb, "childRecordName", r.getChildRecordName());
                appendJsonProp(sb, "originalParentId", r.getOriginalParentId());
                appendJsonProp(sb, "newParentId", r.getNewParentId());
                appendJsonProp(sb, "status", r.getStatus());
                appendJsonProp(sb, "executionMode", "SIMULATED");
                sb.append("\"errorDetails\":").append(r.getErrorDetails() == null ? "null" : "\"" + PersistentAuditStore.escapeJson(r.getErrorDetails()) + "\"");
                sb.append("}");
                if (i < rList.size() - 1) sb.append(",");
            }
        }
        sb.append("]");

        sb.append("}");
        return sb.toString();
    }

    private static void appendJsonProp(StringBuilder sb, String key, String val) {
        sb.append("\"").append(key).append("\":");
        if (val == null) {
            sb.append("null,");
        } else {
            sb.append("\"").append(PersistentAuditStore.escapeJson(val)).append("\",");
        }
    }

    private static String extractJsonString(String json, String key) {
        if (json == null) return null;
        Pattern p = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*\"([^\"]*)\"");
        Matcher m = p.matcher(json);
        if (m.find()) return m.group(1);
        return null;
    }
}
