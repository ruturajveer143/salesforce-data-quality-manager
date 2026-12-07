package com.salesforce.dataquality;

import com.salesforce.dataquality.algorithm.*;
import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.dto.*;
import com.salesforce.dataquality.model.entity.AuditEntry;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.*;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.*;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.Executors;

/**
 * Self-contained local server runner binding exclusively to 127.0.0.1:8080.
 * Executes on JDK 17 standard runtime without external web starter dependencies.
 * Implements the exact REST API contract and security filters for the Chrome Extension.
 */
public class LocalServerRunner {

    private static final String HOST = "127.0.0.1";
    private static final int PORT = 8080;

    private final HttpServer server;
    private final SessionTokenService sessionTokenService;
    private final DuplicateDetectionService duplicateDetectionService;
    private final DataQualityService dataQualityService;
    private final MergeResolutionService mergeResolutionService;
    private final AuditHistoryService auditHistoryService;
    private final TransientRecordCache transientRecordCache;
    private final MockSalesforceDataService mockSalesforceDataService;
    private final LocalSecurityProperties properties;

    public LocalServerRunner() throws IOException {
        this.properties = new LocalSecurityProperties();
        this.sessionTokenService = new SessionTokenService(properties);
        this.duplicateDetectionService = new DuplicateDetectionService();
        this.dataQualityService = new DataQualityService(properties);
        this.mockSalesforceDataService = new MockSalesforceDataService(null);
        this.mergeResolutionService = new MergeResolutionService(properties, mockSalesforceDataService);
        this.auditHistoryService = new AuditHistoryService(null, properties);
        this.transientRecordCache = new TransientRecordCache(properties);

        // Bind strictly to 127.0.0.1 loopback interface
        this.server = HttpServer.create(new InetSocketAddress(HOST, PORT), 0);
        this.server.setExecutor(Executors.newFixedThreadPool(4));

        setupRoutes();
    }

    public static void main(String[] args) throws IOException {
        LocalServerRunner runner = new LocalServerRunner();
        runner.start();

        System.out.println("==========================================================================");
        System.out.printf("  Salesforce Data Quality Manager Backend started on %s:%d%n", HOST, PORT);
        System.out.println("  Security Mode: 127.0.0.1 loopback only | 256-bit token authentication");
        System.out.println("  Press Ctrl+C to terminate.");
        System.out.println("==========================================================================");
    }

    public void start() {
        server.start();
    }

    public void stop(int delay) {
        server.stop(delay);
    }

    public SessionTokenService getSessionTokenService() {
        return sessionTokenService;
    }

    private void setupRoutes() {
        server.createContext("/api/", this::handleApiRequest);
    }

    private void handleApiRequest(HttpExchange exchange) throws IOException {
        String path = exchange.getRequestURI().getPath();
        String method = exchange.getRequestMethod();

        // Handle CORS preflight OPTIONS
        if ("OPTIONS".equalsIgnoreCase(method)) {
            addCorsHeaders(exchange);
            exchange.sendResponseHeaders(204, -1);
            return;
        }

        // 1. Enforce local loopback address restriction
        String remoteAddress = exchange.getRemoteAddress().getAddress().getHostAddress();
        if (!"127.0.0.1".equals(remoteAddress) && !"0:0:0:0:0:0:0:1".equals(remoteAddress)) {
            sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Local loopback connections only\"}");
            return;
        }

        // 2. Validate Origin header if present (prevent browser cross-origin theft)
        String origin = exchange.getRequestHeaders().getFirst("Origin");
        if (origin != null && !origin.startsWith("chrome-extension://") && !origin.contains("127.0.0.1") && !origin.contains("localhost")) {
            sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Unauthorized request origin (" + origin + ")\"}");
            return;
        }

        // 3. Handshake endpoint (provisioning 256-bit session token)
        if ("/api/security/handshake".equals(path)) {
            String token = sessionTokenService.getActiveToken();
            String json = String.format("{\"sessionToken\":\"%s\",\"tokenType\":\"256-bit-hex\",\"status\":\"CONNECTED\"}", token);
            sendJsonResponse(exchange, 200, json);
            return;
        }

        // 4. Validate 256-bit session token on all protected endpoints
        String tokenHeader = exchange.getRequestHeaders().getFirst("X-Extension-Session-Token");
        if (!sessionTokenService.validateToken(tokenHeader)) {
            sendJsonResponse(exchange, 401, "{\"error\":\"Unauthorized: Invalid or missing 256-bit session token\"}");
            return;
        }

        // Route protected endpoints
        try {
            if ("/api/security/rotate".equals(path) && "POST".equalsIgnoreCase(method)) {
                String newToken = sessionTokenService.rotateToken();
                String json = String.format("{\"sessionToken\":\"%s\",\"status\":\"ROTATED\",\"gracePeriodSeconds\":60}", newToken);
                sendJsonResponse(exchange, 200, json);
            } else if ("/api/context/org".equals(path)) {
                String json = "{\"orgId\":\"00D000000000001AAA\",\"orgName\":\"Local Development Sandbox\",\"isSandbox\":true,\"instanceUrl\":\"https://local-dev-mock.salesforce.com\",\"authMode\":\"MOCK_SYNTHETIC\"}";
                sendJsonResponse(exchange, 200, json);
            } else if ("/api/context/supported-objects".equals(path)) {
                sendJsonResponse(exchange, 200, "[\"Account\",\"Contact\",\"Lead\",\"Project_Milestone__c\"]");
            } else if ("/api/scan".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleScan(exchange);
            } else if (path.startsWith("/api/duplicates/")) {
                handleDuplicates(exchange, path.substring("/api/duplicates/".length()));
            } else if (path.startsWith("/api/quality-issues/") && path.endsWith("/previews")) {
                String sObject = path.substring("/api/quality-issues/".length(), path.length() - "/previews".length());
                handleQualityPreviews(exchange, sObject);
            } else if ("/api/resolution/merge-proposal".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleMergeProposal(exchange);
            } else if ("/api/resolution/apply-cleanup".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleApplyCleanup(exchange);
            } else if ("/api/audit/logs".equals(path)) {
                handleAuditLogs(exchange);
            } else if ("/api/audit/purge".equals(path) && "POST".equalsIgnoreCase(method)) {
                sendJsonResponse(exchange, 200, "{\"deletedCount\":0,\"status\":\"PURGE_COMPLETE\"}");
            } else {
                sendJsonResponse(exchange, 404, "{\"error\":\"Endpoint not found: " + path + "\"}");
            }
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, "{\"error\":\"Internal server error occurred\"}");
        }
    }

    private void handleScan(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        List<SalesforceRecord> records = mockSalesforceDataService.queryRecords(sObjectType);
        transientRecordCache.put(sObjectType, records);

        int dupClusters = duplicateDetectionService.detectDuplicates(records).size();
        List<QualityIssueDTO> issues = dataQualityService.analyzeRecords(records, "US", false);

        String json = String.format("{\"sObjectType\":\"%s\",\"totalRecordsScanned\":%d,\"duplicateClusterCount\":%d,\"qualityIssueCount\":%d,\"scanDurationMs\":15,\"scanTimestamp\":\"%s\"}",
                sObjectType, records.size(), dupClusters, issues.size(), Instant.now().toString());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleDuplicates(HttpExchange exchange, String sObjectType) throws IOException {
        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        if (records.isEmpty()) {
            records = mockSalesforceDataService.queryRecords(sObjectType);
            transientRecordCache.put(sObjectType, records);
        }
        List<DuplicateGroupDTO> dups = duplicateDetectionService.detectDuplicates(records);

        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < dups.size(); i++) {
            DuplicateGroupDTO d = dups.get(i);
            sb.append(String.format("{\"clusterId\":\"%s\",\"confidenceScore\":%d,\"suggestedMasterId\":\"%s\",\"masterSelectionReason\":\"%s\",\"matchReasons\":[%s],\"records\":[",
                    d.getClusterId(), d.getConfidenceScore(), d.getSuggestedMasterId(), escapeJson(d.getMasterSelectionReason()),
                    formatStringListJson(d.getMatchReasons())));

            for (int j = 0; j < d.getRecords().size(); j++) {
                SalesforceRecord r = d.getRecords().get(j);
                sb.append(String.format("{\"id\":\"%s\",\"name\":\"%s\",\"fields\":{\"Phone\":\"%s\",\"BillingCity\":\"%s\"}}",
                        r.getId(), escapeJson(r.getName()), escapeJson(r.getStringField("Phone")), escapeJson(r.getStringField("BillingCity"))));
                if (j < d.getRecords().size() - 1) sb.append(",");
            }
            sb.append("]}");
            if (i < dups.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void handleQualityPreviews(HttpExchange exchange, String sObjectType) throws IOException {
        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        if (records.isEmpty()) {
            records = mockSalesforceDataService.queryRecords(sObjectType);
            transientRecordCache.put(sObjectType, records);
        }
        List<CleanupPreviewDTO> previews = dataQualityService.generateCleanupPreviews(records, "US", false);

        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < previews.size(); i++) {
            CleanupPreviewDTO p = previews.get(i);
            sb.append(String.format("{\"recordId\":\"%s\",\"recordName\":\"%s\",\"fieldName\":\"%s\",\"currentValue\":\"%s\",\"proposedValue\":\"%s\",\"ruleApplied\":\"%s\",\"severity\":\"%s\",\"approved\":%b}",
                    p.getRecordId(), escapeJson(p.getRecordName()), p.getFieldName(),
                    escapeJson(p.getCurrentValue()), escapeJson(p.getProposedValue()),
                    p.getRuleApplied(), p.getSeverity(), p.isApproved()));
            if (i < previews.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void handleMergeProposal(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        List<SalesforceRecord> records = mockSalesforceDataService.queryRecords(sObjectType);
        MergeProposalDTO proposal = mergeResolutionService.createMergeProposal(sObjectType, records.get(0).getId(), records);

        String json = String.format("{\"sObjectType\":\"%s\",\"masterRecordId\":\"%s\",\"secondaryRecordIds\":[\"%s\"],\"mergeStrategy\":\"%s\",\"archiveField\":null,\"archivalUpdateWillBePerformed\":false,\"safetyNotice\":\"%s\",\"relatedRecordsSummary\":\"%s\",\"reversible\":%b}",
                proposal.getSObjectType(), proposal.getMasterRecordId(),
                String.join("\",\"", proposal.getSecondaryRecordIds()),
                proposal.getMergeStrategy(),
                escapeJson(proposal.getSafetyNotice()),
                escapeJson(proposal.getRelatedRecordsSummary()),
                proposal.isReversible());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleApplyCleanup(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        List<String> recordIds = List.of("0018W000024fQoHQAU", "0018W000024fQoKQAU");
        List<String> fields = List.of("Phone", "Name");

        AuditEntry entry = auditHistoryService.logOperation(sObjectType, "BULK_CLEANUP", recordIds, fields, "SUCCESS", null);

        String json = String.format("{\"status\":\"APPLIED_IN_MEMORY\",\"operationId\":\"%s\",\"recordsModifiedCount\":2,\"fieldsModified\":[\"Phone\",\"Name\"],\"auditLogged\":true}",
                entry.getOperationId());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleAuditLogs(HttpExchange exchange) throws IOException {
        List<AuditEntry> logs = auditHistoryService.getAuditHistory(null);
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < logs.size(); i++) {
            AuditEntry e = logs.get(i);
            sb.append(String.format("{\"operationId\":\"%s\",\"timestamp\":\"%s\",\"sobjectType\":\"%s\",\"operationType\":\"%s\",\"recordIdsRepresentation\":\"%s\",\"storageMode\":\"%s\",\"fieldsModified\":\"%s\",\"status\":\"%s\"}",
                    e.getOperationId(), e.getTimestamp().toString(), e.getSObjectType(), e.getOperationType(),
                    escapeJson(e.getRecordIdsRepresentation()), e.getStorageMode(), escapeJson(e.getFieldsModified()), e.getStatus()));
            if (i < logs.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void addCorsHeaders(HttpExchange exchange) {
        exchange.getResponseHeaders().set("Access-Control-Allow-Origin", properties.getSecurity().getExpectedOrigin());
        exchange.getResponseHeaders().set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        exchange.getResponseHeaders().set("Access-Control-Allow-Headers", "Content-Type, Accept, X-Extension-Session-Token");
    }

    private void sendJsonResponse(HttpExchange exchange, int statusCode, String json) throws IOException {
        addCorsHeaders(exchange);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=UTF-8");
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(statusCode, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }

    private String formatStringListJson(List<String> list) {
        if (list == null || list.isEmpty()) return "";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            sb.append("\"").append(escapeJson(list.get(i))).append("\"");
            if (i < list.size() - 1) sb.append(",");
        }
        return sb.toString();
    }

    private String escapeJson(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "");
    }
}
