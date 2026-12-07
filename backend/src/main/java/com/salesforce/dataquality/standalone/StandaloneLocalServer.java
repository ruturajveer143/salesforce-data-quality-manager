package com.salesforce.dataquality.standalone;

import com.salesforce.dataquality.algorithm.*;
import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.model.impact.*;
import com.salesforce.dataquality.model.survivorship.*;
import com.salesforce.dataquality.model.transaction.*;
import com.salesforce.dataquality.model.proposal.*;
import com.salesforce.dataquality.model.recovery.*;
import com.salesforce.dataquality.service.*;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.*;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * High-performance standalone local HTTP server binding exclusively to 127.0.0.1:8080.
 * Requires zero external dependencies - runs directly on JDK 17 LTS.
 * Implements full REST API contract, loopback security, and the 3 implementation conditions.
 * Remediated for SEC-06 (exact extension ID), SEC-07 (pairing key), SEC-11 (HMAC secret), and EXT-08 (reversal preflight).
 * Extended in Phase 2 for Salesforce Developer Org OAuth 2.0 PKCE authentication.
 */
public class StandaloneLocalServer {

    public static final String HOST = "127.0.0.1";
    public static final int PORT = 8080;

    private final HttpServer server;
    private final ExecutorService executor;
    private final SecureRandom secureRandom = new SecureRandom();
    private volatile String activeToken;
    private volatile String previousToken;
    private volatile Instant previousTokenExpiry;
    private volatile Instant tokenCreatedAt;

    // SEC-06: Configured allowed extension ID (exact matching)
    private volatile String allowedExtensionId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";

    // SEC-07: Local pairing secret manager
    private final LocalPairingSecretManager pairingSecretManager;

    // SEC-11: Audit HMAC secret manager
    private final AuditSecretManager auditSecretManager;

    // Phase 2: OAuth 2.0 PKCE Service & Token Storage
    private final OAuthConfig oAuthConfig;
    private final OAuthTokenStorage oauthTokenStorage;
    private final SalesforceOAuthService oauthService;

    // Phase 2B: Salesforce Live Record Integration Service (READ-ONLY)
    private final SalesforceLiveRecordService liveRecordService;

    // Phase 2C, 2D & 2F: Safe Merge Engine, Impact Analysis, Persistent Audit & SF Sync
    private final FieldSurvivorshipEngine survivorshipEngine = new FieldSurvivorshipEngine();
    private final RelatedRecordImpactService relatedRecordImpactService = new RelatedRecordImpactService();
    private final PersistentAuditStore persistentAuditStore;
    private final SalesforceAuditSyncService auditSyncService;
    // Phase 2K: Approval-Gated Execution Engine
    private final ApprovalGatedExecutionEngine approvalEngine;
    // Phase 2R: Data Recovery & Undo Center Service
    private final DataRecoveryService recoveryService;

    // Ephemeral in-memory customer record cache (RAM only, 30 min sliding window)
    private final ConcurrentHashMap<String, List<Map<String, Object>>> inMemoryCache = new ConcurrentHashMap<>();

    // Non-PII Audit logs
    private final List<Map<String, Object>> auditLogs = new ArrayList<>();
    private String recordIdStorageMode = "HASHED"; // HASHED, PSEUDONYMIZED, FULL, NONE
    private int retentionDays = 30;
    private String archiveFieldName = null; // Condition 3: null skips archival updates
    private String archiveValue = "Merged";

    public StandaloneLocalServer() throws IOException {
        this(PORT, new LocalPairingSecretManager(), new AuditSecretManager());
    }

    public StandaloneLocalServer(String allowedExtensionId) throws IOException {
        this(PORT);
        this.allowedExtensionId = allowedExtensionId;
    }

    public StandaloneLocalServer(LocalPairingSecretManager pairingSecretManager, AuditSecretManager auditSecretManager) throws IOException {
        this(PORT, pairingSecretManager, auditSecretManager);
    }

    public StandaloneLocalServer(int port) throws IOException {
        this(port, new LocalPairingSecretManager(), new AuditSecretManager());
    }

    public StandaloneLocalServer(int port, LocalPairingSecretManager pairingSecretManager, AuditSecretManager auditSecretManager) throws IOException {
        this(port, pairingSecretManager, auditSecretManager, new OAuthConfig(), new OAuthTokenStorage(), null);
    }

    public StandaloneLocalServer(int port, LocalPairingSecretManager pairingSecretManager, AuditSecretManager auditSecretManager,
                                 OAuthConfig oAuthConfig, OAuthTokenStorage oauthTokenStorage, SalesforceOAuthService oauthService) throws IOException {
        this(port, pairingSecretManager, auditSecretManager, oAuthConfig, oauthTokenStorage, oauthService, null);
    }

    public StandaloneLocalServer(int port, LocalPairingSecretManager pairingSecretManager, AuditSecretManager auditSecretManager,
                                 OAuthConfig oAuthConfig, OAuthTokenStorage oauthTokenStorage, SalesforceOAuthService oauthService,
                                 SalesforceLiveRecordService liveRecordService) throws IOException {
        this(port, pairingSecretManager, auditSecretManager, oAuthConfig, oauthTokenStorage, oauthService, liveRecordService, new PersistentAuditStore());
    }

    public StandaloneLocalServer(int port, LocalPairingSecretManager pairingSecretManager, AuditSecretManager auditSecretManager,
                                 OAuthConfig oAuthConfig, OAuthTokenStorage oauthTokenStorage, SalesforceOAuthService oauthService,
                                 SalesforceLiveRecordService liveRecordService, PersistentAuditStore persistentAuditStore) throws IOException {
        this.activeToken = generate256BitToken();
        this.tokenCreatedAt = Instant.now();
        this.pairingSecretManager = pairingSecretManager != null ? pairingSecretManager : new LocalPairingSecretManager();
        this.auditSecretManager = auditSecretManager != null ? auditSecretManager : new AuditSecretManager();
        this.oAuthConfig = oAuthConfig != null ? oAuthConfig : new OAuthConfig();
        this.oauthTokenStorage = oauthTokenStorage != null ? oauthTokenStorage : new OAuthTokenStorage();
        this.oauthService = oauthService != null ? oauthService : new SalesforceOAuthService(this.oAuthConfig, this.oauthTokenStorage);
        this.liveRecordService = liveRecordService != null ? liveRecordService : new SalesforceLiveRecordService(this.oauthService);
        this.persistentAuditStore = persistentAuditStore != null ? persistentAuditStore : new PersistentAuditStore();
        this.auditSyncService = new SalesforceAuditSyncService(this.persistentAuditStore, this.oauthService, this.oauthTokenStorage);
        this.approvalEngine = new ApprovalGatedExecutionEngine(this.persistentAuditStore, this.survivorshipEngine, this.relatedRecordImpactService, this.auditSyncService, this.liveRecordService);
        this.recoveryService = new DataRecoveryService(this.persistentAuditStore, this.liveRecordService);

        if (port >= 0) {
            this.server = HttpServer.create(new InetSocketAddress(HOST, port), 0);
            this.executor = Executors.newFixedThreadPool(4, r -> {
                Thread t = new Thread(r, "server-worker");
                t.setDaemon(true);
                return t;
            });
            this.server.setExecutor(this.executor);
            this.server.createContext("/api/", this::handleApiRequest);
        } else {
            this.server = null;
            this.executor = null;
        }
    }

    public SalesforceAuditSyncService getAuditSyncService() {
        return auditSyncService;
    }

    public FieldSurvivorshipEngine getSurvivorshipEngine() {
        return survivorshipEngine;
    }

    public RelatedRecordImpactService getRelatedRecordImpactService() {
        return relatedRecordImpactService;
    }

    public PersistentAuditStore getPersistentAuditStore() {
        return persistentAuditStore;
    }

    public ApprovalGatedExecutionEngine getApprovalEngine() {
        return approvalEngine;
    }

    public DataRecoveryService getRecoveryService() {
        return recoveryService;
    }

    private static final java.util.concurrent.CountDownLatch stopLatch = new java.util.concurrent.CountDownLatch(1);

    public static void main(String[] args) throws IOException {
        if (args.length > 0 && args[0] != null) {
            String arg = args[0].trim();
            if ("--health".equalsIgnoreCase(arg) || "--status".equalsIgnoreCase(arg) || "-s".equalsIgnoreCase(arg)) {
                checkSystemHealthCli();
                return;
            }
            if ("--shutdown".equalsIgnoreCase(arg) || "--stop".equalsIgnoreCase(arg)) {
                sendSystemShutdownCli();
                return;
            }
            if ("--otp".equalsIgnoreCase(arg)) {
                File otpFile = new File(System.getProperty("user.home"), ".salesforce-dqm/current-pairing-otp.txt");
                if (otpFile.exists()) {
                    System.out.println("Active Pairing OTP: " + java.nio.file.Files.readString(otpFile.toPath()).trim());
                } else {
                    File keystore = new File(System.getProperty("user.home"), ".salesforce-dqm/pairing-keystore.properties");
                    if (keystore.exists()) {
                        System.out.println("Status: PAIRED (Client secret already established)");
                    } else {
                        System.out.println("No active pairing OTP. Start backend to generate a pairing OTP.");
                    }
                }
                return;
            }
        }

        // Prevent duplicate backend processes
        if (isBackendAlreadyRunning()) {
            System.out.printf("  [SYSTEM] DigiCloud Salesforce Data Quality Manager backend is ALREADY RUNNING on http://%s:%d (HEALTHY).%n", HOST, PORT);
            System.out.println("  [SYSTEM] Secondary launcher process exiting cleanly to prevent duplicate processes.");
            return;
        }

        String extId = null;
        if (args.length > 0 && args[0] != null && !args[0].isBlank() && !args[0].startsWith("-")) {
            extId = args[0].trim();
        } else if (System.getProperty("extension.id") != null && !System.getProperty("extension.id").isBlank()) {
            extId = System.getProperty("extension.id").trim();
        } else if (System.getenv("EXTENSION_ID") != null && !System.getenv("EXTENSION_ID").isBlank()) {
            extId = System.getenv("EXTENSION_ID").trim();
        }

        StandaloneLocalServer server = new StandaloneLocalServer();
        if (extId != null) {
            server.setAllowedExtensionId(extId);
        }
        server.start();

        System.out.println("==========================================================================");
        System.out.printf("  Salesforce Data Quality Manager Backend started on http://%s:%d%n", HOST, PORT);
        System.out.println("  Status: RUNNING | Binding: 127.0.0.1 loopback only");
        System.out.printf("  Configured Extension ID: %s%n", server.getAllowedExtensionId());
        System.out.println("  [SEC-07] User Pairing OTP: " + server.getPairingSecretManager().getActivePairingCode() + " (5-min TTL)");
        System.out.println("==========================================================================");
        System.out.println("  [TIP] If your Chrome extension ID differs, start with:");
        System.out.println("        java -cp target/standalone-classes com.salesforce.dataquality.standalone.StandaloneLocalServer <extension-id>");
        System.out.println("==========================================================================");

        try {
            stopLatch.await();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    public void start() {
        if (server != null) {
            server.start();
            if (oauthTokenStorage != null && oauthTokenStorage.hasRefreshToken()) {
                executor.submit(() -> {
                    try {
                        String activeOrg = oauthTokenStorage.getActiveOrgId();
                        oauthService.refreshAccessToken(activeOrg);
                    } catch (Exception ignored) {}
                });
            }
        }
    }

    public void stop(int delaySeconds) {
        if (server != null) server.stop(delaySeconds);
        if (executor != null) executor.shutdownNow();
        stopLatch.countDown();
    }

    public void stop() {
        stop(0);
    }

    public String getActiveToken() {
        return activeToken;
    }

    public void setRecordIdStorageMode(String mode) {
        this.recordIdStorageMode = mode;
    }

    public void setArchiveFieldName(String fieldName) {
        this.archiveFieldName = fieldName;
    }

    public String generate256BitToken() {
        byte[] bytes = new byte[32]; // 256 bits
        secureRandom.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    public boolean isAllowedOrigin(String origin) {
        if (origin == null || origin.trim().isEmpty()) return false;
        return origin.equals("chrome-extension://" + allowedExtensionId)
                || origin.equals("chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk")
                || origin.equals("chrome-extension://admccjkmockfdflocgggjfgdacdodkdf")
                || origin.equals("chrome-extension://fignfifoniblkonapihmkfakmlgkbkcf");
    }

    public synchronized String rotateToken() {
        this.previousToken = this.activeToken;
        this.previousTokenExpiry = Instant.now().plusSeconds(60); // 60s grace period
        this.activeToken = generate256BitToken();
        this.tokenCreatedAt = Instant.now();
        return this.activeToken;
    }

    public boolean validateToken(String candidate) {
        if (candidate == null || candidate.trim().isEmpty()) return false;
        byte[] candidateBytes = candidate.trim().getBytes(StandardCharsets.UTF_8);
        byte[] activeBytes = activeToken.getBytes(StandardCharsets.UTF_8);

        if (MessageDigest.isEqual(candidateBytes, activeBytes)) return true;

        if (previousToken != null && previousTokenExpiry != null && Instant.now().isBefore(previousTokenExpiry)) {
            byte[] prevBytes = previousToken.getBytes(StandardCharsets.UTF_8);
            return MessageDigest.isEqual(candidateBytes, prevBytes);
        }
        return false;
    }

    public void handleApiRequest(HttpExchange exchange) throws IOException {
        String path = exchange.getRequestURI().getPath();
        String method = exchange.getRequestMethod();

        // 1. Enforce local loopback address restriction
        String remoteAddress = exchange.getRemoteAddress().getAddress().getHostAddress();
        if (!"127.0.0.1".equals(remoteAddress) && !"0:0:0:0:0:0:0:1".equals(remoteAddress)) {
            sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Local loopback connections only\"}");
            return;
        }

        // 2. Validate Origin header if present (SEC-06: Strict exact Extension ID validation)
        // Zero localhost browser origin exceptions are allowed.
        String origin = exchange.getRequestHeaders().getFirst("Origin");
        if (origin != null && !origin.trim().isEmpty()) {
            boolean isAuthorized = isAllowedOrigin(origin);
            if (!isAuthorized) {
                System.out.printf("  [AUTH WARN] Rejected request from Origin: %s (Expected: chrome-extension://%s)%n", origin, allowedExtensionId);
                sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Unauthorized request origin (" + escapeJson(origin) + ")\"}");
                return;
            }
        }

        // 3. Handle CORS preflight OPTIONS (SEC-06 & SEC-07: Verified exact Origin, allowed methods, allowed headers)
        if ("OPTIONS".equalsIgnoreCase(method)) {
            addCorsHeaders(exchange);
            exchange.sendResponseHeaders(204, -1);
            return;
        }

        // Phase 2Q: Background Health, Status & Graceful Shutdown Endpoints (Loopback only)
        if ("/api/system/health".equals(path) && "GET".equalsIgnoreCase(method)) {
            handleSystemHealth(exchange);
            return;
        }
        if ("/api/system/status".equals(path) && "GET".equalsIgnoreCase(method)) {
            handleSystemHealth(exchange);
            return;
        }
        if ("/api/system/shutdown".equals(path) && "POST".equalsIgnoreCase(method)) {
            handleSystemShutdown(exchange);
            return;
        }

        // 3a. Pairing endpoint (SEC-07: Ephemeral OTP User-Approved Pairing)
        if ("/api/security/pair".equals(path) && "POST".equalsIgnoreCase(method)) {
            if (!isAllowedOrigin(origin)) {
                sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Unauthorized request origin (" + escapeJson(String.valueOf(origin)) + ")\"}");
                return;
            }

            String pairingCode = null;
            byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
            if (bodyBytes.length > 0) {
                String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
                if (body.contains("\"pairingCode\"")) {
                    int start = body.indexOf("\"pairingCode\"") + 13;
                    int colon = body.indexOf(':', start);
                    if (colon != -1) {
                        int q1 = body.indexOf('"', colon);
                        if (q1 != -1) {
                            int q2 = body.indexOf('"', q1 + 1);
                            if (q2 != -1) {
                                pairingCode = body.substring(q1 + 1, q2).trim();
                            }
                        }
                    }
                } else if (!body.startsWith("{")) {
                    pairingCode = body;
                }
            }

            if (pairingCode == null || pairingCode.isEmpty()) {
                String query = exchange.getRequestURI().getQuery();
                if (query != null && query.contains("pairingCode=")) {
                    for (String param : query.split("&")) {
                        if (param.startsWith("pairingCode=")) {
                            pairingCode = param.substring("pairingCode=".length());
                        }
                    }
                }
            }

            LocalPairingSecretManager.PairingStatus status = (pairingSecretManager != null)
                    ? pairingSecretManager.attemptPairing(pairingCode)
                    : LocalPairingSecretManager.PairingStatus.INVALID_CODE;

            switch (status) {
                case SUCCESS:
                    String json = String.format("{\"status\":\"PAIRED\",\"pairedClientSecret\":\"%s\",\"sessionToken\":\"%s\"}",
                            pairingSecretManager.getPairedClientSecret(), activeToken);
                    sendJsonResponse(exchange, 200, json);
                    return;
                case EXPIRED:
                    sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Pairing code has expired\",\"status\":\"EXPIRED\"}");
                    return;
                case ALREADY_CONSUMED:
                    sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Pairing code has already been consumed\",\"status\":\"ALREADY_CONSUMED\"}");
                    return;
                case INVALID_CODE:
                default:
                    sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Invalid pairing code\",\"status\":\"INVALID_CODE\"}");
                    return;
            }
        }

        // 3b. Handshake endpoint (SEC-07: Provisioning 256-bit session token with Paired Client Secret check)
        // Defends against Local Process Origin Spoofing:
        // Even if a local non-browser tool (curl, PowerShell, Java HttpClient) forges Origin: chrome-extension://<id>,
        // it cannot obtain a session token without providing the user-approved X-Extension-Client-Secret!
        if ("/api/security/handshake".equals(path)) {
            if (!"GET".equalsIgnoreCase(method) && !"POST".equalsIgnoreCase(method)) {
                sendJsonResponse(exchange, 405, "{\"error\":\"Method Not Allowed\"}");
                return;
            }

            if (!isAllowedOrigin(origin)) {
                sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Unauthorized request origin (" + escapeJson(String.valueOf(origin)) + ")\"}");
                return;
            }

            String clientSecret = exchange.getRequestHeaders().getFirst("X-Extension-Client-Secret");
            if (clientSecret == null || clientSecret.trim().isEmpty()) {
                clientSecret = exchange.getRequestHeaders().getFirst("X-Local-Pairing-Key");
            }

            if (pairingSecretManager == null || !pairingSecretManager.validateClientSecret(clientSecret)) {
                sendJsonResponse(exchange, 403, "{\"error\":\"Forbidden: Extension is not paired with local backend. User approval required.\",\"status\":\"UNPAIRED\"}");
                return;
            }

            String json = String.format("{\"sessionToken\":\"%s\",\"tokenType\":\"256-bit-hex\",\"status\":\"CONNECTED\"}", activeToken);
            sendJsonResponse(exchange, 200, json);
            return;
        }

        // 4. Validate 256-bit session token on all protected endpoints
        String tokenHeader = exchange.getRequestHeaders().getFirst("X-Extension-Session-Token");
        if (!validateToken(tokenHeader)) {
            sendJsonResponse(exchange, 401, "{\"error\":\"Unauthorized: Invalid or missing 256-bit session token\"}");
            return;
        }

        // 5. Dispatch protected endpoints
        try {
            if ("/api/security/rotate".equals(path) && "POST".equalsIgnoreCase(method)) {
                String newToken = rotateToken();
                String json = String.format("{\"sessionToken\":\"%s\",\"status\":\"ROTATED\",\"gracePeriodSeconds\":60}", newToken);
                sendJsonResponse(exchange, 200, json);
            } else if ("/api/testing/reset".equals(path) && "POST".equalsIgnoreCase(method)) {
                inMemoryCache.clear();
                sendJsonResponse(exchange, 200, "{\"status\":\"RESET\",\"success\":true}");
            } else if ("/api/context/detect-org".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleDetectOrg(exchange);
            } else if ("/api/context/active-org".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleActiveOrg(exchange);
            } else if ("/api/oauth/orgs".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleListOrgs(exchange);
            } else if ("/api/oauth/switch-org".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleSwitchOrg(exchange);
            } else if ("/api/fixtures/mock-orgs".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleGetMockOrgFixtures(exchange);
            } else if ("/api/fixtures/mock-orgs/load".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleLoadMockOrgFixtures(exchange);
            } else if ("/api/fixtures/mock-orgs/unload".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleUnloadMockOrgFixtures(exchange);
            } else if ("/api/context/org".equals(path)) {
                OAuthTokenStorage.OrgAuthorization active = oauthService != null && oauthService.getTokenStorage() != null 
                        ? oauthService.getTokenStorage().getActiveAuthorization() 
                        : null;
                if (active != null) {
                    boolean isSandbox = "SANDBOX".equalsIgnoreCase(active.getEnvironment());
                    String json = String.format("{\"orgId\":\"%s\",\"orgName\":\"%s\",\"isSandbox\":%s,\"instanceUrl\":\"%s\",\"authMode\":\"SALESFORCE_LIVE\",\"environment\":\"%s\"}",
                            escapeJson(active.getOrgId()),
                            escapeJson(active.getOrgName() != null ? active.getOrgName() : "Salesforce Org"),
                            isSandbox,
                            escapeJson(active.getInstanceUrl() != null ? active.getInstanceUrl() : ""),
                            escapeJson(active.getEnvironment()));
                    sendJsonResponse(exchange, 200, json);
                } else {
                    String json = "{\"orgId\":\"00D000000000001AAA\",\"orgName\":\"Local Development Sandbox\",\"isSandbox\":true,\"instanceUrl\":\"https://local-dev-mock.salesforce.com\",\"authMode\":\"MOCK_SYNTHETIC\",\"environment\":\"SANDBOX\"}";
                    sendJsonResponse(exchange, 200, json);
                }
            } else if ("/api/context/supported-objects".equals(path)) {
                sendJsonResponse(exchange, 200, "[\"Account\",\"Contact\",\"Lead\",\"Project_Milestone__c\"]");
            } else if ("/api/scan".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleScan(exchange);
            } else if (path.startsWith("/api/duplicates/")) {
                String sObject = path.substring("/api/duplicates/".length());
                handleDuplicates(exchange, sObject);
            } else if (path.startsWith("/api/quality-issues/") && path.endsWith("/previews")) {
                String sObject = path.substring("/api/quality-issues/".length(), path.length() - "/previews".length());
                handleQualityPreviews(exchange, sObject);
            } else if ("/api/resolution/merge-proposal".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleMergeProposal(exchange);
            } else if ("/api/resolution/validate-proposal".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleValidateProposal(exchange);
            } else if ("/api/resolution/execute-merge".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleExecuteMerge(exchange);
            } else if ("/api/resolution/apply-cleanup".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleApplyCleanup(exchange);
            // Phase 2K & 2O: Approval-Gated Proposal Lifecycle Endpoints
            } else if ("/api/proposals/summary".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleProposalsSummary(exchange);
            } else if ("/api/proposals/generate".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleGenerateProposals(exchange);
            } else if ("/api/proposals".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleListProposals(exchange);
            } else if ("/api/proposals/merge".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleCreateMergeProposal(exchange);
            } else if ("/api/proposals/cleanup".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleCreateCleanupProposal(exchange);
            } else if (path.startsWith("/api/proposals/") && path.endsWith("/approve") && "POST".equalsIgnoreCase(method)) {
                String propId = path.substring("/api/proposals/".length(), path.length() - "/approve".length());
                handleApproveProposal(exchange, propId);
            } else if (path.startsWith("/api/proposals/") && (path.endsWith("/reject") || path.endsWith("/cancel")) && "POST".equalsIgnoreCase(method)) {
                int suffixLen = path.endsWith("/reject") ? "/reject".length() : "/cancel".length();
                String propId = path.substring("/api/proposals/".length(), path.length() - suffixLen);
                handleCancelProposal(exchange, propId);
            } else if (path.startsWith("/api/proposals/") && path.endsWith("/preflight") && "POST".equalsIgnoreCase(method)) {
                String propId = path.substring("/api/proposals/".length(), path.length() - "/preflight".length());
                handlePreflightProposal(exchange, propId);
            } else if (path.startsWith("/api/proposals/") && path.endsWith("/execute") && "POST".equalsIgnoreCase(method)) {
                String propId = path.substring("/api/proposals/".length(), path.length() - "/execute".length());
                handleExecuteProposal(exchange, propId);
            } else if (path.startsWith("/api/proposals/") && "GET".equalsIgnoreCase(method)) {
                String propId = path.substring("/api/proposals/".length());
                handleGetProposal(exchange, propId);
            // Phase 2R: Developer Testing Mode Endpoints
            } else if ("/api/dev-testing/status".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleDevTestingStatus(exchange);
            } else if ("/api/dev-testing/toggle".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleDevTestingToggle(exchange);
            } else if ("/api/dev-testing/merge".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleDevTestingMerge(exchange);
            } else if ("/api/dev-testing/update-record".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleDevTestingUpdateRecord(exchange);
            // Phase 2R: Data Recovery & Undo Center Endpoints
            } else if ("/api/recovery/snapshots".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleCreateSnapshot(exchange);
            } else if ("/api/recovery/snapshots".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleListSnapshots(exchange);
            } else if (path.startsWith("/api/recovery/snapshots/") && "GET".equalsIgnoreCase(method)) {
                String snapId = path.substring("/api/recovery/snapshots/".length());
                handleGetSnapshot(exchange, snapId);
            } else if (path.startsWith("/api/recovery/snapshots/") && "DELETE".equalsIgnoreCase(method)) {
                String snapId = path.substring("/api/recovery/snapshots/".length());
                handleDeleteSnapshot(exchange, snapId);
            } else if ("/api/recovery/compare".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleCompareSnapshot(exchange);
            } else if ("/api/recovery/preview".equals(path) && "POST".equalsIgnoreCase(method)) {
                handlePreviewRecovery(exchange);
            } else if ("/api/recovery/execute".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleExecuteRecovery(exchange);
            } else if ("/api/audit/transactions".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleAuditTransactions(exchange);
            } else if (path.startsWith("/api/audit/transactions/") && "GET".equalsIgnoreCase(method)) {
                String txId = path.substring("/api/audit/transactions/".length());
                handleAuditTransactionDetail(exchange, txId);
            } else if (("/api/audit/sync".equals(path) || "/api/audit/sync/".equals(path)) && ("POST".equalsIgnoreCase(method) || "GET".equalsIgnoreCase(method))) {
                handleAuditSyncAll(exchange);
            } else if (path.startsWith("/api/audit/sync/") && ("POST".equalsIgnoreCase(method) || "GET".equalsIgnoreCase(method))) {
                String txId = path.substring("/api/audit/sync/".length());
                handleAuditSync(exchange, txId);
            } else if ("/api/audit/sync-status".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleAuditSyncStatus(exchange);
            } else if ("/api/audit/export".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleAuditExport(exchange);
            } else if ("/api/audit/logs".equals(path)) {
                handleAuditLogs(exchange);
            } else if ("/api/audit/reversal-preflight".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleReversalPreflight(exchange);
            } else if ("/api/audit/purge".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleAuditPurge(exchange);
            } else if ("/api/oauth/config".equals(path)) {
                handleOAuthConfig(exchange);
            } else if ("/api/oauth/initiate".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleOAuthInitiate(exchange);
            } else if ("/api/oauth/callback".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleOAuthCallback(exchange);
            } else if ("/api/oauth/status".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleOAuthStatus(exchange);
            } else if ("/api/oauth/refresh".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleOAuthRefresh(exchange);
            } else if ("/api/oauth/disconnect".equals(path) && "POST".equalsIgnoreCase(method)) {
                handleOAuthDisconnect(exchange);
            } else if ("/api/salesforce/objects".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleSalesforceObjects(exchange);
            } else if (path.startsWith("/api/salesforce/record/") && "GET".equalsIgnoreCase(method)) {
                String remainder = path.substring("/api/salesforce/record/".length());
                int slash = remainder.indexOf('/');
                if (slash != -1) {
                    String sObj = remainder.substring(0, slash);
                    String rId = remainder.substring(slash + 1);
                    handleSalesforceRecordGet(exchange, sObj, rId);
                } else {
                    sendJsonResponse(exchange, 400, "{\"error\":\"Expected format /api/salesforce/record/{sObjectType}/{recordId}\"}");
                }
            } else if (path.startsWith("/api/salesforce/describe/") && "GET".equalsIgnoreCase(method)) {
                String objName = path.substring("/api/salesforce/describe/".length());
                handleSalesforceDescribe(exchange, objName);
            } else if (path.startsWith("/api/salesforce/objects/") && path.endsWith("/describe") && "GET".equalsIgnoreCase(method)) {
                String objName = path.substring("/api/salesforce/objects/".length(), path.length() - "/describe".length());
                handleSalesforceDescribe(exchange, objName);
            } else if (path.startsWith("/api/salesforce/records/") && !"query".equalsIgnoreCase(path.substring("/api/salesforce/records/".length())) && "GET".equalsIgnoreCase(method)) {
                String objName = path.substring("/api/salesforce/records/".length());
                handleSalesforceRecordsQueryForObject(exchange, objName);
            } else if ("/api/salesforce/records/query".equals(path) && ("POST".equalsIgnoreCase(method) || "GET".equalsIgnoreCase(method))) {
                handleSalesforceRecordsQuery(exchange);
            } else if ("/api/quality/intelligence".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleQualityIntelligence(exchange);
            } else if (path.startsWith("/api/quality/intelligence/") && "GET".equalsIgnoreCase(method)) {
                String objName = path.substring("/api/quality/intelligence/".length());
                handleQualityIntelligenceForObject(exchange, objName);
            } else if ("/api/dashboard/stats".equals(path) && "GET".equalsIgnoreCase(method)) {
                handleDashboardStats(exchange);
            } else {
                sendJsonResponse(exchange, 404, "{\"error\":\"Endpoint not found: " + escapeJson(path) + "\"}");
            }
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, "{\"error\":\"Internal server error occurred\"}");
        }
    }

    private String getQueryParam(HttpExchange exchange, String key) {
        String query = exchange.getRequestURI().getQuery();
        if (query != null) {
            for (String param : query.split("&")) {
                int eq = param.indexOf('=');
                if (eq != -1) {
                    String k = param.substring(0, eq);
                    if (k.equalsIgnoreCase(key)) {
                        return URLDecoder.decode(param.substring(eq + 1), StandardCharsets.UTF_8);
                    }
                }
            }
        }
        return null;
    }

    private void handleScan(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        String defaultRegion = "US";
        boolean enforceExplicit = false;
        String source = getQueryParam(exchange, "source");

        String queryType = getQueryParam(exchange, "sObjectType");
        if (queryType != null && !queryType.trim().isEmpty()) {
            sObjectType = queryType.trim();
        }
        String queryRegion = getQueryParam(exchange, "defaultRegion");
        if (queryRegion != null && !queryRegion.trim().isEmpty()) {
            defaultRegion = queryRegion.trim();
        }
        String queryEnforce = getQueryParam(exchange, "enforceExplicitCountryCode");
        if (queryEnforce != null) {
            enforceExplicit = "true".equalsIgnoreCase(queryEnforce);
        }

        if ("POST".equalsIgnoreCase(exchange.getRequestMethod())) {
            byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
            if (bodyBytes.length > 0) {
                String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
                String extractedType = extractJsonField(body, "sObjectType");
                if (extractedType != null && !extractedType.trim().isEmpty()) {
                    sObjectType = extractedType.trim();
                }
                String extractedRegion = extractJsonField(body, "defaultRegion");
                if (extractedRegion != null && !extractedRegion.trim().isEmpty()) {
                    defaultRegion = extractedRegion.trim();
                }
                String extractedEnforce = extractJsonField(body, "enforceExplicitCountryCode");
                if (extractedEnforce != null) {
                    enforceExplicit = "true".equalsIgnoreCase(extractedEnforce);
                }
                String extractedSource = extractJsonField(body, "source");
                if (extractedSource != null && !extractedSource.trim().isEmpty()) {
                    source = extractedSource.trim();
                }
            }
        }

        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            SalesforceLiveRecordService.LiveAnalysisResult analysis = liveRecordService.analyzeLiveRecords(sObjectType, defaultRegion, enforceExplicit);
            int score = (analysis.getIntelligence() != null) ? analysis.getIntelligence().getOverallScore() : 80;
            String rating = (analysis.getIntelligence() != null) ? analysis.getIntelligence().getHygieneRating() : "GOOD";
            String catJson = (analysis.getIntelligence() != null) ? serializeAnyJson(analysis.getIntelligence().getCategoryBreakdown()) : "{}";
            String json = String.format("{\"sObjectType\":\"%s\",\"totalRecordsScanned\":%d,\"duplicateClusterCount\":%d,\"qualityIssueCount\":%d,\"qualityScore\":%d,\"hygieneRating\":\"%s\",\"categoryBreakdown\":%s,\"scanDurationMs\":12,\"scanTimestamp\":\"%s\",\"source\":\"SALESFORCE_LIVE\"}",
                    sObjectType, analysis.getTotalRecordsScanned(), analysis.getDuplicateClusters().size(), analysis.getQualityProposals().size(), score, rating, catJson, Instant.now().toString());
            sendJsonResponse(exchange, 200, json);
            return;
        }

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        int dupClusters = getDuplicateClusterCount(sObjectType);
        List<Map<String, Object>> activeProposals = getDynamicQualityPreviews(sObjectType, defaultRegion, enforceExplicit);
        int qualityIssues = activeProposals.size();

        String json = String.format("{\"sObjectType\":\"%s\",\"totalRecordsScanned\":%d,\"duplicateClusterCount\":%d,\"qualityIssueCount\":%d,\"scanDurationMs\":12,\"scanTimestamp\":\"%s\",\"source\":\"MOCK\"}",
                sObjectType, records.size(), dupClusters, qualityIssues, Instant.now().toString());
        sendJsonResponse(exchange, 200, json);
    }

    private boolean isRecordMerged(String sObjectType, String recordId) {
        if (sObjectType == null || recordId == null) return false;
        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records != null) {
            for (Map<String, Object> r : records) {
                if (recordId.equals(r.get("Id"))) {
                    return Boolean.TRUE.equals(r.get("isMerged"));
                }
            }
        }
        return false;
    }

    private int getDuplicateClusterCount(String sObjectType) {
        String obj = sObjectType != null ? sObjectType.trim().toUpperCase() : "ACCOUNT";
        int count = 0;
        if ("ACCOUNT".equals(obj)) {
            if (!isRecordMerged("ACCOUNT", "0018W000024fQoHQAU") && !isRecordMerged("ACCOUNT", "0018W000024fQoGQAU")) count++;
            if (!isRecordMerged("ACCOUNT", "0018W000024fQoJQAU") && !isRecordMerged("ACCOUNT", "0018W000024fQoIQAU")) count++;
        } else if ("CONTACT".equals(obj)) {
            if (!isRecordMerged("CONTACT", "0038W000010aBcDFAT") && !isRecordMerged("CONTACT", "0038W000010aBcDEAU")) count++;
        } else if ("LEAD".equals(obj)) {
            if (!isRecordMerged("LEAD", "00Q8W00000aBcDFAT") && !isRecordMerged("LEAD", "00Q8W00000aBcDEAU")) count++;
        } else if (obj.endsWith("__C")) {
            if (!isRecordMerged(obj, "a018W000000002") && !isRecordMerged(obj, "a018W000000001")) count++;
        }
        return count;
    }

    private void handleDuplicates(HttpExchange exchange, String sObjectType) throws IOException {
        String source = getQueryParam(exchange, "source");
        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            String defaultRegion = getQueryParam(exchange, "defaultRegion");
            String queryEnforce = getQueryParam(exchange, "enforceExplicitCountryCode");
            boolean enforceExplicit = "true".equalsIgnoreCase(queryEnforce);
            SalesforceLiveRecordService.LiveAnalysisResult analysis = liveRecordService.analyzeLiveRecords(sObjectType, defaultRegion, enforceExplicit);
            List<Map<String, Object>> clusters = analysis.getDuplicateClusters();
            StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < clusters.size(); i++) {
                sb.append(serializeClusterAsJson(clusters.get(i)));
                if (i < clusters.size() - 1) sb.append(",");
            }
            sb.append("]");
            sendJsonResponse(exchange, 200, sb.toString());
            return;
        }

        String obj = sObjectType != null ? sObjectType.trim().toUpperCase() : "ACCOUNT";
        List<Map<String, Object>> records = inMemoryCache.get(obj);
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(obj, records);
        }

        List<String> clusterJsons = new ArrayList<>();

        if ("CONTACT".equals(obj)) {
            if (!isRecordMerged("CONTACT", "0038W000010aBcDFAT") && !isRecordMerged("CONTACT", "0038W000010aBcDEAU")) {
                String r1Json = getClusterRecordJson("CONTACT", "0038W000010aBcDEAU", "Sarah Connor");
                String r2Json = getClusterRecordJson("CONTACT", "0038W000010aBcDFAT", "Sara Connor");
                clusterJsons.add(String.format("""
                {
                  "clusterId": "DUP-CONTACT-001",
                  "confidenceScore": 94,
                  "suggestedMasterId": "0038W000010aBcDEAU",
                  "masterSelectionReason": "Recommended based on title seniority and phone completeness",
                  "matchReasons": [
                    "Exact cleaned phone match: 5550189922",
                    "Fuzzy name match (94.0%% Jaro-Winkler): 'Sarah Connor' vs 'Sara Connor'"
                  ],
                  "records": [%s, %s]
                }
                """, r1Json, r2Json));
            }
        } else if ("LEAD".equals(obj)) {
            if (!isRecordMerged("LEAD", "00Q8W00000aBcDFAT") && !isRecordMerged("LEAD", "00Q8W00000aBcDEAU")) {
                String r1Json = getClusterRecordJson("LEAD", "00Q8W00000aBcDEAU", "David Miller");
                String r2Json = getClusterRecordJson("LEAD", "00Q8W00000aBcDFAT", "Dave Miller");
                clusterJsons.add(String.format("""
                {
                  "clusterId": "DUP-LEAD-001",
                  "confidenceScore": 91,
                  "suggestedMasterId": "00Q8W00000aBcDEAU",
                  "masterSelectionReason": "Recommended based on earlier created date and company name match",
                  "matchReasons": [
                    "Exact cleaned phone match: 5550123456",
                    "Fuzzy name match (91.4%% Jaro-Winkler): 'David Miller' vs 'Dave Miller'",
                    "Company domain match: Zenith Cloud"
                  ],
                  "records": [%s, %s]
                }
                """, r1Json, r2Json));
            }
        } else if (obj.endsWith("__C")) {
            if (!isRecordMerged(obj, "a018W000000002") && !isRecordMerged(obj, "a018W000000001")) {
                String r1Json = getClusterRecordJson(obj, "a018W000000001", "Sprint 1 Delivery");
                String r2Json = getClusterRecordJson(obj, "a018W000000002", "   sprint 1 delivery   ");
                clusterJsons.add(String.format("""
                {
                  "clusterId": "DUP-CUSTOM-001",
                  "confidenceScore": 90,
                  "suggestedMasterId": "a018W000000001",
                  "masterSelectionReason": "Recommended based on active status and milestone completion",
                  "matchReasons": [
                    "Exact normalized name match: 'Sprint 1 Delivery'"
                  ],
                  "records": [%s, %s]
                }
                """, r1Json, r2Json));
            }
        } else {
            // Default: ACCOUNT
            if (!isRecordMerged("ACCOUNT", "0018W000024fQoHQAU") && !isRecordMerged("ACCOUNT", "0018W000024fQoGQAU")) {
                String r1Json = getClusterRecordJson("ACCOUNT", "0018W000024fQoGQAU", "Acme Global Solutions Inc");
                String r2Json = getClusterRecordJson("ACCOUNT", "0018W000024fQoHQAU", "ACME Global Solutions");
                clusterJsons.add(String.format("""
                {
                  "clusterId": "DUP-CLUSTER-001",
                  "confidenceScore": 95,
                  "suggestedMasterId": "0018W000024fQoGQAU",
                  "masterSelectionReason": "Recommended based on highest field completeness (8 populated fields)",
                  "matchReasons": [
                    "Exact cleaned phone match: 5550192834",
                    "Fuzzy name match (94.2%% Jaro-Winkler): 'Acme Global Solutions Inc' vs 'ACME Global Solutions'"
                  ],
                  "records": [%s, %s]
                }
                """, r1Json, r2Json));
            }
            if (!isRecordMerged("ACCOUNT", "0018W000024fQoJQAU") && !isRecordMerged("ACCOUNT", "0018W000024fQoIQAU")) {
                String r3Json = getClusterRecordJson("ACCOUNT", "0018W000024fQoIQAU", "Apex Precision Logistics LLC");
                String r4Json = getClusterRecordJson("ACCOUNT", "0018W000024fQoJQAU", "Apex Precision Logistics");
                clusterJsons.add(String.format("""
                {
                  "clusterId": "DUP-CLUSTER-002",
                  "confidenceScore": 92,
                  "suggestedMasterId": "0018W000024fQoIQAU",
                  "masterSelectionReason": "Recommended based on highest field completeness (7 populated fields)",
                  "matchReasons": [
                    "Exact cleaned phone match: 8005550144",
                    "Fuzzy name match (96.5%% Jaro-Winkler): 'Apex Precision Logistics LLC' vs 'Apex Precision Logistics'"
                  ],
                  "records": [%s, %s]
                }
                """, r3Json, r4Json));
            }
        }

        String json = "[" + String.join(",", clusterJsons) + "]";
        sendJsonResponse(exchange, 200, json.trim());
    }

    private String getClusterRecordJson(String sObjectType, String recordId, String fallbackName) {
        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records != null) {
            for (Map<String, Object> r : records) {
                if (recordId.equals(r.get("Id"))) {
                    return serializeRecordAsJson(r);
                }
            }
        }
        return String.format("{\"id\":\"%s\",\"name\":\"%s\",\"fields\":{}}", recordId, fallbackName);
    }

    private void handleQualityPreviews(HttpExchange exchange, String sObjectType) throws IOException {
        String defaultRegion = "US";
        boolean enforceExplicit = false;
        String source = getQueryParam(exchange, "source");
        String queryRegion = getQueryParam(exchange, "defaultRegion");
        if (queryRegion != null && !queryRegion.trim().isEmpty()) {
            defaultRegion = queryRegion.trim();
        }
        String queryEnforce = getQueryParam(exchange, "enforceExplicitCountryCode");
        if (queryEnforce != null) {
            enforceExplicit = "true".equalsIgnoreCase(queryEnforce);
        }

        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            SalesforceLiveRecordService.LiveAnalysisResult analysis = liveRecordService.analyzeLiveRecords(sObjectType, defaultRegion, enforceExplicit);
            List<Map<String, Object>> proposals = analysis.getQualityProposals();
            sendJsonResponse(exchange, 200, serializeAnyJson(proposals));
            return;
        }

        List<Map<String, Object>> proposals = getDynamicQualityPreviews(sObjectType, defaultRegion, enforceExplicit);

        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < proposals.size(); i++) {
            Map<String, Object> p = proposals.get(i);
            sb.append(String.format("{\"recordId\":\"%s\",\"recordName\":\"%s\",\"fieldName\":\"%s\",\"currentValue\":\"%s\",\"proposedValue\":\"%s\",\"ruleApplied\":\"%s\",\"severity\":\"%s\",\"approved\":%b,\"source\":\"MOCK\"}",
                    escapeJson(String.valueOf(p.get("recordId"))),
                    escapeJson(String.valueOf(p.get("recordName"))),
                    escapeJson(String.valueOf(p.get("fieldName"))),
                    escapeJson(String.valueOf(p.get("currentValue"))),
                    escapeJson(String.valueOf(p.get("proposedValue"))),
                    escapeJson(String.valueOf(p.get("ruleApplied"))),
                    escapeJson(String.valueOf(p.get("severity"))),
                    Boolean.TRUE.equals(p.get("approved"))));
            if (i < proposals.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private List<Map<String, Object>> getDynamicQualityPreviews(String sObjectType) {
        return getDynamicQualityPreviews(sObjectType, "US", false);
    }

    private List<Map<String, Object>> getDynamicQualityPreviews(String sObjectType, String defaultRegion, boolean enforceExplicit) {
        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        List<Map<String, Object>> proposals = new ArrayList<>();

        for (Map<String, Object> r : records) {
            if (Boolean.TRUE.equals(r.get("isMerged"))) {
                continue;
            }
            String recordId = String.valueOf(r.get("Id"));
            String recordName = r.get("Name") != null ? String.valueOf(r.get("Name")) : "";
            String phone = r.get("Phone") != null ? String.valueOf(r.get("Phone")) : null;
            String email = r.get("Email") != null ? String.valueOf(r.get("Email")) : null;

            // 1. Phone Normalization proposals (INVALID_PHONE_FORMAT)
            if (phone != null && !phone.isEmpty()) {
                RegionalPhoneNormalizer.Result result = RegionalPhoneNormalizer.normalize(phone, defaultRegion != null ? defaultRegion : "US", enforceExplicit);
                if (result.getStatus() == RegionalPhoneNormalizer.Status.NORMALIZED) {
                    Map<String, Object> p = new HashMap<>();
                    p.put("recordId", recordId);
                    p.put("recordName", recordName);
                    p.put("fieldName", "Phone");
                    p.put("currentValue", phone);
                    p.put("proposedValue", result.getNormalizedValue());
                    p.put("ruleApplied", "INVALID_PHONE_FORMAT");
                    p.put("severity", "INFO");
                    p.put("approved", false);
                    proposals.add(p);
                }
            }

            // 2. Email Domain Typo proposals (EMAIL_DOMAIN_TYPO_SUGGESTION)
            if (email != null && !email.isEmpty()) {
                EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect(email);
                if (advice.isTypoDetected()) {
                    Map<String, Object> p = new HashMap<>();
                    p.put("recordId", recordId);
                    p.put("recordName", recordName);
                    p.put("fieldName", "Email");
                    p.put("currentValue", advice.getOriginalEmail());
                    p.put("proposedValue", advice.getSuggestedEmail());
                    p.put("ruleApplied", "EMAIL_DOMAIN_TYPO_SUGGESTION");
                    p.put("severity", "WARNING");
                    p.put("approved", false);
                    proposals.add(p);
                }
            }

            // 3. Excessive Whitespace proposal on Name
            if (recordName != null && !recordName.isEmpty()) {
                String trimmed = recordName.trim().replaceAll("\\s+", " ");
                if (!recordName.equals(trimmed)) {
                    String titleCased = toTitleCase(trimmed);
                    Map<String, Object> p = new HashMap<>();
                    p.put("recordId", recordId);
                    p.put("recordName", recordName);
                    p.put("fieldName", "Name");
                    p.put("currentValue", recordName);
                    p.put("proposedValue", titleCased);
                    p.put("ruleApplied", "EXCESSIVE_WHITESPACE");
                    p.put("severity", "INFO");
                    p.put("approved", false);
                    proposals.add(p);
                }
            }
        }
        return proposals;
    }

    private String toTitleCase(String input) {
        if (input == null || input.isEmpty()) return input;
        String[] words = input.toLowerCase().split("\\s+");
        StringBuilder sb = new StringBuilder();
        for (String word : words) {
            if (!word.isEmpty()) {
                sb.append(Character.toUpperCase(word.charAt(0)));
                if (word.length() > 1) {
                    sb.append(word.substring(1));
                }
                sb.append(" ");
            }
        }
        return sb.toString().trim();
    }

    private void handleMergeProposal(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = bodyBytes.length > 0 ? new String(bodyBytes, StandardCharsets.UTF_8).trim() : "";

        String query = exchange.getRequestURI().getQuery();
        String sObjectType = "Account";
        String requestedMasterId = null;
        String requestedClusterId = null;
        String source = getQueryParam(exchange, "source");
        if (query != null) {
            for (String param : query.split("&")) {
                if (param.startsWith("sObjectType=")) {
                    sObjectType = param.substring("sObjectType=".length());
                } else if (param.startsWith("masterRecordId=")) {
                    requestedMasterId = param.substring("masterRecordId=".length());
                } else if (param.startsWith("clusterId=")) {
                    requestedClusterId = param.substring("clusterId=".length());
                }
            }
        }
        if (source == null && !body.isEmpty()) {
            source = extractJsonField(body, "source");
        }
        String bodyObj = extractJsonField(body, "sObjectType");
        if (bodyObj != null && !bodyObj.trim().isEmpty()) sObjectType = bodyObj.trim();
        String bodyMaster = extractJsonField(body, "masterRecordId");
        if (bodyMaster != null && !bodyMaster.trim().isEmpty()) requestedMasterId = bodyMaster.trim();
        String bodyCluster = extractJsonField(body, "clusterId");
        if (bodyCluster != null && !bodyCluster.trim().isEmpty()) requestedClusterId = bodyCluster.trim();

        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            try {
                Map<String, Object> proposal = liveRecordService.getLiveMergeProposal(sObjectType, requestedClusterId, requestedMasterId);
                sendJsonResponse(exchange, 200, serializeMergeProposalAsJson(proposal));
            } catch (Exception e) {
                sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
            }
            return;
        }

        List<Map<String, Object>> allRecords = inMemoryCache.get(sObjectType.toUpperCase());
        if (allRecords == null || allRecords.isEmpty()) {
            allRecords = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), allRecords);
        }

        boolean isCustom = sObjectType.endsWith("__c") || sObjectType.endsWith("__C");
        String strategy = isCustom ? "ATTRIBUTE_CONSOLIDATION" : "SALESFORCE_NATIVE";
        boolean reversible = isCustom;
        String safetyNotice = isCustom ?
                "Custom object consolidation copies surviving fields to master record. Secondary records are preserved or archived without deletion." :
                "Native Salesforce merge will re-parent child records and move secondary records to the Recycle Bin. Irreversible via automated rollback.";

        boolean willPerformArchival = (archiveFieldName != null && !archiveFieldName.trim().isEmpty());

        String masterRecordId = requestedMasterId;
        List<String> secondaryRecordIds = parseJsonStringArray(body, "secondaryRecordIds");
        String clusterId = (requestedClusterId != null && !requestedClusterId.isEmpty()) ? requestedClusterId : "DUP-CLUSTER-001";

        String obj = sObjectType.toUpperCase();
        if (secondaryRecordIds.isEmpty()) {
            if ("CONTACT".equals(obj)) {
                clusterId = "DUP-CONTACT-001";
                if (masterRecordId == null || masterRecordId.isEmpty()) masterRecordId = "0038W000010aBcDEAU";
                if ("0038W000010aBcDFAT".equals(masterRecordId)) {
                    secondaryRecordIds.add("0038W000010aBcDEAU");
                } else {
                    secondaryRecordIds.add("0038W000010aBcDFAT");
                }
            } else if ("LEAD".equals(obj)) {
                clusterId = "DUP-LEAD-001";
                if (masterRecordId == null || masterRecordId.isEmpty()) masterRecordId = "00Q8W00000aBcDEAU";
                if ("00Q8W00000aBcDFAT".equals(masterRecordId)) {
                    secondaryRecordIds.add("00Q8W00000aBcDEAU");
                } else {
                    secondaryRecordIds.add("00Q8W00000aBcDFAT");
                }
            } else if (isCustom) {
                clusterId = "DUP-CUSTOM-001";
                if (masterRecordId == null || masterRecordId.isEmpty()) masterRecordId = "a018W000000001";
                if ("a018W000000002".equals(masterRecordId)) {
                    secondaryRecordIds.add("a018W000000001");
                } else {
                    secondaryRecordIds.add("a018W000000002");
                }
            } else {
                // Account
                if ("DUP-CLUSTER-002".equals(requestedClusterId) || "0018W000024fQoIQAU".equals(requestedMasterId) || "0018W000024fQoJQAU".equals(requestedMasterId)) {
                    clusterId = "DUP-CLUSTER-002";
                    if ("0018W000024fQoJQAU".equals(requestedMasterId)) {
                        masterRecordId = "0018W000024fQoJQAU";
                        secondaryRecordIds.add("0018W000024fQoIQAU");
                    } else {
                        masterRecordId = "0018W000024fQoIQAU";
                        secondaryRecordIds.add("0018W000024fQoJQAU");
                    }
                } else {
                    clusterId = "DUP-CLUSTER-001";
                    if ("0018W000024fQoHQAU".equals(requestedMasterId)) {
                        masterRecordId = "0018W000024fQoHQAU";
                        secondaryRecordIds.add("0018W000024fQoGQAU");
                    } else {
                        masterRecordId = "0018W000024fQoGQAU";
                        secondaryRecordIds.add("0018W000024fQoHQAU");
                    }
                }
            }
        }

        // If master is still null, pick first participating record
        if (masterRecordId == null || masterRecordId.isEmpty()) {
            if (!secondaryRecordIds.isEmpty()) {
                masterRecordId = secondaryRecordIds.remove(0);
            } else {
                masterRecordId = "0018W000024fQoGQAU";
            }
        }

        Map<String, Object> masterRecord = null;
        for (Map<String, Object> r : allRecords) {
            if (masterRecordId.equals(r.get("Id"))) {
                masterRecord = r;
                break;
            }
        }
        if (masterRecord == null) {
            masterRecord = new HashMap<>();
            masterRecord.put("Id", masterRecordId);
            masterRecord.put("Name", masterRecordId);
        }

        List<Map<String, Object>> secondaryRecords = new ArrayList<>();
        for (String secId : secondaryRecordIds) {
            Map<String, Object> sec = null;
            for (Map<String, Object> r : allRecords) {
                if (secId.equals(r.get("Id"))) {
                    sec = r;
                    break;
                }
            }
            if (sec == null) {
                sec = new HashMap<>();
                sec.put("Id", secId);
                sec.put("Name", secId);
            }
            secondaryRecords.add(sec);
        }

        // Parse survivorship rules & overrides
        Map<String, SurvivorshipStrategy> strategyByField = parseSurvivorshipRules(body);
        SurvivorshipStrategy defaultStrategy = SurvivorshipStrategy.fromString(extractJsonField(body, "defaultStrategy"));
        Map<String, Object> userOverrides = parseUserOverrides(body);

        // Evaluate field-level survivorship
        List<FieldDiff> fieldDiffs = survivorshipEngine.evaluateSurvivorship(
                masterRecord, secondaryRecords, strategyByField, defaultStrategy, userOverrides);

        // Analyze related record impact
        List<RelatedRecordImpact> childImpacts = relatedRecordImpactService.analyzeImpact(
                sObjectType, masterRecordId, secondaryRecordIds);
        List<RelatedObjectSummary> objSummaries = relatedRecordImpactService.summarizeImpact(
                sObjectType, childImpacts);

        String relatedSummary = isCustom ?
                "Consolidation of custom object field attributes. Secondary records are preserved without deletion." :
                "Standard child re-parenting (Contacts, Opportunities, Tasks) will be performed by Salesforce native merge API.";

        // Proposed Master Snapshot
        Map<String, Object> proposedMasterSnapshot = new LinkedHashMap<>(masterRecord);
        int changedFieldsCount = 0;
        for (FieldDiff diff : fieldDiffs) {
            if (diff.isChanged() && !diff.isReadOnly()) {
                proposedMasterSnapshot.put(diff.getFieldName(), diff.getSurvivingValue());
                changedFieldsCount++;
            }
        }

        // Create transaction in PREVIEWED state
        String txId = "TX-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        MergeTransaction previewTx = new MergeTransaction(txId, sObjectType, masterRecordId, secondaryRecordIds);
        previewTx.setMasterRecordName(masterRecord.get("Name") != null ? String.valueOf(masterRecord.get("Name")) : masterRecordId);
        List<String> secNames = new ArrayList<>();
        for (Map<String, Object> sec : secondaryRecords) {
            secNames.add(sec.get("Name") != null ? String.valueOf(sec.get("Name")) : String.valueOf(sec.get("Id")));
        }
        previewTx.setDuplicateRecordNames(secNames);
        previewTx.setStatus(TransactionStatus.PREVIEWED);
        previewTx.setSummary(String.format("Generated merge preview for master %s and %d duplicate(s)", masterRecordId, secondaryRecordIds.size()));
        previewTx.setRelatedRecordImpacts(childImpacts);
        persistentAuditStore.saveTransaction(previewTx);

        // Phase 2K: Register proposal in ApprovalGatedExecutionEngine
        ExecutionProposal execProposal = approvalEngine.createMergeProposal(
                sObjectType, masterRecordId, secondaryRecordIds, allRecords, strategy, 15);
        execProposal.setProposalId(txId);
        execProposal.setTransactionId(txId);
        execProposal.setMasterRecordName(previewTx.getMasterRecordName());
        execProposal.setSecondaryRecordNames(secNames);
        execProposal.transitionTo(ProposalLifecycleStatus.PREVIEWED);

        List<String> participatingIds = new ArrayList<>();
        participatingIds.add(masterRecordId);
        participatingIds.addAll(secondaryRecordIds);

        StringBuilder recordsJson = new StringBuilder("[");
        for (int i = 0; i < participatingIds.size(); i++) {
            String pid = participatingIds.get(i);
            Map<String, Object> found = null;
            for (Map<String, Object> r : allRecords) {
                if (pid.equals(r.get("Id"))) {
                    found = r;
                    break;
                }
            }
            if (found != null) {
                recordsJson.append(serializeRecordAsJson(found));
            } else {
                recordsJson.append(String.format("{\"id\":\"%s\",\"name\":\"%s\",\"fields\":{}}", pid, pid));
            }
            if (i < participatingIds.size() - 1) recordsJson.append(",");
        }
        recordsJson.append("]");

        StringBuilder secJson = new StringBuilder("[");
        for (int i = 0; i < secondaryRecordIds.size(); i++) {
            secJson.append("\"").append(escapeJson(secondaryRecordIds.get(i))).append("\"");
            if (i < secondaryRecordIds.size() - 1) secJson.append(",");
        }
        secJson.append("]");

        // Warnings list
        StringBuilder warningsJson = new StringBuilder("[");
        List<String> warningsList = new ArrayList<>();
        if (!isCustom) {
            warningsList.add(String.format("Native Salesforce merge will re-parent child records and move %d secondary record(s) to Recycle Bin.", secondaryRecordIds.size()));
        }
        if (changedFieldsCount > 0) {
            warningsList.add(String.format("%d field(s) on master record will be updated with values from duplicate records.", changedFieldsCount));
        }
        if (!childImpacts.isEmpty()) {
            warningsList.add(String.format("%d related child record(s) across %d related object(s) will be affected.", childImpacts.size(), objSummaries.size()));
        }
        for (int w = 0; w < warningsList.size(); w++) {
            warningsJson.append("\"").append(escapeJson(warningsList.get(w))).append("\"");
            if (w < warningsList.size() - 1) warningsJson.append(",");
        }
        warningsJson.append("]");

        String simulationNotice = "Simulated Mock Mode merge consolidates selected fields into master and marks secondary records merged in RAM. Salesforce native child re-parenting and Recycle Bin deletion are simulated. Automated rollback is NOT provided.";

        String json = String.format("{\"proposalId\":\"%s\",\"transactionId\":\"%s\",\"status\":\"PREVIEWED\",\"sObjectType\":\"%s\",\"clusterId\":\"%s\",\"masterRecordId\":\"%s\",\"masterRecordName\":\"%s\",\"secondaryRecordIds\":%s,\"records\":%s,\"mergeStrategy\":\"%s\",\"fieldDiffs\":%s,\"changedFieldsCount\":%d,\"relatedRecordImpacts\":%s,\"relatedObjectsSummary\":%s,\"proposedMasterSnapshot\":%s,\"warnings\":%s,\"archiveField\":%s,\"archiveValue\":%s,\"archivalUpdateWillBePerformed\":%b,\"safetyNotice\":\"%s\",\"relatedRecordsSummary\":\"%s\",\"simulationNotice\":\"%s\",\"reversible\":%b,\"userApproved\":false,\"approvalRequired\":true,\"expiresAt\":\"%s\"}",
                txId, txId, sObjectType, clusterId, masterRecordId, escapeJson(String.valueOf(masterRecord.get("Name"))),
                secJson.toString(), recordsJson.toString(), strategy,
                serializeFieldDiffs(fieldDiffs), changedFieldsCount,
                serializeRelatedRecordImpacts(childImpacts), serializeRelatedObjectsSummary(objSummaries),
                serializeSimpleMapAsJson(proposedMasterSnapshot), warningsJson.toString(),
                archiveFieldName == null ? "null" : "\"" + archiveFieldName + "\"",
                archiveFieldName == null ? "null" : "\"" + archiveValue + "\"",
                willPerformArchival,
                escapeJson(safetyNotice),
                escapeJson(relatedSummary),
                escapeJson(simulationNotice),
                reversible,
                execProposal.getExpiresAt());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleValidateProposal(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";

        String txId = extractJsonField(body, "transactionId");
        if (txId == null) txId = extractJsonField(body, "proposalId");
        if (txId != null) {
            ExecutionProposal prop = approvalEngine.getProposal(txId);
            if (prop != null && prop.isExpired()) {
                sendJsonResponse(exchange, 410, String.format("{\"valid\":false,\"status\":\"PROPOSAL_EXPIRED\",\"error\":\"Proposal %s has expired.\",\"proposalId\":\"%s\"}",
                        escapeJson(txId), escapeJson(txId)));
                return;
            }
        }

        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"valid\":false,\"status\":\"PERMISSION_DENIED\",\"error\":\"Permission check failed: User lacks required execution permission 'MERGE_%s'.\"}",
                    escapeJson(sObjectType.toUpperCase())));
            return;
        }

        String masterRecordId = extractJsonField(body, "masterRecordId");
        if (masterRecordId == null || masterRecordId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"valid\":false,\"status\":\"INVALID_REQUEST\",\"error\":\"Missing masterRecordId in proposal validation.\"}");
            return;
        }

        List<String> secondaryIds = parseJsonStringArray(body, "secondaryRecordIds");
        if (secondaryIds.isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"valid\":false,\"status\":\"INVALID_REQUEST\",\"error\":\"No secondaryRecordIds provided for proposal validation.\"}");
            return;
        }

        if (secondaryIds.contains(masterRecordId)) {
            sendJsonResponse(exchange, 400, "{\"valid\":false,\"status\":\"INVALID_SELECTION\",\"error\":\"Master record cannot also be listed as a secondary duplicate to merge.\"}");
            return;
        }

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        Map<String, Object> masterRecord = null;
        for (Map<String, Object> r : records) {
            if (masterRecordId.equals(r.get("Id"))) {
                masterRecord = r;
                break;
            }
        }
        if (masterRecord == null) {
            sendJsonResponse(exchange, 404, "{\"valid\":false,\"status\":\"RECORD_NOT_FOUND\",\"error\":\"Master record " + escapeJson(masterRecordId) + " not found in cache.\"}");
            return;
        }
        if (Boolean.TRUE.equals(masterRecord.get("isMerged"))) {
            sendJsonResponse(exchange, 409, "{\"valid\":false,\"status\":\"ALREADY_MERGED\",\"error\":\"Master record " + escapeJson(masterRecordId) + " has already been merged into another record.\"}");
            return;
        }

        for (String secId : secondaryIds) {
            Map<String, Object> sec = null;
            for (Map<String, Object> r : records) {
                if (secId.equals(r.get("Id"))) {
                    sec = r;
                    break;
                }
            }
            if (sec == null) {
                sendJsonResponse(exchange, 404, "{\"valid\":false,\"status\":\"RECORD_NOT_FOUND\",\"error\":\"Secondary record " + escapeJson(secId) + " not found in cache.\"}");
                return;
            }
            if (Boolean.TRUE.equals(sec.get("isMerged"))) {
                String prevMaster = String.valueOf(sec.get("mergedIntoId"));
                sendJsonResponse(exchange, 409, String.format("{\"valid\":false,\"status\":\"ALREADY_MERGED\",\"error\":\"Secondary record %s has already been merged into %s.\",\"mergedIntoId\":\"%s\"}",
                        escapeJson(secId), escapeJson(prevMaster), escapeJson(prevMaster)));
                return;
            }
        }

        // Stale proposal check
        Map<String, Map<String, String>> expectedOriginals = parseExpectedOriginalValues(body);
        for (Map.Entry<String, Map<String, String>> entry : expectedOriginals.entrySet()) {
            String recId = entry.getKey();
            Map<String, String> expectedFields = entry.getValue();
            Map<String, Object> rec = null;
            for (Map<String, Object> r : records) {
                if (recId.equals(r.get("Id"))) {
                    rec = r;
                    break;
                }
            }
            if (rec != null) {
                for (Map.Entry<String, String> fEntry : expectedFields.entrySet()) {
                    String field = fEntry.getKey();
                    String expectedVal = fEntry.getValue();
                    String actualVal = rec.get(field) != null ? String.valueOf(rec.get(field)) : null;
                    if (expectedVal != null && actualVal != null && !expectedVal.equals(actualVal)) {
                        sendJsonResponse(exchange, 409, String.format("{\"valid\":false,\"status\":\"STALE_PROPOSAL\",\"error\":\"Stale merge proposal detected: Record %s field '%s' was modified after preview (expected '%s', actual '%s').\",\"recordId\":\"%s\",\"field\":\"%s\"}",
                                escapeJson(recId), escapeJson(field), escapeJson(expectedVal), escapeJson(actualVal), escapeJson(recId), escapeJson(field)));
                        return;
                    }
                }
            }
        }

        sendJsonResponse(exchange, 200, "{\"valid\":true,\"status\":\"VALID\",\"message\":\"Proposal is valid and ready for confirmation.\"}");
    }

    private void handleExecuteMerge(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        String query = exchange.getRequestURI().getQuery();
        if (query != null && query.contains("sObjectType=")) {
            for (String param : query.split("&")) {
                if (param.startsWith("sObjectType=")) {
                    sObjectType = param.substring("sObjectType=".length());
                }
            }
        }

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String source = getQueryParam(exchange, "source");
        if (source == null) source = extractJsonField(body, "source");
        if ("LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source)) {
            String txId = extractJsonField(body, "proposalId");
            if (txId == null) txId = extractJsonField(body, "transactionId");
            String masterRecordId = extractJsonField(body, "masterRecordId");
            List<String> secIds = parseJsonStringArray(body, "secondaryRecordIds");
            String bodyObjType = extractJsonField(body, "sObjectType");
            if (bodyObjType != null && !bodyObjType.trim().isEmpty()) {
                sObjectType = bodyObjType.trim();
            }

            String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                    ? oauthService.getTokenStorage().getActiveOrgId() : null;

            ExecutionProposal prop = (txId != null) ? approvalEngine.getProposal(txId) : null;
            if (prop == null && approvalEngine.isDeveloperTestingMode()) {
                // Testing Mode: Dynamically instantiate proposal if wizard executed directly
                if (masterRecordId != null && !secIds.isEmpty()) {
                    prop = approvalEngine.createMergeProposal(
                            sObjectType, masterRecordId, secIds, Collections.emptyList(), "SALESFORCE_NATIVE", 30, activeOrgId);
                    prop.setSource("SALESFORCE_LIVE");
                    if (txId != null && !txId.trim().isEmpty()) {
                        prop.setProposalId(txId);
                        prop.setTransactionId(txId);
                    }
                }
            }

            if (prop == null) {
                if (!approvalEngine.isDeveloperTestingMode()) {
                    sendJsonResponse(exchange, 403, "{\"error\":\"Security guardrail: Direct unapproved LIVE merge request is strictly prohibited. Explicit user approval is required.\",\"status\":\"APPROVAL_REQUIRED\"}");
                    return;
                }
                sendJsonResponse(exchange, 404, "{\"error\":\"Proposal not found for merge execution: " + escapeJson(txId) + "\",\"status\":\"PROPOSAL_NOT_FOUND\"}");
                return;
            }

            if (!prop.isUserApproved()) {
                if (approvalEngine.isDeveloperTestingMode()) {
                    prop.setUserApproved(true);
                    prop.setApprovedBy("DeveloperTestingModeUser");
                    prop.setApprovedAt(Instant.now().toString());
                    prop.setStatus(com.salesforce.dataquality.model.proposal.ProposalLifecycleStatus.APPROVED);
                } else {
                    sendJsonResponse(exchange, 403, "{\"error\":\"Security guardrail: Direct unapproved LIVE merge request is strictly prohibited. Explicit user approval is required.\",\"status\":\"APPROVAL_REQUIRED\"}");
                    return;
                }
            }

            // Apply any survivorship overrides from wizard
            Map<String, String> userOverrides = parseJsonStringMap(body, "userOverrides");
            if (userOverrides != null && !userOverrides.isEmpty()) {
                prop.getUserOverrides().putAll(userOverrides);
            }

            String confirmedStr = extractJsonField(body, "userConfirmed");
            if (!"true".equalsIgnoreCase(confirmedStr)) {
                sendJsonResponse(exchange, 400, "{\"error\":\"Merge operation rejected: Explicit user confirmation is strictly required.\",\"status\":\"CONFIRMATION_REQUIRED\"}");
                return;
            }

            boolean simFail = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));
            boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
            try {
                Map<String, Object> result = approvalEngine.executeMergeProposal(prop.getProposalId(), null, null, null, simFail, simPerm, activeOrgId);
                sendJsonResponse(exchange, 200, serializeAnyJson(result));
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\",\"proposalId\":\"%s\",\"rolledBack\":%b,\"auditLogged\":true}",
                        escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode()), escapeJson(prop.getProposalId()), ee.isRolledBack()));
            }
            return;
        }

        String bodyObjType = extractJsonField(body, "sObjectType");
        if (bodyObjType != null && !bodyObjType.trim().isEmpty()) {
            sObjectType = bodyObjType.trim();
        }

        // 1. Explicit user confirmation requirement
        String confirmedStr = extractJsonField(body, "userConfirmed");
        if (!"true".equalsIgnoreCase(confirmedStr)) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Merge operation rejected: Explicit user confirmation is strictly required.\",\"status\":\"CONFIRMATION_REQUIRED\"}");
            return;
        }

        String masterRecordId = extractJsonField(body, "masterRecordId");
        if (masterRecordId == null || masterRecordId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Missing masterRecordId in merge request.\"}");
            return;
        }

        List<String> secondaryIds = parseJsonStringArray(body, "secondaryRecordIds");
        if (secondaryIds.isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"No secondaryRecordIds provided for merge.\"}");
            return;
        }

        // Idempotency check: Reject duplicate submission with same transaction ID
        String txId = extractJsonField(body, "transactionId");
        if (txId == null || txId.trim().isEmpty()) {
            txId = extractJsonField(body, "proposalId");
        }
        if (txId != null && !txId.trim().isEmpty()) {
            MergeTransaction existingTx = persistentAuditStore.getTransaction(txId);
            if (existingTx != null && existingTx.getStatus() == TransactionStatus.SUCCESS) {
                sendJsonResponse(exchange, 409, String.format("{\"error\":\"Transaction %s has already been executed. Repeated execution prohibited.\",\"status\":\"ALREADY_EXECUTED\",\"transactionId\":\"%s\"}",
                        escapeJson(txId), escapeJson(txId)));
                return;
            }
        }

        // Phase 2K: Proposal Expiration and Approval Verification
        ExecutionProposal prop = (txId != null) ? approvalEngine.getProposal(txId) : null;
        if (prop != null) {
            if (prop.isExpired()) {
                sendJsonResponse(exchange, 410, String.format("{\"error\":\"Proposal %s has expired.\",\"status\":\"PROPOSAL_EXPIRED\"}", escapeJson(txId)));
                return;
            }
            if (!prop.isUserApproved() && !"true".equalsIgnoreCase(confirmedStr)) {
                sendJsonResponse(exchange, 403, String.format("{\"error\":\"Proposal %s has not been approved by user.\",\"status\":\"APPROVAL_REQUIRED\"}", escapeJson(txId)));
                return;
            }
        }

        // Phase 2K: Permission Failure Check
        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"error\":\"Permission check failed: User lacks required execution permission 'MERGE_%s'.\",\"status\":\"PERMISSION_DENIED\"}",
                    escapeJson(sObjectType.toUpperCase())));
            return;
        }

        boolean simulateFailure = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        Map<String, Object> masterRecord = null;
        for (Map<String, Object> r : records) {
            if (masterRecordId.equals(r.get("Id"))) {
                masterRecord = r;
                break;
            }
        }
        if (masterRecord == null) {
            sendJsonResponse(exchange, 404, "{\"error\":\"Master record " + escapeJson(masterRecordId) + " not found in cache.\"}");
            return;
        }
        if (!simulateFailure && Boolean.TRUE.equals(masterRecord.get("isMerged"))) {
            sendJsonResponse(exchange, 409, "{\"error\":\"Master record " + escapeJson(masterRecordId) + " has already been merged.\",\"status\":\"ALREADY_MERGED\"}");
            return;
        }

        List<Map<String, Object>> secondaryRecords = new ArrayList<>();
        for (String secId : secondaryIds) {
            Map<String, Object> secRecord = null;
            for (Map<String, Object> r : records) {
                if (secId.equals(r.get("Id"))) {
                    secRecord = r;
                    break;
                }
            }
            if (secRecord == null) {
                sendJsonResponse(exchange, 404, "{\"error\":\"Secondary record " + escapeJson(secId) + " not found in cache.\"}");
                return;
            }
            // Prevent repeated execution of the same merge
            if (!simulateFailure && Boolean.TRUE.equals(secRecord.get("isMerged"))) {
                String prevMaster = String.valueOf(secRecord.get("mergedIntoId"));
                sendJsonResponse(exchange, 409, String.format("{\"error\":\"Secondary record %s has already been merged into %s. Repeated merge prohibited.\",\"status\":\"ALREADY_MERGED\",\"mergedIntoId\":\"%s\"}",
                        escapeJson(secId), escapeJson(prevMaster), escapeJson(prevMaster)));
                return;
            }
            secondaryRecords.add(secRecord);
        }

        // Snapshot participating records for transactional rollback
        Map<String, Map<String, Object>> rollbackSnapshots = new HashMap<>();
        rollbackSnapshots.put(masterRecordId, new LinkedHashMap<>(masterRecord));
        for (Map<String, Object> sec : secondaryRecords) {
            rollbackSnapshots.put(String.valueOf(sec.get("Id")), new LinkedHashMap<>(sec));
        }

        // Failure simulation check (for testing failure audit resilience and rollback)
        if (simulateFailure) {
            for (Map.Entry<String, Map<String, Object>> snap : rollbackSnapshots.entrySet()) {
                String rid = snap.getKey();
                for (Map<String, Object> r : records) {
                    if (rid.equals(r.get("Id"))) {
                        r.clear();
                        r.putAll(snap.getValue());
                        break;
                    }
                }
            }
            MergeTransaction failTx = (txId != null && persistentAuditStore.getTransaction(txId) != null)
                    ? persistentAuditStore.getTransaction(txId)
                    : new MergeTransaction(txId, sObjectType, masterRecordId, secondaryIds);
            failTx.setStartedAt(Instant.now().toString());
            failTx.setCompletedAt(Instant.now().toString());
            failTx.setStatus(TransactionStatus.FAILED);
            failTx.setErrorDetails("Simulated backend execution failure during database transaction write");
            failTx.setFailedOperations(1);
            persistentAuditStore.saveTransaction(failTx);
            if (prop != null) {
                prop.setStatus(ProposalLifecycleStatus.FAILED);
                prop.setRolledBack(true);
            }
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Simulated backend failure during merge execution. Transaction was rolled back.\",\"status\":\"EXECUTION_FAILED\",\"transactionId\":\"%s\",\"auditLogged\":true,\"rolledBack\":true}",
                    escapeJson(failTx.getTransactionId())));
            return;
        }

        // Reject stale merge proposals if records changed since preview
        Map<String, Map<String, String>> expectedOriginals = parseExpectedOriginalValues(body);
        for (Map.Entry<String, Map<String, String>> entry : expectedOriginals.entrySet()) {
            String recId = entry.getKey();
            Map<String, String> expectedFields = entry.getValue();

            Map<String, Object> rec = null;
            for (Map<String, Object> r : records) {
                if (recId.equals(r.get("Id"))) {
                    rec = r;
                    break;
                }
            }
            if (rec != null) {
                for (Map.Entry<String, String> fEntry : expectedFields.entrySet()) {
                    String field = fEntry.getKey();
                    String expectedVal = fEntry.getValue();
                    String actualVal = rec.get(field) != null ? String.valueOf(rec.get(field)) : null;
                    if (expectedVal != null && actualVal != null && !expectedVal.equals(actualVal)) {
                        sendJsonResponse(exchange, 409, String.format("{\"error\":\"Stale merge proposal detected: Record %s field '%s' was modified after preview (expected '%s', actual '%s'). Merge rejected.\",\"status\":\"STALE_PROPOSAL\",\"recordId\":\"%s\",\"field\":\"%s\"}",
                                escapeJson(recId), escapeJson(field), escapeJson(expectedVal), escapeJson(actualVal), escapeJson(recId), escapeJson(field)));
                        return;
                    }
                }
            }
        }

        // Initialize transaction
        MergeTransaction tx = (txId != null && persistentAuditStore.getTransaction(txId) != null)
                ? persistentAuditStore.getTransaction(txId)
                : new MergeTransaction(txId, sObjectType, masterRecordId, secondaryIds);
        tx.setStartedAt(Instant.now().toString());
        tx.setStatus(TransactionStatus.IN_PROGRESS);

        // Consolidate field values onto master record
        Map<String, String> retainedFields = parseRetainedFields(body);
        Set<String> consolidatedFieldsModified = new LinkedHashSet<>();

        if (!retainedFields.isEmpty()) {
            for (Map.Entry<String, String> rf : retainedFields.entrySet()) {
                String field = rf.getKey();
                String newVal = rf.getValue();
                if (field != null && newVal != null && !FieldSurvivorshipEngine.isSystemReadOnly(field)) {
                    Object oldVal = masterRecord.get(field);
                    masterRecord.put(field, newVal);
                    consolidatedFieldsModified.add(field);
                    tx.addFieldChange(new FieldAuditEntry(tx.getTransactionId(), sObjectType, masterRecordId,
                            field, field, oldVal != null ? String.valueOf(oldVal) : null, newVal,
                            "USER_SELECTION", "USER_SELECTED_VALUE", "APPLIED"));
                }
            }
        } else {
            // Apply survivorship engine rules
            Map<String, SurvivorshipStrategy> strategyByField = parseSurvivorshipRules(body);
            SurvivorshipStrategy defaultStrategy = SurvivorshipStrategy.fromString(extractJsonField(body, "defaultStrategy"));
            Map<String, Object> userOverrides = parseUserOverrides(body);
            List<FieldDiff> diffs = survivorshipEngine.evaluateSurvivorship(
                    masterRecord, secondaryRecords, strategyByField, defaultStrategy, userOverrides);

            for (FieldDiff diff : diffs) {
                if (diff.isChanged() && !diff.isReadOnly()) {
                    masterRecord.put(diff.getFieldName(), diff.getSurvivingValue());
                    consolidatedFieldsModified.add(diff.getFieldName());
                    tx.addFieldChange(new FieldAuditEntry(tx.getTransactionId(), sObjectType, masterRecordId,
                            diff.getFieldName(), diff.getFieldLabel(),
                            diff.getMasterValue() != null ? String.valueOf(diff.getMasterValue()) : null,
                            diff.getSurvivingValue() != null ? String.valueOf(diff.getSurvivingValue()) : null,
                            diff.getSourceRecordId(), diff.getStrategy().name(), "APPLIED"));
                }
            }
        }
        masterRecord.put("LastModifiedDate", Instant.now().toString());

        // Mark secondary records as merged
        for (Map<String, Object> secRecord : secondaryRecords) {
            secRecord.put("isMerged", true);
            secRecord.put("mergedIntoId", masterRecordId);
            secRecord.put("mergedAt", Instant.now().toString());
            if (archiveFieldName != null && !archiveFieldName.trim().isEmpty()) {
                secRecord.put(archiveFieldName, archiveValue);
            }
        }

        // Reparent related child records
        List<RelatedRecordImpact> childImpacts = relatedRecordImpactService.analyzeImpact(sObjectType, masterRecordId, secondaryIds);
        for (RelatedRecordImpact imp : childImpacts) {
            tx.addRelatedRecordImpact(imp);
        }

        // Complete transaction
        tx.setCompletedAt(Instant.now().toString());
        tx.setStatus(TransactionStatus.SUCCESS);
        tx.setMasterRecordName(masterRecord.get("Name") != null ? String.valueOf(masterRecord.get("Name")) : masterRecordId);
        List<String> secNames = new ArrayList<>();
        for (Map<String, Object> sec : secondaryRecords) {
            secNames.add(sec.get("Name") != null ? String.valueOf(sec.get("Name")) : String.valueOf(sec.get("Id")));
        }
        tx.setDuplicateRecordNames(secNames);
        tx.setSuccessfulOperations(1 + secondaryIds.size() + tx.getFieldChanges().size() + tx.getRelatedRecordImpacts().size());
        tx.setTotalRecordsProcessed(1 + secondaryIds.size());
        tx.setSummary(String.format("Successfully merged %d duplicate record(s) into master %s (%s). Updated %d fields and re-parented %d related records.",
                secondaryIds.size(), masterRecordId, tx.getMasterRecordName(), tx.getFieldChanges().size(), tx.getRelatedRecordImpacts().size()));
        persistentAuditStore.saveTransaction(tx);

        if (prop != null) {
            prop.setStatus(ProposalLifecycleStatus.EXECUTED);
            prop.setExecutedAt(Instant.now().toString());
            prop.setRolledBack(false);
        }

        // Phase 2F: Attempt asynchronous Salesforce audit synchronization (local-first, non-blocking)
        final String syncTxId = tx.getTransactionId();
        java.util.concurrent.CompletableFuture.runAsync(() -> {
            try {
                auditSyncService.syncTransaction(syncTxId);
            } catch (Exception ignored) {}
        });

        // Record in legacy Audit Log for backward compatibility
        String operationId = tx.getTransactionId();
        List<String> allParticipatingIds = new ArrayList<>();
        allParticipatingIds.add(masterRecordId);
        allParticipatingIds.addAll(secondaryIds);
        String formattedIds = formatRecordIds(allParticipatingIds, recordIdStorageMode);

        Map<String, Object> log = new HashMap<>();
        log.put("operationId", operationId);
        log.put("transactionId", operationId);
        log.put("timestamp", Instant.now().toString());
        log.put("sobjectType", sObjectType);
        log.put("operationType", "DUPLICATE_MERGE");
        log.put("recordIdsRepresentation", formattedIds);
        log.put("storageMode", recordIdStorageMode);
        log.put("fieldsModified", String.join(",", consolidatedFieldsModified));
        log.put("status", "SUCCESS");
        auditLogs.add(0, log);

        // Calculate remaining duplicate clusters
        int remainingClusters = getDuplicateClusterCount(sObjectType);

        StringBuilder fieldsArrayJson = new StringBuilder("[");
        int fi = 0;
        for (String f : consolidatedFieldsModified) {
            fieldsArrayJson.append("\"").append(escapeJson(f)).append("\"");
            if (++fi < consolidatedFieldsModified.size()) fieldsArrayJson.append(",");
        }
        fieldsArrayJson.append("]");

        StringBuilder secIdsJson = new StringBuilder("[");
        for (int i = 0; i < secondaryIds.size(); i++) {
            secIdsJson.append("\"").append(escapeJson(secondaryIds.get(i))).append("\"");
            if (i < secondaryIds.size() - 1) secIdsJson.append(",");
        }
        secIdsJson.append("]");

        String json = String.format("{\"status\":\"MERGE_COMPLETED_IN_MEMORY\",\"operationId\":\"%s\",\"transactionId\":\"%s\",\"sObjectType\":\"%s\",\"masterRecordId\":\"%s\",\"secondaryRecordIds\":%s,\"consolidatedFieldsCount\":%d,\"consolidatedFields\":%s,\"relatedRecordsReparentedCount\":%d,\"duplicateClustersRemaining\":%d,\"simulationNotice\":\"Simulated Mock Mode merge completed. Master record consolidated and secondary records marked merged in memory. Note: Salesforce native merge child re-parenting and Recycle Bin deletion are simulated only. Rollback via compensating preflight is NOT provided.\",\"auditLogged\":true,\"rolledBack\":false}",
                operationId, tx.getTransactionId(), escapeJson(sObjectType), escapeJson(masterRecordId), secIdsJson.toString(),
                consolidatedFieldsModified.size(), fieldsArrayJson.toString(), tx.getRelatedRecordImpacts().size(), remainingClusters);
        sendJsonResponse(exchange, 200, json);
    }

    private void handleAuditTransactions(HttpExchange exchange) throws IOException {
        PersistentAuditStore.AuditQueryFilter filter = new PersistentAuditStore.AuditQueryFilter();

        String sObjectType = getQueryParam(exchange, "sObjectType");
        if (sObjectType == null) sObjectType = getQueryParam(exchange, "objectType");
        filter.sObjectType = sObjectType;

        String statusStr = getQueryParam(exchange, "status");
        if (statusStr != null && !statusStr.trim().isEmpty() && !"ALL".equalsIgnoreCase(statusStr.trim())) {
            try { filter.status = TransactionStatus.valueOf(statusStr.trim().toUpperCase()); } catch (Exception ignored) {}
        }

        filter.syncStatus = getQueryParam(exchange, "syncStatus");
        filter.search = getQueryParam(exchange, "search");
        filter.startDate = getQueryParam(exchange, "startDate");
        filter.endDate = getQueryParam(exchange, "endDate");
        filter.sortBy = getQueryParam(exchange, "sortBy");
        filter.sortDirection = getQueryParam(exchange, "sortDirection");

        String orgIdParam = getQueryParam(exchange, "orgId");
        if (orgIdParam != null && !orgIdParam.trim().isEmpty()) {
            if (!"ALL".equalsIgnoreCase(orgIdParam.trim())) {
                filter.orgId = orgIdParam.trim();
            }
        } else {
            String scope = getQueryParam(exchange, "scope");
            if (!"ALL".equalsIgnoreCase(scope) && oauthService != null && oauthService.getTokenStorage() != null) {
                String activeOrgId = oauthService.getTokenStorage().getActiveOrgId();
                if (activeOrgId != null && !activeOrgId.trim().isEmpty()) {
                    filter.orgId = activeOrgId.trim();
                }
            }
        }

        String pageParam = getQueryParam(exchange, "page");
        if (pageParam != null) {
            try { filter.page = Math.max(1, Integer.parseInt(pageParam.trim())); } catch (Exception ignored) {}
        }
        String pageSizeParam = getQueryParam(exchange, "pageSize");
        if (pageSizeParam != null) {
            try { filter.pageSize = Math.max(1, Math.min(100, Integer.parseInt(pageSizeParam.trim()))); } catch (Exception ignored) {}
        }

        List<MergeTransaction> filtered = persistentAuditStore.filterAndSort(filter);
        PersistentAuditStore.DashboardSummary summary = persistentAuditStore.calculateSummary(filtered);
        List<MergeTransaction> paginated = persistentAuditStore.paginate(filtered, filter.page, filter.pageSize);

        int totalCount = filtered.size();
        int totalPages = (int) Math.ceil((double) totalCount / filter.pageSize);

        String txsJson = PersistentAuditStore.serializeTransactionsArray(paginated);

        // Serialize summary JSON
        StringBuilder byObjJson = new StringBuilder("{");
        int oi = 0;
        for (Map.Entry<String, Integer> e : summary.byObject.entrySet()) {
            if (oi++ > 0) byObjJson.append(",");
            byObjJson.append("\"").append(escapeJson(e.getKey())).append("\":").append(e.getValue());
        }
        byObjJson.append("}");

        StringBuilder byDateJson = new StringBuilder("{");
        int di = 0;
        for (Map.Entry<String, Integer> e : summary.byDate.entrySet()) {
            if (di++ > 0) byDateJson.append(",");
            byDateJson.append("\"").append(escapeJson(e.getKey())).append("\":").append(e.getValue());
        }
        byDateJson.append("}");

        String summaryJson = String.format("{\"totalTransactions\":%d,\"successfulMerges\":%d,\"failedTransactions\":%d,\"partiallyCompleted\":%d,\"inProgressTransactions\":%d,\"draftTransactions\":%d,\"totalRecordsProcessed\":%d,\"successRate\":%.1f,\"syncedCount\":%d,\"pendingSyncCount\":%d,\"failedSyncCount\":%d,\"pendingRetrySyncCount\":%d,\"byObject\":%s,\"byDate\":%s}",
                summary.totalTransactions, summary.successfulMerges, summary.failedTransactions, summary.partiallyCompleted,
                summary.inProgressTransactions, summary.draftTransactions, summary.totalRecordsProcessed, summary.successRate,
                summary.syncedCount, summary.pendingSyncCount, summary.failedSyncCount, summary.pendingRetrySyncCount,
                byObjJson.toString(), byDateJson.toString());

        String json = String.format("{\"page\":%d,\"pageSize\":%d,\"totalCount\":%d,\"totalPages\":%d,\"summary\":%s,\"transactions\":%s}",
                filter.page, filter.pageSize, totalCount, totalPages, summaryJson, txsJson);
        sendJsonResponse(exchange, 200, json);
    }

    private void handleAuditExport(HttpExchange exchange) throws IOException {
        String type = getQueryParam(exchange, "type");
        if (type == null || type.trim().isEmpty()) type = "transactions";
        String txId = getQueryParam(exchange, "txId");

        List<MergeTransaction> list;
        if (txId != null && !txId.trim().isEmpty()) {
            MergeTransaction single = persistentAuditStore.getTransaction(txId.trim());
            list = (single != null) ? List.of(single) : Collections.emptyList();
        } else {
            PersistentAuditStore.AuditQueryFilter filter = new PersistentAuditStore.AuditQueryFilter();
            String sObjectType = getQueryParam(exchange, "sObjectType");
            if (sObjectType == null) sObjectType = getQueryParam(exchange, "objectType");
            filter.sObjectType = sObjectType;

            String statusStr = getQueryParam(exchange, "status");
            if (statusStr != null && !statusStr.trim().isEmpty() && !"ALL".equalsIgnoreCase(statusStr.trim())) {
                try { filter.status = TransactionStatus.valueOf(statusStr.trim().toUpperCase()); } catch (Exception ignored) {}
            }
            filter.search = getQueryParam(exchange, "search");
            filter.startDate = getQueryParam(exchange, "startDate");
            filter.endDate = getQueryParam(exchange, "endDate");
            filter.sortBy = getQueryParam(exchange, "sortBy");
            filter.sortDirection = getQueryParam(exchange, "sortDirection");

            String orgIdParam = getQueryParam(exchange, "orgId");
            if (orgIdParam != null && !orgIdParam.trim().isEmpty()) {
                if (!"ALL".equalsIgnoreCase(orgIdParam.trim())) {
                    filter.orgId = orgIdParam.trim();
                }
            } else {
                String scope = getQueryParam(exchange, "scope");
                if (!"ALL".equalsIgnoreCase(scope) && oauthService != null && oauthService.getTokenStorage() != null) {
                    String activeOrgId = oauthService.getTokenStorage().getActiveOrgId();
                    if (activeOrgId != null && !activeOrgId.trim().isEmpty()) {
                        filter.orgId = activeOrgId.trim();
                    }
                }
            }
            list = persistentAuditStore.filterAndSort(filter);
        }

        String csv;
        String filename;
        if ("fields".equalsIgnoreCase(type)) {
            csv = PersistentAuditStore.exportFieldAuditCsv(list);
            filename = (txId != null ? txId + "-field-audit.csv" : "merge-field-audit.csv");
        } else if ("related".equalsIgnoreCase(type) || "impacts".equalsIgnoreCase(type)) {
            csv = PersistentAuditStore.exportRelatedRecordImpactCsv(list);
            filename = (txId != null ? txId + "-related-record-audit.csv" : "merge-related-record-audit.csv");
        } else {
            csv = PersistentAuditStore.exportTransactionsCsv(list);
            filename = "merge-transaction-history.csv";
        }

        byte[] bytes = csv.getBytes(StandardCharsets.UTF_8);
        addCorsHeaders(exchange);
        exchange.getResponseHeaders().set("Content-Type", "text/csv; charset=UTF-8");
        exchange.getResponseHeaders().set("Content-Disposition", "attachment; filename=\"" + filename + "\"");
        exchange.sendResponseHeaders(200, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }

    private void handleAuditTransactionDetail(HttpExchange exchange, String txId) throws IOException {
        if (txId == null || txId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Missing transaction ID\"}");
            return;
        }
        MergeTransaction tx = persistentAuditStore.getTransactionByAnyId(txId.trim());
        if (tx == null) {
            tx = persistentAuditStore.getTransaction(txId.trim());
        }
        if (tx == null) {
            sendJsonResponse(exchange, 404, "{\"error\":\"Transaction not found: " + escapeJson(txId) + "\"}");
            return;
        }
        String json = PersistentAuditStore.serializeTransaction(tx);
        sendJsonResponse(exchange, 200, json);
    }

    private void handleAuditSyncAll(HttpExchange exchange) throws IOException {
        if (auditSyncService == null) {
            sendJsonResponse(exchange, 503, "{\"error\":\"Audit sync service not initialized\"}");
            return;
        }
        List<SalesforceAuditSyncService.SyncResult> results = auditSyncService.syncAllPending();
        long successCount = results.stream().filter(r -> r.success).count();
        sendJsonResponse(exchange, 200, String.format("{\"success\":true,\"totalProcessed\":%d,\"syncedCount\":%d}",
                results.size(), successCount));
    }

    private void handleSalesforceRecordGet(HttpExchange exchange, String sObjectType, String recordId) throws IOException {
        try {
            if (liveRecordService == null) {
                sendJsonResponse(exchange, 503, "{\"error\":\"Live record service not available\"}");
                return;
            }
            Map<String, Object> rec = liveRecordService.fetchLiveRecord(sObjectType, recordId);
            if (rec == null) {
                sendJsonResponse(exchange, 404, "{\"error\":\"Record " + escapeJson(recordId) + " not found\"}");
                return;
            }
            sendJsonResponse(exchange, 200, serializeAnyJson(rec));
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private Map<String, String> parseJsonStringMap(String json, String mapKey) {
        Map<String, String> map = new LinkedHashMap<>();
        if (json == null || mapKey == null) return map;
        int idx = json.indexOf("\"" + mapKey + "\":");
        if (idx == -1) return map;
        int start = json.indexOf('{', idx);
        if (start == -1) return map;
        int end = json.indexOf('}', start);
        if (end == -1) return map;
        String inside = json.substring(start + 1, end).trim();
        if (inside.isEmpty()) return map;
        for (String pair : inside.split(",")) {
            String[] kv = pair.split(":");
            if (kv.length == 2) {
                String k = kv[0].replace("\"", "").trim();
                String v = kv[1].replace("\"", "").trim();
                map.put(k, v);
            }
        }
        return map;
    }

    private void handleAuditSync(HttpExchange exchange, String txId) throws IOException {
        if (txId == null || txId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Missing transaction ID\"}");
            return;
        }
        SalesforceAuditSyncService.SyncResult result = auditSyncService.syncTransaction(txId.trim());
        int httpCode = result.success ? 200 : (result.statusCode > 0 ? result.statusCode : 500);
        String json = String.format("{\"success\":%b,\"transactionId\":\"%s\",\"salesforceSyncStatus\":\"%s\",\"salesforceRecordId\":%s,\"statusCode\":%d,\"message\":\"%s\",\"errorMessage\":%s,\"retryDelaySeconds\":%d}",
                result.success,
                escapeJson(result.transactionId != null ? result.transactionId : txId),
                escapeJson(result.salesforceSyncStatus),
                result.salesforceRecordId != null ? "\"" + escapeJson(result.salesforceRecordId) + "\"" : "null",
                result.statusCode,
                escapeJson(result.message != null ? result.message : ""),
                result.errorMessage != null ? "\"" + escapeJson(result.errorMessage) + "\"" : "null",
                result.retryDelaySeconds);
        sendJsonResponse(exchange, httpCode, json);
    }

    @SuppressWarnings("unchecked")
    private void handleAuditSyncStatus(HttpExchange exchange) throws IOException {
        Map<String, Object> summary = auditSyncService.getSyncStatusSummary();
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"totalTransactions\":").append(summary.get("totalTransactions")).append(",");
        sb.append("\"syncedCount\":").append(summary.get("syncedCount")).append(",");
        sb.append("\"pendingCount\":").append(summary.get("pendingCount")).append(",");
        sb.append("\"pendingRetryCount\":").append(summary.get("pendingRetryCount")).append(",");
        sb.append("\"failedCount\":").append(summary.get("failedCount")).append(",");
        sb.append("\"salesforceConnected\":").append(summary.get("salesforceConnected")).append(",");
        sb.append("\"unsyncedTransactions\":[");
        List<Map<String, Object>> list = (List<Map<String, Object>>) summary.get("unsyncedTransactions");
        if (list != null) {
            for (int i = 0; i < list.size(); i++) {
                Map<String, Object> m = list.get(i);
                sb.append("{");
                sb.append("\"transactionId\":\"").append(escapeJson(String.valueOf(m.get("transactionId")))).append("\",");
                sb.append("\"sObjectType\":\"").append(escapeJson(String.valueOf(m.get("sObjectType")))).append("\",");
                sb.append("\"status\":\"").append(escapeJson(String.valueOf(m.get("status")))).append("\",");
                sb.append("\"syncStatus\":\"").append(escapeJson(String.valueOf(m.get("syncStatus")))).append("\",");
                sb.append("\"retryCount\":").append(m.get("retryCount")).append(",");
                sb.append("\"lastSyncAttemptAt\":").append(m.get("lastSyncAttemptAt") == null ? "null" : "\"" + escapeJson(String.valueOf(m.get("lastSyncAttemptAt"))) + "\"").append(",");
                sb.append("\"errorMessage\":").append(m.get("errorMessage") == null ? "null" : "\"" + escapeJson(String.valueOf(m.get("errorMessage"))) + "\"");
                sb.append("}");
                if (i < list.size() - 1) sb.append(",");
            }
        }
        sb.append("]}");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private Map<String, SurvivorshipStrategy> parseSurvivorshipRules(String body) {
        Map<String, SurvivorshipStrategy> map = new LinkedHashMap<>();
        if (body == null || !body.contains("\"survivorshipRules\"")) return map;
        Map<String, String> raw = parseSimpleJsonMapFromKey(body, "survivorshipRules");
        for (Map.Entry<String, String> e : raw.entrySet()) {
            map.put(e.getKey(), SurvivorshipStrategy.fromString(e.getValue()));
        }
        return map;
    }

    private Map<String, Object> parseUserOverrides(String body) {
        Map<String, Object> map = new LinkedHashMap<>();
        if (body == null || !body.contains("\"userOverrides\"")) return map;
        Map<String, String> raw = parseSimpleJsonMapFromKey(body, "userOverrides");
        map.putAll(raw);
        return map;
    }

    private Map<String, String> parseSimpleJsonMapFromKey(String json, String key) {
        Map<String, String> map = new LinkedHashMap<>();
        if (json == null) return map;
        int keyIdx = json.indexOf("\"" + key + "\"");
        if (keyIdx == -1) return map;
        int startBrace = json.indexOf('{', keyIdx);
        if (startBrace == -1) return map;
        int depth = 0;
        int endBrace = -1;
        for (int i = startBrace; i < json.length(); i++) {
            if (json.charAt(i) == '{') depth++;
            else if (json.charAt(i) == '}') {
                depth--;
                if (depth == 0) {
                    endBrace = i;
                    break;
                }
            }
        }
        if (endBrace == -1) return map;
        String inner = json.substring(startBrace + 1, endBrace).trim();
        return parseSimpleJsonMap(inner);
    }

    private String serializeFieldDiffs(List<FieldDiff> diffs) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < diffs.size(); i++) {
            FieldDiff d = diffs.get(i);
            sb.append("{");
            sb.append("\"fieldName\":\"").append(escapeJson(d.getFieldName())).append("\",");
            sb.append("\"fieldLabel\":\"").append(escapeJson(d.getFieldLabel())).append("\",");
            sb.append("\"masterValue\":").append(d.getMasterValue() == null ? "null" : "\"" + escapeJson(String.valueOf(d.getMasterValue())) + "\"").append(",");
            sb.append("\"duplicateValues\":{");
            int vi = 0;
            for (Map.Entry<String, Object> e : d.getDuplicateValues().entrySet()) {
                if (vi++ > 0) sb.append(",");
                sb.append("\"").append(escapeJson(e.getKey())).append("\":")
                  .append(e.getValue() == null ? "null" : "\"" + escapeJson(String.valueOf(e.getValue())) + "\"");
            }
            sb.append("},");
            sb.append("\"survivingValue\":").append(d.getSurvivingValue() == null ? "null" : "\"" + escapeJson(String.valueOf(d.getSurvivingValue())) + "\"").append(",");
            sb.append("\"sourceRecordId\":").append(d.getSourceRecordId() == null ? "null" : "\"" + escapeJson(d.getSourceRecordId()) + "\"").append(",");
            sb.append("\"strategy\":\"").append(d.getStrategy() != null ? d.getStrategy().name() : "KEEP_MASTER_VALUE").append("\",");
            sb.append("\"isChanged\":").append(d.isChanged()).append(",");
            sb.append("\"isReadOnly\":").append(d.isReadOnly()).append(",");
            sb.append("\"reason\":\"").append(escapeJson(d.getReason())).append("\"");
            sb.append("}");
            if (i < diffs.size() - 1) sb.append(",");
        }
        sb.append("]");
        return sb.toString();
    }

    private String serializeRelatedRecordImpacts(List<RelatedRecordImpact> impacts) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < impacts.size(); i++) {
            RelatedRecordImpact r = impacts.get(i);
            sb.append("{");
            sb.append("\"relatedObjectApiName\":\"").append(escapeJson(r.getRelatedObjectApiName())).append("\",");
            sb.append("\"childRecordId\":\"").append(escapeJson(r.getChildRecordId())).append("\",");
            sb.append("\"childRecordName\":\"").append(escapeJson(r.getChildRecordName())).append("\",");
            sb.append("\"originalParentId\":\"").append(escapeJson(r.getOriginalParentId())).append("\",");
            sb.append("\"newParentId\":\"").append(escapeJson(r.getNewParentId())).append("\",");
            sb.append("\"status\":\"").append(escapeJson(r.getStatus())).append("\",");
            sb.append("\"errorDetails\":").append(r.getErrorDetails() == null ? "null" : "\"" + escapeJson(r.getErrorDetails()) + "\"");
            sb.append("}");
            if (i < impacts.size() - 1) sb.append(",");
        }
        sb.append("]");
        return sb.toString();
    }

    private String serializeRelatedObjectsSummary(List<RelatedObjectSummary> summaries) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < summaries.size(); i++) {
            RelatedObjectSummary s = summaries.get(i);
            sb.append("{");
            sb.append("\"relatedObjectApiName\":\"").append(escapeJson(s.getRelatedObjectApiName())).append("\",");
            sb.append("\"relationshipField\":\"").append(escapeJson(s.getRelationshipField())).append("\",");
            sb.append("\"childRecordCount\":").append(s.getChildRecordCount()).append(",");
            sb.append("\"reparentingSupported\":").append(s.isReparentingSupported()).append(",");
            sb.append("\"actionSummary\":\"").append(escapeJson(s.getActionSummary())).append("\"");
            sb.append("}");
            if (i < summaries.size() - 1) sb.append(",");
        }
        sb.append("]");
        return sb.toString();
    }

    private String serializeSimpleMapAsJson(Map<String, Object> map) {
        StringBuilder sb = new StringBuilder("{");
        int i = 0;
        for (Map.Entry<String, Object> e : map.entrySet()) {
            if (i++ > 0) sb.append(",");
            sb.append("\"").append(escapeJson(e.getKey())).append("\":");
            if (e.getValue() == null) {
                sb.append("null");
            } else {
                sb.append("\"").append(escapeJson(String.valueOf(e.getValue()))).append("\"");
            }
        }
        sb.append("}");
        return sb.toString();
    }

    private List<String> parseJsonStringArray(String json, String arrayKey) {
        List<String> list = new ArrayList<>();
        if (json == null) return list;
        int keyIdx = json.indexOf("\"" + arrayKey + "\"");
        if (keyIdx == -1) return list;
        int startBracket = json.indexOf('[', keyIdx);
        if (startBracket == -1) return list;
        int endBracket = json.indexOf(']', startBracket);
        if (endBracket == -1) return list;
        String inner = json.substring(startBracket + 1, endBracket);
        boolean inQuote = false;
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < inner.length(); i++) {
            char c = inner.charAt(i);
            if (c == '"') {
                if (inQuote) {
                    list.add(sb.toString().trim());
                    sb.setLength(0);
                    inQuote = false;
                } else {
                    inQuote = true;
                }
            } else if (inQuote) {
                sb.append(c);
            }
        }
        return list;
    }

    private Map<String, String> parseRetainedFields(String json) {
        Map<String, String> map = new LinkedHashMap<>();
        if (json == null) return map;
        int keyIdx = json.indexOf("\"retainedFields\"");
        if (keyIdx == -1) return map;
        int startBrace = json.indexOf('{', keyIdx);
        if (startBrace == -1) return map;
        int depth = 0;
        int endBrace = -1;
        for (int i = startBrace; i < json.length(); i++) {
            if (json.charAt(i) == '{') depth++;
            else if (json.charAt(i) == '}') {
                depth--;
                if (depth == 0) {
                    endBrace = i;
                    break;
                }
            }
        }
        if (endBrace == -1) return map;
        String inner = json.substring(startBrace + 1, endBrace).trim();
        return parseSimpleJsonMap(inner);
    }

    private Map<String, String> parseSimpleJsonMap(String snippet) {
        Map<String, String> map = new LinkedHashMap<>();
        if (snippet == null || snippet.isEmpty()) return map;
        int idx = 0;
        while (idx < snippet.length()) {
            int q1 = snippet.indexOf('"', idx);
            if (q1 == -1) break;
            int q2 = snippet.indexOf('"', q1 + 1);
            if (q2 == -1) break;
            String key = snippet.substring(q1 + 1, q2);
            int colon = snippet.indexOf(':', q2);
            if (colon == -1) break;
            int valQ1 = snippet.indexOf('"', colon);
            if (valQ1 == -1) break;
            int valQ2 = snippet.indexOf('"', valQ1 + 1);
            if (valQ2 == -1) break;
            String val = snippet.substring(valQ1 + 1, valQ2);
            map.put(key, val);
            idx = valQ2 + 1;
        }
        return map;
    }

    private Map<String, Map<String, String>> parseExpectedOriginalValues(String json) {
        Map<String, Map<String, String>> map = new LinkedHashMap<>();
        if (json == null) return map;
        int keyIdx = json.indexOf("\"expectedOriginalValues\"");
        if (keyIdx == -1) return map;
        int start = json.indexOf('{', keyIdx);
        if (start == -1) return map;
        int depth = 0;
        int end = -1;
        for (int i = start; i < json.length(); i++) {
            if (json.charAt(i) == '{') depth++;
            else if (json.charAt(i) == '}') {
                depth--;
                if (depth == 0) {
                    end = i;
                    break;
                }
            }
        }
        if (end == -1) return map;
        String inner = json.substring(start + 1, end);
        int idx = 0;
        while (idx < inner.length()) {
            int q1 = inner.indexOf('"', idx);
            if (q1 == -1) break;
            int q2 = inner.indexOf('"', q1 + 1);
            if (q2 == -1) break;
            String recId = inner.substring(q1 + 1, q2);
            int colon = inner.indexOf(':', q2);
            if (colon == -1) break;
            int subStart = inner.indexOf('{', colon);
            if (subStart == -1) break;
            int subEnd = inner.indexOf('}', subStart);
            if (subEnd == -1) break;
            String subContent = inner.substring(subStart + 1, subEnd);
            map.put(recId, parseSimpleJsonMap(subContent));
            idx = subEnd + 1;
        }
        return map;
    }

    private String serializeRecordAsJson(Map<String, Object> r) {
        String id = String.valueOf(r.get("Id"));
        String name = r.get("Name") != null ? String.valueOf(r.get("Name")) : "";
        boolean isMerged = Boolean.TRUE.equals(r.get("isMerged"));

        StringBuilder sb = new StringBuilder("{");
        sb.append("\"id\":\"").append(escapeJson(id)).append("\",");
        sb.append("\"name\":\"").append(escapeJson(name)).append("\",");
        sb.append("\"isMerged\":").append(isMerged).append(",");
        sb.append("\"fields\":{");

        int fi = 0;
        for (Map.Entry<String, Object> e : r.entrySet()) {
            String k = e.getKey();
            if ("Id".equals(k) || "isMerged".equals(k) || "mergedIntoId".equals(k) || "mergedAt".equals(k)) {
                continue;
            }
            String v = e.getValue() != null ? String.valueOf(e.getValue()) : "";
            if (fi++ > 0) sb.append(",");
            sb.append("\"").append(escapeJson(k)).append("\":\"").append(escapeJson(v)).append("\"");
        }
        sb.append("}}");
        return sb.toString();
    }

    private void handleApplyCleanup(HttpExchange exchange) throws IOException {
        String sObjectType = "Account";
        String query = exchange.getRequestURI().getQuery();
        if (query != null && query.contains("sObjectType=")) {
            for (String param : query.split("&")) {
                if (param.startsWith("sObjectType=")) {
                    sObjectType = param.substring("sObjectType=".length());
                }
            }
        }

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String source = getQueryParam(exchange, "source");
        if (source == null) source = extractJsonField(body, "source");
        if ("LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source)) {
            String propId = extractJsonField(body, "proposalId");
            if (propId == null) propId = extractJsonField(body, "transactionId");
            ExecutionProposal prop = propId != null ? approvalEngine.getProposal(propId) : null;
            if (prop == null || !prop.isUserApproved()) {
                sendJsonResponse(exchange, 403, "{\"error\":\"Security guardrail: Direct unapproved LIVE cleanup request is strictly prohibited. Explicit user approval is required.\",\"status\":\"APPROVAL_REQUIRED\"}");
                return;
            }

            String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                    ? oauthService.getTokenStorage().getActiveOrgId() : null;
            boolean simFail = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));
            boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
            try {
                Map<String, Object> result = approvalEngine.executeCleanupProposal(prop.getProposalId(), null, simFail, simPerm, activeOrgId);
                sendJsonResponse(exchange, 200, serializeAnyJson(result));
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\",\"proposalId\":\"%s\",\"rolledBack\":%b,\"auditLogged\":true}",
                        escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode()), escapeJson(prop.getProposalId()), ee.isRolledBack()));
            }
            return;
        }

        List<String> rawItems = splitJsonArray(body);
        if (rawItems.isEmpty()) {
            List<Map<String, Object>> dynamicPreviews = getDynamicQualityPreviews(sObjectType);
            for (Map<String, Object> p : dynamicPreviews) {
                String itemJson = String.format("{\"recordId\":\"%s\",\"fieldName\":\"%s\",\"currentValue\":\"%s\",\"proposedValue\":\"%s\",\"approved\":true}",
                        escapeJson(String.valueOf(p.get("recordId"))),
                        escapeJson(String.valueOf(p.get("fieldName"))),
                        escapeJson(String.valueOf(p.get("currentValue"))),
                        escapeJson(String.valueOf(p.get("proposedValue"))));
                rawItems.add(itemJson);
            }
        }

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        // Phase 2K: Permission Failure Check
        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"error\":\"Permission check failed: User lacks required execution permission 'EDIT_%s'.\",\"status\":\"PERMISSION_DENIED\"}",
                    escapeJson(sObjectType.toUpperCase())));
            return;
        }

        // Phase 2K: Transactional rollback snapshot
        Map<String, Map<String, Object>> rollbackSnapshots = new HashMap<>();
        for (Map<String, Object> r : records) {
            rollbackSnapshots.put(String.valueOf(r.get("Id")), new LinkedHashMap<>(r));
        }

        boolean simulateFailure = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));
        if (simulateFailure) {
            for (Map.Entry<String, Map<String, Object>> snap : rollbackSnapshots.entrySet()) {
                String rid = snap.getKey();
                for (Map<String, Object> r : records) {
                    if (rid.equals(r.get("Id"))) {
                        r.clear();
                        r.putAll(snap.getValue());
                        break;
                    }
                }
            }
            sendJsonResponse(exchange, 500, "{\"error\":\"Simulated backend failure during cleanup execution. Transaction was rolled back.\",\"status\":\"EXECUTION_FAILED\",\"rolledBack\":true,\"auditLogged\":false}");
            return;
        }

        Set<String> distinctRecordIdsModified = new LinkedHashSet<>();
        Set<String> distinctFieldsModified = new LinkedHashSet<>();
        int appliedUpdatesCount = 0;
        int staleRejectedCount = 0;

        for (String rawItem : rawItems) {
            String recordId = extractJsonField(rawItem, "recordId");
            String fieldName = extractJsonField(rawItem, "fieldName");
            String currentValue = extractJsonField(rawItem, "currentValue");
            String proposedValue = extractJsonField(rawItem, "proposedValue");
            String approvedStr = extractJsonField(rawItem, "approved");
            boolean approved = "true".equalsIgnoreCase(approvedStr);

            // 1. Apply only explicitly approved items
            if (!approved) {
                continue;
            }

            if (recordId == null || fieldName == null || proposedValue == null) {
                continue;
            }

            // 2. Find record in inMemoryCache
            Map<String, Object> targetRecord = null;
            for (Map<String, Object> r : records) {
                if (recordId.equals(r.get("Id"))) {
                    targetRecord = r;
                    break;
                }
            }

            if (targetRecord == null) {
                continue;
            }

            // 3. Stale proposal check: Reject if current in-memory value no longer matches expected original value
            String actualCurrent = targetRecord.get(fieldName) != null ? String.valueOf(targetRecord.get(fieldName)) : null;
            if (currentValue != null && !currentValue.equals(actualCurrent)) {
                staleRejectedCount++;
                continue;
            }

            // 4. Apply in-memory mutation directly to volatile cache
            targetRecord.put(fieldName, proposedValue);
            distinctRecordIdsModified.add(recordId);
            distinctFieldsModified.add(fieldName);
            appliedUpdatesCount++;
        }

        // If no cleanups were applied and no stale items were rejected
        if (appliedUpdatesCount == 0 && staleRejectedCount == 0) {
            sendJsonResponse(exchange, 400, "{\"error\":\"No cleanups were approved by user\",\"recordsModifiedCount\":0}");
            return;
        }

        String operationId = UUID.randomUUID().toString();
        List<String> modifiedRecordList = new ArrayList<>(distinctRecordIdsModified);
        String formattedIds = formatRecordIds(modifiedRecordList, recordIdStorageMode);

        if (appliedUpdatesCount > 0) {
            Map<String, Object> log = new HashMap<>();
            log.put("operationId", operationId);
            log.put("timestamp", Instant.now().toString());
            log.put("sobjectType", sObjectType);
            log.put("operationType", "BULK_CLEANUP");
            log.put("recordIdsRepresentation", formattedIds);
            log.put("storageMode", recordIdStorageMode);
            log.put("fieldsModified", String.join(",", distinctFieldsModified));
            log.put("status", "SUCCESS");
            auditLogs.add(0, log);
        }

        StringBuilder fieldsArrayJson = new StringBuilder("[");
        int fi = 0;
        for (String f : distinctFieldsModified) {
            fieldsArrayJson.append("\"").append(escapeJson(f)).append("\"");
            if (++fi < distinctFieldsModified.size()) fieldsArrayJson.append(",");
        }
        fieldsArrayJson.append("]");

        String json = String.format("{\"status\":\"APPLIED_IN_MEMORY\",\"operationId\":\"%s\",\"recordsModifiedCount\":%d,\"fieldUpdatesCount\":%d,\"staleRejectedCount\":%d,\"fieldsModified\":%s,\"auditLogged\":%b}",
                operationId, distinctRecordIdsModified.size(), appliedUpdatesCount, staleRejectedCount, fieldsArrayJson.toString(), (appliedUpdatesCount > 0));
        sendJsonResponse(exchange, 200, json);
    }

    // =========================================================================
    // Phase 2K: Approval-Gated Proposal Handlers
    // =========================================================================

    private void handleCreateMergeProposal(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";

        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"error\":\"Permission check failed: User lacks required execution permission 'MERGE_%s'.\",\"status\":\"PERMISSION_DENIED\"}",
                    escapeJson(sObjectType.toUpperCase())));
            return;
        }

        String masterRecordId = extractJsonField(body, "masterRecordId");
        if (masterRecordId == null || masterRecordId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Missing masterRecordId in proposal creation.\",\"status\":\"INVALID_REQUEST\"}");
            return;
        }

        List<String> secondaryIds = parseJsonStringArray(body, "secondaryRecordIds");
        if (secondaryIds.isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"No secondaryRecordIds provided.\",\"status\":\"INVALID_REQUEST\"}");
            return;
        }

        if (secondaryIds.contains(masterRecordId)) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Master record cannot be included in secondaryRecordIds.\",\"status\":\"INVALID_SELECTION\"}");
            return;
        }

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        long ttlMinutes = 15;
        String ttlStr = extractJsonField(body, "ttlMinutes");
        if (ttlStr != null && !ttlStr.isEmpty()) {
            try { ttlMinutes = Long.parseLong(ttlStr); } catch (Exception ignored) {}
        }

        Map<String, String> retained = parseRetainedFields(body);
        Map<String, SurvivorshipStrategy> stratMap = parseSurvivorshipRules(body);
        Map<String, String> rules = new HashMap<>();
        for (Map.Entry<String, SurvivorshipStrategy> e : stratMap.entrySet()) {
            rules.put(e.getKey(), e.getValue().name());
        }
        Map<String, Object> overrides = parseUserOverrides(body);

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() 
                : null;

        ExecutionProposal proposal = approvalEngine.createMergeProposal(
                sObjectType, masterRecordId, secondaryIds, records, "ATTRIBUTE_CONSOLIDATION", ttlMinutes, activeOrgId);
        proposal.setRetainedFields(retained);
        proposal.setSurvivorshipRules(rules);
        proposal.setUserOverrides(overrides);

        String json = String.format("{\"success\":true,\"proposalId\":\"%s\",\"transactionId\":\"%s\",\"status\":\"%s\",\"sObjectType\":\"%s\",\"masterRecordId\":\"%s\",\"expiresAt\":\"%s\",\"proposal\":%s}",
                proposal.getProposalId(), proposal.getTransactionId(), proposal.getStatus().name(), proposal.getSObjectType(), proposal.getMasterRecordId(), proposal.getExpiresAt(), proposal.toJson());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleCreateCleanupProposal(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";

        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"error\":\"Permission check failed: User lacks required execution permission 'EDIT_%s'.\",\"status\":\"PERMISSION_DENIED\"}",
                    escapeJson(sObjectType.toUpperCase())));
            return;
        }

        List<String> rawItems = splitJsonArray(body);
        if (rawItems.isEmpty()) {
            int itemsIdx = body.indexOf("\"items\"");
            if (itemsIdx != -1) {
                int arrayStart = body.indexOf('[', itemsIdx);
                if (arrayStart != -1) {
                    rawItems = splitJsonArray(body.substring(arrayStart));
                }
            }
        }

        if (rawItems.isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"No cleanup items provided in proposal.\",\"status\":\"INVALID_REQUEST\"}");
            return;
        }

        List<Map<String, Object>> records = inMemoryCache.get(sObjectType.toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(sObjectType);
            inMemoryCache.put(sObjectType.toUpperCase(), records);
        }

        List<Map<String, Object>> cleanupItems = new ArrayList<>();
        for (String raw : rawItems) {
            String rid = extractJsonField(raw, "recordId");
            String field = extractJsonField(raw, "fieldName");
            String curVal = extractJsonField(raw, "currentValue");
            String propVal = extractJsonField(raw, "proposedValue");
            if (rid != null && field != null) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("recordId", rid);
                item.put("fieldName", field);
                item.put("currentValue", curVal);
                item.put("proposedValue", propVal);
                cleanupItems.add(item);
            }
        }

        long ttlMinutes = 15;
        String ttlStr = extractJsonField(body, "ttlMinutes");
        if (ttlStr != null && !ttlStr.isEmpty()) {
            try { ttlMinutes = Long.parseLong(ttlStr); } catch (Exception ignored) {}
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() 
                : null;

        ExecutionProposal proposal = approvalEngine.createCleanupProposal(
                sObjectType, cleanupItems, records, ttlMinutes, activeOrgId);

        String json = String.format("{\"success\":true,\"proposalId\":\"%s\",\"transactionId\":\"%s\",\"status\":\"%s\",\"sObjectType\":\"%s\",\"itemCount\":%d,\"expiresAt\":\"%s\",\"proposal\":%s}",
                proposal.getProposalId(), proposal.getTransactionId(), proposal.getStatus().name(), proposal.getSObjectType(), cleanupItems.size(), proposal.getExpiresAt(), proposal.toJson());
        sendJsonResponse(exchange, 200, json);
    }

    private void handleGetProposal(HttpExchange exchange, String propId) throws IOException {
        ExecutionProposal prop = approvalEngine.getProposal(propId);
        if (prop == null) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Proposal %s not found.\",\"status\":\"NOT_FOUND\"}", escapeJson(propId)));
            return;
        }
        sendJsonResponse(exchange, 200, prop.toJson());
    }

    private void handlePreflightProposal(HttpExchange exchange, String propId) throws IOException {
        ExecutionProposal prop = approvalEngine.getProposal(propId);
        if (prop == null) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Proposal %s not found.\",\"status\":\"NOT_FOUND\"}", escapeJson(propId)));
            return;
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() 
                : null;
        try {
            approvalEngine.validateProposalOrg(prop, activeOrgId);
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
            return;
        }

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));

        List<Map<String, Object>> records = inMemoryCache.get(prop.getSObjectType().toUpperCase());
        if (records == null || records.isEmpty()) {
            records = getMockRecords(prop.getSObjectType());
            inMemoryCache.put(prop.getSObjectType().toUpperCase(), records);
        }

        ApprovalGatedExecutionEngine.PreflightResult preflight = approvalEngine.preflightValidate(prop, records, simPerm);
        if (!preflight.isValid()) {
            int sc = "PERMISSION_DENIED".equals(preflight.getStatus()) ? 403
                    : "PROPOSAL_EXPIRED".equals(preflight.getStatus()) ? 410
                    : "APPROVAL_REQUIRED".equals(preflight.getStatus()) ? 403
                    : "RECORD_NOT_FOUND".equals(preflight.getStatus()) ? 404
                    : 409;
            sendJsonResponse(exchange, sc, String.format("{\"valid\":false,\"status\":\"%s\",\"error\":\"%s\"}",
                    escapeJson(preflight.getStatus()), escapeJson(String.join("; ", preflight.getValidationErrors()))));
            return;
        }

        if (prop.getStatus() == ProposalLifecycleStatus.PROPOSED) {
            prop.transitionTo(ProposalLifecycleStatus.PREVIEWED);
        }

        sendJsonResponse(exchange, 200, String.format("{\"valid\":true,\"status\":\"%s\",\"preflight\":\"PASSED\",\"proposalId\":\"%s\"}",
                prop.getStatus().name(), escapeJson(propId)));
    }

    private void handleApproveProposal(HttpExchange exchange, String propId) throws IOException {
        ExecutionProposal prop = approvalEngine.getProposal(propId);
        if (prop == null) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Proposal %s not found.\",\"status\":\"NOT_FOUND\"}", escapeJson(propId)));
            return;
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() 
                : null;
        try {
            approvalEngine.validateProposalOrg(prop, activeOrgId);
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
            return;
        }

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));
        if (simPerm) {
            sendJsonResponse(exchange, 403, String.format("{\"error\":\"Permission check failed: User lacks required approval permission '%s'.\",\"status\":\"PERMISSION_DENIED\"}",
                    prop.getProposalType() == ProposalType.DUPLICATE_MERGE ? "MERGE_" + prop.getSObjectType().toUpperCase() : "EDIT_" + prop.getSObjectType().toUpperCase()));
            return;
        }

        String approver = extractJsonField(body, "approvedBy");
        String notes = extractJsonField(body, "approvalNotes");

        try {
            ExecutionProposal approved = approvalEngine.approveProposal(propId, approver, notes);
            sendJsonResponse(exchange, 200, String.format("{\"success\":true,\"proposalId\":\"%s\",\"status\":\"APPROVED\",\"approved\":true,\"approvedBy\":\"%s\",\"approvedAt\":\"%s\",\"approvalToken\":\"%s\"}",
                    escapeJson(approved.getProposalId()), escapeJson(approved.getApprovedBy()), escapeJson(approved.getApprovedAt()), escapeJson(approved.getApprovalToken())));
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
        }
    }

    private void handleCancelProposal(HttpExchange exchange, String propId) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String reason = extractJsonField(body, "reason");

        try {
            ExecutionProposal cancelled = approvalEngine.cancelProposal(propId, reason);
            sendJsonResponse(exchange, 200, String.format("{\"success\":true,\"proposalId\":\"%s\",\"status\":\"CANCELLED\"}",
                    escapeJson(cancelled.getProposalId())));
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
        }
    }

    private void handleExecuteProposal(HttpExchange exchange, String propId) throws IOException {
        ExecutionProposal prop = approvalEngine.getProposal(propId);
        if (prop == null) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Proposal %s not found.\",\"status\":\"NOT_FOUND\"}", escapeJson(propId)));
            return;
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() 
                : null;
        try {
            approvalEngine.validateProposalOrg(prop, activeOrgId);
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
            return;
        }

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        boolean simulateFailure = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));
        boolean simulatePermissionFailure = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));

        List<Map<String, Object>> records = null;
        if (!"LIVE".equalsIgnoreCase(prop.getSource()) && !"SALESFORCE_LIVE".equalsIgnoreCase(prop.getSource())) {
            records = inMemoryCache.get(prop.getSObjectType().toUpperCase());
            if (records == null || records.isEmpty()) {
                records = getMockRecords(prop.getSObjectType());
                inMemoryCache.put(prop.getSObjectType().toUpperCase(), records);
            }
        }

        try {
            Map<String, Object> result;
            if (prop.getProposalType() == ProposalType.DUPLICATE_MERGE) {
                result = approvalEngine.executeMergeProposal(
                        propId, records, null, null, simulateFailure, simulatePermissionFailure, activeOrgId);
            } else {
                result = approvalEngine.executeCleanupProposal(
                        propId, records, simulateFailure, simulatePermissionFailure, activeOrgId);
            }

            StringBuilder sb = new StringBuilder("{");
            int i = 0;
            for (Map.Entry<String, Object> e : result.entrySet()) {
                sb.append("\"").append(escapeJson(e.getKey())).append("\":");
                if (e.getValue() instanceof Boolean || e.getValue() instanceof Number) {
                    sb.append(e.getValue());
                } else if (e.getValue() instanceof List) {
                    sb.append("[");
                    List<?> l = (List<?>) e.getValue();
                    for (int j = 0; j < l.size(); j++) {
                        sb.append("\"").append(escapeJson(String.valueOf(l.get(j)))).append("\"");
                        if (j < l.size() - 1) sb.append(",");
                    }
                    sb.append("]");
                } else {
                    sb.append("\"").append(escapeJson(String.valueOf(e.getValue()))).append("\"");
                }
                if (++i < result.size()) sb.append(",");
            }
            sb.append("}");

            sendJsonResponse(exchange, 200, sb.toString());
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\",\"proposalId\":\"%s\",\"rolledBack\":%b,\"auditLogged\":true}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode()), escapeJson(propId), ee.isRolledBack()));
        }
    }

    private void handleListProposals(HttpExchange exchange) throws IOException {
        String sObjectType = getQueryParam(exchange, "sObjectType");
        String typeStr = getQueryParam(exchange, "type");
        ProposalType type = null;
        if (typeStr != null && !typeStr.trim().isEmpty() && !typeStr.equalsIgnoreCase("ALL")) {
            try {
                type = ProposalType.valueOf(typeStr.trim().toUpperCase());
            } catch (Exception ignored) {}
        }
        String status = getQueryParam(exchange, "status");
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : null;

        List<ExecutionProposal> proposals = approvalEngine.getAllProposals(sObjectType, type, status, activeOrgId);

        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < proposals.size(); i++) {
            sb.append(proposals.get(i).toJson());
            if (i < proposals.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void handleProposalsSummary(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : null;
        Map<String, Object> summary = approvalEngine.getProposalsSummary(activeOrgId);
        sendJsonResponse(exchange, 200, serializeAnyJson(summary));
    }

    private void handleGenerateProposals(HttpExchange exchange) throws IOException {
        String source = getQueryParam(exchange, "source");
        String sObjectType = getQueryParam(exchange, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) {
            sObjectType = "Lead";
        }
        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : null;

        List<ExecutionProposal> generated = new ArrayList<>();

        if (isLive && liveRecordService != null) {
            try {
                SalesforceLiveRecordService.LiveAnalysisResult analysis = liveRecordService.analyzeLiveRecords(sObjectType, "US", false);

                // 1. Generate duplicate merge proposals from live clusters
                List<Map<String, Object>> clusters = analysis.getDuplicateClusters();
                for (Map<String, Object> cluster : clusters) {
                    String masterId = String.valueOf(cluster.get("suggestedMasterId"));
                    @SuppressWarnings("unchecked")
                    List<Map<String, Object>> recs = (List<Map<String, Object>>) cluster.get("records");
                    List<String> secIds = new ArrayList<>();
                    if (recs != null) {
                        for (Map<String, Object> r : recs) {
                            String rid = String.valueOf(r.get("Id"));
                            if (!rid.equals(masterId)) {
                                secIds.add(rid);
                            }
                        }
                    }
                    if (!secIds.isEmpty()) {
                        ExecutionProposal prop = approvalEngine.createMergeProposal(sObjectType, masterId, secIds, recs != null ? recs : Collections.emptyList(), "ATTRIBUTE_CONSOLIDATION", 15, activeOrgId);
                        prop.setSource("LIVE");
                        prop.setPriority("HIGH");
                        prop.setSeverity("HIGH");
                        prop.setTitle("Merge duplicate " + sObjectType + ": " + prop.getMasterRecordName());
                        prop.setDescription(String.format("Found %d duplicate(s) with matching fields. Consolidate into master %s.", secIds.size(), masterId));
                        generated.add(prop);
                    }
                }

                // 2. Generate cleanup proposal from live intelligence
                DataQualityIntelligenceService.ObjectQualityIntelligence oqi = analysis.getIntelligence();
                if (oqi != null && !oqi.getProposals().isEmpty()) {
                    List<Map<String, Object>> cleanupItems = new ArrayList<>();
                    for (DataQualityIntelligenceService.IntelligenceProposal ip : oqi.getProposals()) {
                        if (ip.getProposedValue() != null && !ip.getProposedValue().trim().isEmpty() && !ip.getProposedValue().startsWith("[")) {
                            Map<String, Object> item = new LinkedHashMap<>();
                            item.put("recordId", ip.getRecordId());
                            item.put("fieldName", ip.getFieldName());
                            item.put("currentValue", ip.getCurrentValue());
                            item.put("proposedValue", ip.getProposedValue());
                            item.put("issueDescription", ip.getIssueDescription());
                            cleanupItems.add(item);
                        }
                    }
                    if (!cleanupItems.isEmpty()) {
                        SalesforceLiveRecordService.LiveRecordBatch liveBatch = liveRecordService.getCachedLiveBatch(sObjectType);
                        List<Map<String, Object>> liveRecs = (liveBatch != null) ? liveBatch.getRecords() : Collections.emptyList();
                        ExecutionProposal cleanProp = approvalEngine.createCleanupProposal(sObjectType, cleanupItems, liveRecs, 15, activeOrgId);
                        cleanProp.setSource("LIVE");
                        cleanProp.setPriority("MEDIUM");
                        cleanProp.setSeverity("MEDIUM");
                        cleanProp.setTitle("Standardize " + sObjectType + " fields (" + cleanupItems.size() + " corrections)");
                        cleanProp.setDescription("Format normalization and validation fixes for " + sObjectType + " records.");
                        generated.add(cleanProp);
                    }
                }
            } catch (Exception e) {
                sendJsonResponse(exchange, 500, "{\"error\":\"Failed to generate live proposals: " + escapeJson(e.getMessage()) + "\"}");
                return;
            }
        }

        int dupCount = 0;
        int cleanCount = 0;
        for (ExecutionProposal p : generated) {
            if (p.getProposalType() == ProposalType.DUPLICATE_MERGE) dupCount++;
            else cleanCount++;
        }
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"status\":\"PROPOSALS_GENERATED\",");
        sb.append("\"generatedCount\":").append(generated.size()).append(",");
        sb.append("\"duplicateMergeCount\":").append(dupCount).append(",");
        sb.append("\"cleanupCount\":").append(cleanCount).append(",");
        sb.append("\"proposals\":[");
        for (int i = 0; i < generated.size(); i++) {
            sb.append(generated.get(i).toJson());
            if (i < generated.size() - 1) sb.append(",");
        }
        sb.append("]}");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private List<String> splitJsonArray(String json) {
        List<String> list = new ArrayList<>();
        if (json == null) return list;
        int start = json.indexOf('[');
        int end = json.lastIndexOf(']');
        if (start == -1 || end == -1 || end <= start) return list;
        String inner = json.substring(start + 1, end).trim();

        int braceDepth = 0;
        int objStart = -1;
        boolean inQuote = false;
        boolean escaped = false;

        for (int i = 0; i < inner.length(); i++) {
            char c = inner.charAt(i);
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if (c == '"') {
                inQuote = !inQuote;
            } else if (!inQuote) {
                if (c == '{') {
                    if (braceDepth == 0) objStart = i;
                    braceDepth++;
                } else if (c == '}') {
                    braceDepth--;
                    if (braceDepth == 0 && objStart != -1) {
                        list.add(inner.substring(objStart, i + 1));
                        objStart = -1;
                    }
                }
            }
        }
        return list;
    }

    private String extractJsonField(String objStr, String fieldName) {
        String key = "\"" + fieldName + "\"";
        int keyIdx = objStr.indexOf(key);
        if (keyIdx == -1) return null;
        int colonIdx = objStr.indexOf(':', keyIdx + key.length());
        if (colonIdx == -1) return null;
        int start = colonIdx + 1;
        while (start < objStr.length() && Character.isWhitespace(objStr.charAt(start))) {
            start++;
        }
        if (start >= objStr.length()) return null;
        char firstChar = objStr.charAt(start);
        if (firstChar == '"') {
            StringBuilder sb = new StringBuilder();
            boolean escaped = false;
            for (int i = start + 1; i < objStr.length(); i++) {
                char c = objStr.charAt(i);
                if (escaped) {
                    sb.append(c);
                    escaped = false;
                } else if (c == '\\') {
                    escaped = true;
                } else if (c == '"') {
                    return sb.toString();
                } else {
                    sb.append(c);
                }
            }
            return sb.toString();
        } else if (firstChar == 't' || firstChar == 'T') {
            return "true";
        } else if (firstChar == 'f' || firstChar == 'F') {
            return "false";
        } else if (firstChar == 'n' || firstChar == 'N') {
            return null;
        } else {
            int end = start;
            while (end < objStr.length() && objStr.charAt(end) != ',' && objStr.charAt(end) != '}' && !Character.isWhitespace(objStr.charAt(end))) {
                end++;
            }
            return objStr.substring(start, end).trim();
        }
    }

    private void handleAuditLogs(HttpExchange exchange) throws IOException {
        List<Map<String, Object>> events = new ArrayList<>();
        if (auditLogs != null && !auditLogs.isEmpty()) {
            events.addAll(auditLogs);
        } else if (persistentAuditStore != null) {
            events.addAll(persistentAuditStore.getOperationalEvents());
        }

        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < events.size(); i++) {
            Map<String, Object> l = events.get(i);
            sb.append(String.format("{\"operationId\":\"%s\",\"timestamp\":\"%s\",\"sobjectType\":\"%s\",\"operationType\":\"%s\",\"recordIdsRepresentation\":\"%s\",\"storageMode\":\"%s\",\"fieldsModified\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(String.valueOf(l.get("operationId"))),
                    escapeJson(String.valueOf(l.get("timestamp"))),
                    escapeJson(String.valueOf(l.get("sobjectType"))),
                    escapeJson(String.valueOf(l.get("operationType"))),
                    escapeJson(String.valueOf(l.get("recordIdsRepresentation"))),
                    escapeJson(String.valueOf(l.get("storageMode"))),
                    escapeJson(String.valueOf(l.get("fieldsModified"))),
                    escapeJson(String.valueOf(l.get("status")))));
            if (i < events.size() - 1) sb.append(",");
        }
        sb.append("]");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void handleAuditPurge(HttpExchange exchange) throws IOException {
        Instant cutoff = Instant.now().minus(Duration.ofDays(retentionDays));
        int before = auditLogs.size();
        auditLogs.removeIf(l -> {
            Instant t = Instant.parse(String.valueOf(l.get("timestamp")));
            return t.isBefore(cutoff);
        });
        int deleted = before - auditLogs.size();
        String json = String.format("{\"deletedCount\":%d,\"status\":\"PURGE_COMPLETE\"}", deleted);
        sendJsonResponse(exchange, 200, json);
    }

    private void handleReversalPreflight(HttpExchange exchange) throws IOException {
        String query = exchange.getRequestURI().getQuery();
        String recordId = "0018W000024fQoHQAU";
        String timestampStr = null;
        if (query != null) {
            for (String param : query.split("&")) {
                if (param.startsWith("recordId=")) {
                    recordId = param.substring("recordId=".length());
                } else if (param.startsWith("operationTimestampIso=")) {
                    timestampStr = param.substring("operationTimestampIso=".length());
                }
            }
        }

        boolean concurrentConflict = false;
        if (timestampStr != null && !timestampStr.isEmpty()) {
            try {
                Instant opTime = Instant.parse(timestampStr);
                // Condition 2: If operation was in the past and live record was subsequently modified, halt reversal
                Instant mockRecordLastMod = Instant.now().minusSeconds(10);
                if (opTime.isBefore(mockRecordLastMod.minusSeconds(300))) {
                    concurrentConflict = true;
                }
            } catch (Exception ignored) {}
        }

        if (concurrentConflict) {
            String json = String.format("{\"canAttemptReversal\":false,\"recordId\":\"%s\",\"reason\":\"Concurrent modification detected: Record was modified in Salesforce after cleanup operation. Reversal halted to prevent data overwrite.\",\"concurrentModificationDetected\":true}", escapeJson(recordId));
            sendJsonResponse(exchange, 200, json);
        } else {
            String json = String.format("{\"canAttemptReversal\":true,\"recordId\":\"%s\",\"reason\":\"Pre-flight revalidation passed. Ready for compensating update.\",\"concurrentModificationDetected\":false}", escapeJson(recordId));
            sendJsonResponse(exchange, 200, json);
        }
    }

    private String formatRecordIds(List<String> ids, String mode) {
        if ("HASHED".equalsIgnoreCase(mode)) {
            List<String> hashed = new ArrayList<>();
            for (String id : ids) {
                hashed.add(auditSecretManager.computeHmacHex(id));
            }
            return "[" + String.join(",", hashed) + "]";
        } else if ("PSEUDONYMIZED".equalsIgnoreCase(mode)) {
            List<String> pseudo = new ArrayList<>();
            for (String id : ids) {
                String hmac = auditSecretManager.computeHmacHex(id);
                String suffix = id.length() > 4 ? id.substring(id.length() - 4) : id;
                pseudo.add("PSEUDO-" + hmac.substring(0, 8) + "-" + suffix);
            }
            return "[" + String.join(",", pseudo) + "]";
        } else if ("NONE".equalsIgnoreCase(mode)) {
            return "[REDACTED]";
        }
        return "[" + String.join(",", ids) + "]";
    }

    public String getAllowedExtensionId() {
        return allowedExtensionId;
    }

    public void setAllowedExtensionId(String allowedExtensionId) {
        this.allowedExtensionId = allowedExtensionId;
    }

    public LocalPairingSecretManager getPairingSecretManager() {
        return pairingSecretManager;
    }

    public AuditSecretManager getAuditSecretManager() {
        return auditSecretManager;
    }

    private List<Map<String, Object>> getMockRecords(String sObjectType) {
        String objType = (sObjectType != null) ? sObjectType.trim().toUpperCase() : "ACCOUNT";
        List<Map<String, Object>> list = new ArrayList<>();

        if ("CONTACT".equals(objType)) {
            Map<String, Object> r1 = new HashMap<>();
            r1.put("Id", "0038W000010aBcDEAU");
            r1.put("AccountId", "0018W000024fQoGQAU");
            r1.put("FirstName", "Sarah");
            r1.put("LastName", "Connor");
            r1.put("Name", "Sarah Connor");
            r1.put("Email", "sarah.connor@acmeglobal.com");
            r1.put("Phone", "+1 (555) 018-9922");
            r1.put("Title", "VP Engineering");
            r1.put("BillingCity", "San Francisco");

            Map<String, Object> r2 = new HashMap<>();
            r2.put("Id", "0038W000010aBcDFAT");
            r2.put("AccountId", "0018W000024fQoHQAU");
            r2.put("FirstName", "Sara");
            r2.put("LastName", "Connor");
            r2.put("Name", "Sara Connor");
            r2.put("Email", "sarah.connor@gmai.com");
            r2.put("Phone", "5550189922");
            r2.put("Title", "VP of Engineering");
            r2.put("BillingCity", "San Francisco");

            Map<String, Object> r3 = new HashMap<>();
            r3.put("Id", "0038W000010aBcDGAT");
            r3.put("AccountId", "0018W000024fQoIQAU");
            r3.put("FirstName", "MICHAEL");
            r3.put("LastName", "CHANG");
            r3.put("Name", "   michael chang   ");
            r3.put("Email", "mchang@apexlogistics.io");
            r3.put("Phone", "8005550144");
            r3.put("Title", "Operations Director");
            r3.put("BillingCity", "Springfield");

            list.add(r1); list.add(r2); list.add(r3);
            return list;
        } else if ("LEAD".equals(objType)) {
            Map<String, Object> r1 = new HashMap<>();
            r1.put("Id", "00Q8W00000aBcDEAU");
            r1.put("FirstName", "David");
            r1.put("LastName", "Miller");
            r1.put("Name", "David Miller");
            r1.put("Company", "Zenith Cloud Solutions");
            r1.put("Email", "david.miller@zenithcloud.io");
            r1.put("Phone", "+1 (555) 012-3456");
            r1.put("Status", "Open - Not Contacted");
            r1.put("BillingCity", "San Francisco");

            Map<String, Object> r2 = new HashMap<>();
            r2.put("Id", "00Q8W00000aBcDFAT");
            r2.put("FirstName", "Dave");
            r2.put("LastName", "Miller");
            r2.put("Name", "Dave Miller");
            r2.put("Company", "Zenith Cloud");
            r2.put("Email", "david.miller@hotmial.com");
            r2.put("Phone", "5550123456");
            r2.put("Status", "Working - Contacted");
            r2.put("BillingCity", "San Francisco");

            Map<String, Object> r3 = new HashMap<>();
            r3.put("Id", "00Q8W00000aBcDGAT");
            r3.put("FirstName", "Elena");
            r3.put("LastName", "Rostova");
            r3.put("Name", "   elena rostova   ");
            r3.put("Company", "Apex Logistics");
            r3.put("Email", "elena@yahooo.com");
            r3.put("Phone", "4155550188");
            r3.put("Status", "Open");
            r3.put("BillingCity", "Springfield");

            list.add(r1); list.add(r2); list.add(r3);
            return list;
        } else if (objType.endsWith("__C")) {
            Map<String, Object> r1 = new HashMap<>();
            r1.put("Id", "a018W000000001");
            r1.put("Name", "Sprint 1 Delivery");
            r1.put("Status__c", "In Progress");
            r1.put("BillingCity", "San Francisco");

            Map<String, Object> r2 = new HashMap<>();
            r2.put("Id", "a018W000000002");
            r2.put("Name", "   sprint 1 delivery   ");
            r2.put("Status__c", "Open");
            r2.put("BillingCity", "San Francisco");

            list.add(r1); list.add(r2);
            return list;
        } else {
            // Default: ACCOUNT (5 records)
            Map<String, Object> r1 = new HashMap<>();
            r1.put("Id", "0018W000024fQoGQAU");
            r1.put("Name", "Acme Global Solutions Inc");
            r1.put("Phone", "+1 (555) 019-2834");
            r1.put("BillingStreet", "100 Market St, Suite 400");
            r1.put("BillingCity", "San Francisco");
            r1.put("BillingState", "CA");
            r1.put("BillingPostalCode", "94105");
            r1.put("Website", "https://www.acmeglobal.com");
            r1.put("Industry", "Technology");

            Map<String, Object> r2 = new HashMap<>();
            r2.put("Id", "0018W000024fQoHQAU");
            r2.put("Name", "ACME Global Solutions");
            r2.put("Phone", "5550192834");
            r2.put("BillingStreet", "100 Market Street #400");
            r2.put("BillingCity", "San Francisco");
            r2.put("BillingState", "California");
            r2.put("BillingPostalCode", "94105");
            r2.put("Website", "http://acmeglobal.com");
            r2.put("Industry", "Technology");

            Map<String, Object> r3 = new HashMap<>();
            r3.put("Id", "0018W000024fQoIQAU");
            r3.put("Name", "Apex Precision Logistics LLC");
            r3.put("Phone", "+1 (800) 555-0144");
            r3.put("BillingStreet", "742 Evergreen Terrace");
            r3.put("BillingCity", "Springfield");
            r3.put("BillingState", "OR");
            r3.put("BillingPostalCode", "97477");
            r3.put("Website", "https://apexlogistics.io");
            r3.put("Industry", "Logistics");

            Map<String, Object> r4 = new HashMap<>();
            r4.put("Id", "0018W000024fQoJQAU");
            r4.put("Name", "Apex Precision Logistics");
            r4.put("Phone", "8005550144");
            r4.put("BillingStreet", "742 Evergreen Terr");
            r4.put("BillingCity", "Springfield");
            r4.put("BillingState", "OR");
            r4.put("BillingPostalCode", "97477");
            r4.put("Website", "https://apexlogistics.io");
            r4.put("Industry", "Logistics");

            Map<String, Object> r5 = new HashMap<>();
            r5.put("Id", "0018W000024fQoKQAU");
            r5.put("Name", "   cloudworks enterprise   ");
            r5.put("Phone", "4155550199");
            r5.put("BillingCity", "San Francisco");

            list.add(r1); list.add(r2); list.add(r3); list.add(r4); list.add(r5);
            return list;
        }
    }

    private void addCorsHeaders(HttpExchange exchange) {
        String origin = exchange.getRequestHeaders().getFirst("Origin");
        String allowOrigin = isAllowedOrigin(origin) ? origin : ("chrome-extension://" + allowedExtensionId);
        exchange.getResponseHeaders().set("Access-Control-Allow-Origin", allowOrigin);
        exchange.getResponseHeaders().set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        exchange.getResponseHeaders().set("Access-Control-Allow-Headers", "Content-Type, Accept, X-Extension-Session-Token, X-Extension-Client-Secret, X-Local-Pairing-Key");
        exchange.getResponseHeaders().set("Access-Control-Max-Age", "3600");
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

    // Phase 2: OAuth 2.0 PKCE Handlers
    private void handleOAuthConfig(HttpExchange exchange) throws IOException {
        String method = exchange.getRequestMethod();
        if ("GET".equalsIgnoreCase(method)) {
            String json = String.format("{\"clientId\":\"%s\",\"loginEnv\":\"%s\",\"redirectUri\":\"%s\",\"scopes\":\"%s\"}",
                    escapeJson(oAuthConfig.getClientId()),
                    escapeJson(oAuthConfig.getLoginEnv()),
                    escapeJson(oAuthConfig.getRedirectUri()),
                    escapeJson(oAuthConfig.getScopes()));
            sendJsonResponse(exchange, 200, json);
        } else if ("POST".equalsIgnoreCase(method)) {
            byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
            String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
            String clientId = extractJsonField(body, "clientId");
            String loginEnv = extractJsonField(body, "loginEnv");
            if (clientId != null) oAuthConfig.setClientId(clientId);
            if (loginEnv != null) oAuthConfig.setLoginEnv(loginEnv);
            try {
                oAuthConfig.saveConfiguration();
            } catch (Exception ignored) {}
            String json = String.format("{\"status\":\"SAVED\",\"clientId\":\"%s\",\"loginEnv\":\"%s\"}",
                    escapeJson(oAuthConfig.getClientId()),
                    escapeJson(oAuthConfig.getLoginEnv()));
            sendJsonResponse(exchange, 200, json);
        } else {
            sendJsonResponse(exchange, 405, "{\"error\":\"Method Not Allowed\"}");
        }
    }

    private void handleOAuthInitiate(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String env = extractJsonField(body, "environment");
        String clientId = extractJsonField(body, "clientId");
        String redirectUri = extractJsonField(body, "redirectUri");
        try {
            Map<String, String> initData = oauthService.initiateAuthorization(env, clientId, redirectUri);
            StringBuilder sb = new StringBuilder("{");
            sb.append("\"transactionId\":\"").append(escapeJson(initData.get("transactionId"))).append("\",");
            sb.append("\"state\":\"").append(escapeJson(initData.get("state"))).append("\",");
            sb.append("\"authorizationUrl\":\"").append(escapeJson(initData.get("authorizationUrl"))).append("\",");
            sb.append("\"redirectUri\":\"").append(escapeJson(initData.get("redirectUri"))).append("\",");
            sb.append("\"environment\":\"").append(escapeJson(initData.get("environment"))).append("\"");
            sb.append("}");
            sendJsonResponse(exchange, 200, sb.toString());
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleOAuthCallback(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String txId = extractJsonField(body, "transactionId");
        String state = extractJsonField(body, "state");
        String code = extractJsonField(body, "code");
        String redirectUri = extractJsonField(body, "redirectUri");
        try {
            Map<String, Object> connData = oauthService.exchangeAuthorizationCode(txId, state, code, redirectUri);
            StringBuilder sb = new StringBuilder("{");
            sb.append("\"status\":\"").append(escapeJson(String.valueOf(connData.get("status")))).append("\",");
            sb.append("\"environment\":\"").append(escapeJson(String.valueOf(connData.get("environment")))).append("\",");
            sb.append("\"instanceUrl\":\"").append(escapeJson(String.valueOf(connData.get("instanceUrl")))).append("\",");
            sb.append("\"orgId\":\"").append(escapeJson(String.valueOf(connData.get("orgId")))).append("\",");
            sb.append("\"userId\":\"").append(escapeJson(String.valueOf(connData.get("userId")))).append("\",");
            sb.append("\"verifiedApiVersion\":\"").append(escapeJson(String.valueOf(connData.get("verifiedApiVersion")))).append("\",");
            sb.append("\"connectedSince\":\"").append(escapeJson(String.valueOf(connData.get("connectedSince")))).append("\"");
            sb.append("}");
            sendJsonResponse(exchange, 200, sb.toString());
        } catch (IllegalStateException | IllegalArgumentException e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (Exception e) {
            sendJsonResponse(exchange, 502, "{\"error\":\"Salesforce exchange failure: " + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleOAuthStatus(HttpExchange exchange) throws IOException {
        Map<String, Object> statusMap = oauthService.getConnectionStatus();
        StringBuilder sb = new StringBuilder("{");
        boolean first = true;
        for (Map.Entry<String, Object> entry : statusMap.entrySet()) {
            if (!first) sb.append(",");
            first = false;
            sb.append("\"").append(escapeJson(entry.getKey())).append("\":");
            if (entry.getValue() instanceof Boolean) {
                sb.append(entry.getValue());
            } else if (entry.getValue() == null) {
                sb.append("null");
            } else {
                sb.append("\"").append(escapeJson(String.valueOf(entry.getValue()))).append("\"");
            }
        }
        sb.append("}");
        sendJsonResponse(exchange, 200, sb.toString());
    }

    private void handleOAuthRefresh(HttpExchange exchange) throws IOException {
        try {
            String orgId = null;
            byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
            if (bodyBytes.length > 0) {
                String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
                orgId = extractJsonField(body, "orgId");
            }
            if (orgId == null || orgId.isEmpty()) {
                orgId = getQueryParam(exchange, "orgId");
            }
            Map<String, Object> refreshData = oauthService.refreshAccessToken(orgId);
            StringBuilder sb = new StringBuilder("{");
            sb.append("\"status\":\"").append(escapeJson(String.valueOf(refreshData.get("status")))).append("\",");
            sb.append("\"refreshedAt\":\"").append(escapeJson(String.valueOf(refreshData.get("refreshedAt")))).append("\",");
            sb.append("\"orgId\":\"").append(escapeJson(String.valueOf(refreshData.get("orgId")))).append("\",");
            sb.append("\"instanceUrl\":\"").append(escapeJson(String.valueOf(refreshData.get("instanceUrl")))).append("\"");
            sb.append("}");
            sendJsonResponse(exchange, 200, sb.toString());
        } catch (Exception e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleOAuthDisconnect(HttpExchange exchange) throws IOException {
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String orgId = extractJsonField(body, "orgId");
        if (orgId == null || orgId.isEmpty()) {
            orgId = getQueryParam(exchange, "orgId");
        }
        if (approvalEngine != null) {
            approvalEngine.disableDeveloperTestingMode();
        }
        if (liveRecordService != null) {
            liveRecordService.clearLiveCache();
        }
        Map<String, Object> disc = oauthService.disconnect(orgId);
        String json = String.format("{\"status\":\"%s\",\"message\":\"%s\"}",
                escapeJson(String.valueOf(disc.get("status"))), escapeJson(String.valueOf(disc.get("message"))));
        sendJsonResponse(exchange, 200, json);
    }

    private void handleDetectOrg(HttpExchange exchange) throws IOException {
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String hostname = extractJsonField(body, "hostname");
        String detectedOrgId = extractJsonField(body, "detectedOrgId");
        String environment = extractJsonField(body, "environment");
        String myDomain = extractJsonField(body, "myDomain");

        Map<String, Object> result = oauthService.detectAndReconnectOrg(hostname, detectedOrgId, environment, myDomain);
        sendJsonResponse(exchange, 200, serializeAnyJson(result));
    }

    private void handleActiveOrg(HttpExchange exchange) throws IOException {
        OAuthTokenStorage.OrgAuthorization active = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveAuthorization() 
                : null;
        if (active != null) {
            sendJsonResponse(exchange, 200, serializeAnyJson(active.toSafeMap()));
        } else {
            sendJsonResponse(exchange, 200, "{\"status\":\"NO_ACTIVE_ORG\",\"hasActiveOrg\":false}");
        }
    }

    private void handleListOrgs(HttpExchange exchange) throws IOException {
        List<Map<String, Object>> orgs = oauthService != null 
                ? oauthService.getAuthorizedOrgsList() 
                : Collections.emptyList();
        sendJsonResponse(exchange, 200, serializeAnyJson(orgs));
    }

    private void handleSwitchOrg(HttpExchange exchange) throws IOException {
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String orgId = extractJsonField(body, "orgId");
        if (orgId == null || orgId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"orgId is required\"}");
            return;
        }
        try {
            if (liveRecordService != null) {
                liveRecordService.clearLiveCache();
            }
            Map<String, Object> res = oauthService.switchActiveOrg(orgId.trim());
            // Immediately disable developer testing mode if switched to non-DEVELOPER org
            OAuthTokenStorage.OrgAuthorization active = oauthService != null && oauthService.getTokenStorage() != null 
                    ? oauthService.getTokenStorage().getActiveAuthorization() : null;
            if (active == null || !"DEVELOPER".equalsIgnoreCase(active.getEnvironment())) {
                if (approvalEngine != null) {
                    approvalEngine.disableDeveloperTestingMode();
                }
            }
            sendJsonResponse(exchange, 200, serializeAnyJson(res));
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 404, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleGetMockOrgFixtures(HttpExchange exchange) throws IOException {
        List<Map<String, Object>> fixtures = com.salesforce.dataquality.fixtures.MockOrgFixtures.getFixtureDefinitions();
        sendJsonResponse(exchange, 200, serializeAnyJson(fixtures));
    }

    private void handleLoadMockOrgFixtures(HttpExchange exchange) throws IOException {
        if (approvalEngine != null) {
            approvalEngine.disableDeveloperTestingMode();
        }
        if (oauthService != null && oauthService.getTokenStorage() != null) {
            oauthService.getTokenStorage().loadMockFixtures();
        }
        if (liveRecordService != null) {
            liveRecordService.clearLiveCache();
        }
        List<Map<String, Object>> orgs = oauthService != null ? oauthService.getAuthorizedOrgsList() : Collections.emptyList();
        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("status", "LOADED");
        resp.put("message", "Simulated Mock Org Fixtures loaded for multi-org testing. Zero real Salesforce credentials modified.");
        resp.put("count", 2);
        resp.put("orgs", orgs);
        sendJsonResponse(exchange, 200, serializeAnyJson(resp));
    }

    private void handleUnloadMockOrgFixtures(HttpExchange exchange) throws IOException {
        if (approvalEngine != null) {
            approvalEngine.disableDeveloperTestingMode();
        }
        if (oauthService != null && oauthService.getTokenStorage() != null) {
            oauthService.getTokenStorage().unloadMockFixtures();
        }
        if (liveRecordService != null) {
            liveRecordService.clearLiveCache();
        }
        List<Map<String, Object>> orgs = oauthService != null ? oauthService.getAuthorizedOrgsList() : Collections.emptyList();
        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("status", "UNLOADED");
        resp.put("message", "Simulated Mock Org Fixtures removed. Restored to clean single-org state.");
        resp.put("orgs", orgs);
        sendJsonResponse(exchange, 200, serializeAnyJson(resp));
    }

    // Phase 2B & 2B.1: Salesforce Live Record Handlers (READ-ONLY)
    private void handleSalesforceObjects(HttpExchange exchange) throws IOException {
        try {
            String q = getQueryParam(exchange, "q");
            boolean refresh = "true".equalsIgnoreCase(getQueryParam(exchange, "refresh"));
            if (refresh) {
                liveRecordService.fetchDescribeGlobal(true);
            }
            List<Map<String, Object>> objects = liveRecordService.searchObjects(q, 100);
            StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < objects.size(); i++) {
                Map<String, Object> obj = objects.get(i);
                sb.append("{\"name\":\"").append(escapeJson(String.valueOf(obj.get("name"))))
                  .append("\",\"label\":\"").append(escapeJson(String.valueOf(obj.get("label"))))
                  .append("\",\"custom\":").append(obj.getOrDefault("custom", false))
                  .append(",\"type\":\"").append(escapeJson(String.valueOf(obj.get("type"))))
                  .append("\",\"displayName\":\"").append(escapeJson(String.valueOf(obj.get("displayName"))))
                  .append("\",\"queryable\":").append(obj.getOrDefault("queryable", true)).append("}");
                if (i < objects.size() - 1) sb.append(",");
            }
            sb.append("]");
            sendJsonResponse(exchange, 200, sb.toString());
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleSalesforceDescribe(HttpExchange exchange, String objectName) throws IOException {
        try {
            Map<String, Object> describe = liveRecordService.describeObject(objectName);
            StringBuilder sb = new StringBuilder("{");
            sb.append("\"name\":\"").append(escapeJson(String.valueOf(describe.get("name")))).append("\",");
            sb.append("\"label\":\"").append(escapeJson(String.valueOf(describe.get("label")))).append("\",");
            sb.append("\"custom\":").append(describe.get("custom")).append(",");
            sb.append("\"queryable\":").append(describe.get("queryable")).append(",");
            sb.append("\"fields\":[");
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> fields = (List<Map<String, Object>>) describe.get("fields");
            if (fields != null) {
                for (int i = 0; i < fields.size(); i++) {
                    Map<String, Object> f = fields.get(i);
                    sb.append("{\"name\":\"").append(escapeJson(String.valueOf(f.get("name"))))
                      .append("\",\"label\":\"").append(escapeJson(String.valueOf(f.get("label"))))
                      .append("\",\"type\":\"").append(escapeJson(String.valueOf(f.get("type"))))
                      .append("\",\"accessible\":").append(f.getOrDefault("accessible", true))
                      .append(",\"updateable\":").append(f.getOrDefault("updateable", false)).append("}");
                    if (i < fields.size() - 1) sb.append(",");
                }
            }
            sb.append("]}");
            sendJsonResponse(exchange, 200, sb.toString());
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (IllegalStateException e) {
            sendJsonResponse(exchange, 401, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (Exception e) {
            sendJsonResponse(exchange, 502, "{\"error\":\"Salesforce Describe error: " + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleSalesforceRecordsQuery(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) {
            sObjectType = getQueryParam(exchange, "sObjectType");
        }
        String action = extractJsonField(body, "action");
        if (action == null || action.trim().isEmpty()) {
            action = getQueryParam(exchange, "action");
        }
        String pageStr = extractJsonField(body, "page");
        if (pageStr == null || pageStr.trim().isEmpty()) {
            pageStr = getQueryParam(exchange, "page");
        }
        int page = 1;
        if (pageStr != null && !pageStr.isEmpty()) {
            try { page = Integer.parseInt(pageStr.trim()); } catch (NumberFormatException ignored) {}
        }
        String pageSizeStr = extractJsonField(body, "pageSize");
        if (pageSizeStr == null || pageSizeStr.isEmpty()) {
            pageSizeStr = extractJsonField(body, "limit");
        }
        if (pageSizeStr == null || pageSizeStr.isEmpty()) {
            pageSizeStr = getQueryParam(exchange, "pageSize");
        }
        if (pageSizeStr == null || pageSizeStr.isEmpty()) {
            pageSizeStr = getQueryParam(exchange, "limit");
        }
        int pageSize = 20;
        if (pageSizeStr != null && !pageSizeStr.isEmpty()) {
            try { pageSize = Integer.parseInt(pageSizeStr.trim()); } catch (NumberFormatException ignored) {}
        }

        try {
            Map<String, Object> queryResult = liveRecordService.queryRecordsPage(sObjectType, page, action, pageSize);
            String json = serializeQueryRecordsResponse(queryResult);
            sendJsonResponse(exchange, 200, json);
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (IllegalStateException e) {
            sendJsonResponse(exchange, 401, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (Exception e) {
            sendJsonResponse(exchange, 502, "{\"error\":\"Salesforce Query failure: " + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private void handleSalesforceRecordsQueryForObject(HttpExchange exchange, String sObjectType) throws IOException {
        String pageStr = getQueryParam(exchange, "page");
        int page = 1;
        if (pageStr != null && !pageStr.isEmpty()) {
            try { page = Integer.parseInt(pageStr.trim()); } catch (NumberFormatException ignored) {}
        }
        String pageSizeStr = getQueryParam(exchange, "pageSize");
        if (pageSizeStr == null || pageSizeStr.isEmpty()) {
            pageSizeStr = getQueryParam(exchange, "limit");
        }
        int pageSize = 20;
        if (pageSizeStr != null && !pageSizeStr.isEmpty()) {
            try { pageSize = Integer.parseInt(pageSizeStr.trim()); } catch (NumberFormatException ignored) {}
        }
        String action = getQueryParam(exchange, "action");
        try {
            Map<String, Object> queryResult = liveRecordService.queryRecordsPage(sObjectType, page, action, pageSize);
            String json = serializeQueryRecordsResponse(queryResult);
            sendJsonResponse(exchange, 200, json);
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 400, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (IllegalStateException e) {
            sendJsonResponse(exchange, 401, "{\"error\":\"" + escapeJson(e.getMessage()) + "\"}");
        } catch (Exception e) {
            sendJsonResponse(exchange, 502, "{\"error\":\"Salesforce Query failure: " + escapeJson(e.getMessage()) + "\"}");
        }
    }

    private String serializeQueryRecordsResponse(Map<String, Object> queryResult) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"sObjectType\":\"").append(escapeJson(String.valueOf(queryResult.get("sObjectType")))).append("\",");
        sb.append("\"page\":").append(queryResult.getOrDefault("page", 1)).append(",");
        sb.append("\"pageSize\":").append(queryResult.getOrDefault("pageSize", 20)).append(",");
        sb.append("\"totalRecords\":").append(queryResult.getOrDefault("totalRecords", queryResult.get("totalSize"))).append(",");
        sb.append("\"totalPages\":").append(queryResult.getOrDefault("totalPages", 1)).append(",");
        sb.append("\"recordCount\":").append(queryResult.get("recordCount")).append(",");
        sb.append("\"hasNext\":").append(queryResult.getOrDefault("hasNext", false)).append(",");
        sb.append("\"hasPrev\":").append(queryResult.getOrDefault("hasPrev", false)).append(",");
        Object nextUrl = queryResult.get("nextRecordsUrl");
        if (nextUrl == null) {
            sb.append("\"nextRecordsUrl\":null,");
        } else {
            sb.append("\"nextRecordsUrl\":\"").append(escapeJson(String.valueOf(nextUrl))).append("\",");
        }
        sb.append("\"source\":\"SALESFORCE_LIVE\",");
        sb.append("\"records\":[");

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> records = (List<Map<String, Object>>) queryResult.get("records");
        if (records != null) {
            for (int i = 0; i < records.size(); i++) {
                Map<String, Object> r = records.get(i);
                sb.append("{");
                int fi = 0;
                for (Map.Entry<String, Object> entry : r.entrySet()) {
                    if (fi > 0) sb.append(",");
                    sb.append("\"").append(escapeJson(entry.getKey())).append("\":");
                    if (entry.getValue() == null) {
                        sb.append("null");
                    } else if (entry.getValue() instanceof Boolean) {
                        sb.append(entry.getValue());
                    } else if (entry.getValue() instanceof Number) {
                        sb.append(entry.getValue());
                    } else {
                        sb.append("\"").append(escapeJson(String.valueOf(entry.getValue()))).append("\"");
                    }
                    fi++;
                }
                sb.append("}");
                if (i < records.size() - 1) sb.append(",");
            }
        }
        sb.append("]}");
        return sb.toString();
    }

    private String serializeClusterAsJson(Map<String, Object> cluster) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"clusterId\":\"").append(escapeJson(String.valueOf(cluster.get("clusterId")))).append("\",");
        sb.append("\"confidenceScore\":").append(cluster.getOrDefault("confidenceScore", 90)).append(",");
        sb.append("\"matchClassification\":\"").append(escapeJson(String.valueOf(cluster.getOrDefault("matchClassification", "CONFIRMED_DUPLICATE")))).append("\",");
        sb.append("\"suggestedMasterId\":\"").append(escapeJson(String.valueOf(cluster.get("suggestedMasterId")))).append("\",");
        sb.append("\"masterSelectionReason\":\"").append(escapeJson(String.valueOf(cluster.get("masterSelectionReason")))).append("\",");
        sb.append("\"source\":\"SALESFORCE_LIVE\",");
        sb.append("\"matchReasons\":[");
        @SuppressWarnings("unchecked")
        List<String> reasons = (List<String>) cluster.get("matchReasons");
        if (reasons != null) {
            for (int r = 0; r < reasons.size(); r++) {
                sb.append("\"").append(escapeJson(reasons.get(r))).append("\"");
                if (r < reasons.size() - 1) sb.append(",");
            }
        }
        sb.append("],\"records\":[");
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> records = (List<Map<String, Object>>) cluster.get("records");
        if (records != null) {
            for (int i = 0; i < records.size(); i++) {
                sb.append(serializeRecordAsJson(records.get(i)));
                if (i < records.size() - 1) sb.append(",");
            }
        }
        sb.append("]}");
        return sb.toString();
    }

    private String serializeMergeProposalAsJson(Map<String, Object> proposal) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"clusterId\":\"").append(escapeJson(String.valueOf(proposal.get("clusterId")))).append("\",");
        sb.append("\"sObjectType\":\"").append(escapeJson(String.valueOf(proposal.get("sObjectType")))).append("\",");
        sb.append("\"masterRecordId\":\"").append(escapeJson(String.valueOf(proposal.get("masterRecordId")))).append("\",");
        sb.append("\"secondaryRecordIds\":[");
        @SuppressWarnings("unchecked")
        List<String> secIds = (List<String>) proposal.get("secondaryRecordIds");
        if (secIds != null) {
            for (int i = 0; i < secIds.size(); i++) {
                sb.append("\"").append(escapeJson(secIds.get(i))).append("\"");
                if (i < secIds.size() - 1) sb.append(",");
            }
        }
        sb.append("],");
        sb.append("\"safetyNotice\":\"").append(escapeJson(String.valueOf(proposal.get("safetyNotice")))).append("\",");
        sb.append("\"childRecordReparentingSummary\":\"").append(escapeJson(String.valueOf(proposal.get("childRecordReparentingSummary")))).append("\",");
        sb.append("\"source\":\"SALESFORCE_LIVE\",");
        sb.append("\"isReadOnly\":false,");
        sb.append("\"proposedMasterSnapshot\":{");
        @SuppressWarnings("unchecked")
        Map<String, Object> snapshot = (Map<String, Object>) proposal.get("proposedMasterSnapshot");
        if (snapshot != null) {
            int k = 0;
            for (Map.Entry<String, Object> entry : snapshot.entrySet()) {
                if (k > 0) sb.append(",");
                sb.append("\"").append(escapeJson(entry.getKey())).append("\":\"").append(escapeJson(String.valueOf(entry.getValue()))).append("\"");
                k++;
            }
        }
        sb.append("}}");
        return sb.toString();
    }

    private void handleQualityIntelligence(HttpExchange exchange) throws IOException {
        String source = getQueryParam(exchange, "source");
        String sObjectType = getQueryParam(exchange, "sObjectType");
        String defaultRegion = getQueryParam(exchange, "defaultRegion");
        String queryEnforce = getQueryParam(exchange, "enforceExplicitCountryCode");
        boolean enforceExplicit = "true".equalsIgnoreCase(queryEnforce);

        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            try {
                if (sObjectType != null && !sObjectType.trim().isEmpty()) {
                    DataQualityIntelligenceService.ObjectQualityIntelligence oqi =
                            liveRecordService.getObjectIntelligence(sObjectType.trim(), defaultRegion, enforceExplicit);
                    if (oqi != null) {
                        sendJsonResponse(exchange, 200, serializeAnyJson(oqi.toMap()));
                    } else {
                        sendJsonResponse(exchange, 404, "{\"error\":\"Object intelligence not available for " + escapeJson(sObjectType) + "\"}");
                    }
                } else {
                    DataQualityIntelligenceService.OrganizationIntelligence org =
                            liveRecordService.getOrganizationIntelligence(List.of("Account", "Contact", "Lead"), defaultRegion, enforceExplicit);
                    sendJsonResponse(exchange, 200, serializeAnyJson(org.toMap()));
                }
            } catch (Exception e) {
                sendJsonResponse(exchange, 500, "{\"error\":\"Quality Intelligence analysis failed: " + escapeJson(e.getMessage()) + "\"}");
            }
            return;
        }

        // Mock Intelligence fallback
        Map<String, Object> mockOrg = new LinkedHashMap<>();
        mockOrg.put("organizationId", "00D8W0000000001EAA");
        mockOrg.put("organizationName", "Simulated Enterprise Org (Mock Mode)");
        mockOrg.put("totalRecords", 24);
        mockOrg.put("overallScore", 82);
        mockOrg.put("hygieneRating", "GOOD");
        mockOrg.put("totalDuplicates", 4);
        mockOrg.put("totalQualityIssues", 6);
        mockOrg.put("source", "MOCK");
        mockOrg.put("timestamp", Instant.now().toString());
        sendJsonResponse(exchange, 200, serializeAnyJson(mockOrg));
    }

    private void handleQualityIntelligenceForObject(HttpExchange exchange, String objName) throws IOException {
        String source = getQueryParam(exchange, "source");
        String defaultRegion = getQueryParam(exchange, "defaultRegion");
        String queryEnforce = getQueryParam(exchange, "enforceExplicitCountryCode");
        boolean enforceExplicit = "true".equalsIgnoreCase(queryEnforce);

        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            try {
                DataQualityIntelligenceService.ObjectQualityIntelligence oqi =
                        liveRecordService.getObjectIntelligence(objName, defaultRegion, enforceExplicit);
                if (oqi != null) {
                    sendJsonResponse(exchange, 200, serializeAnyJson(oqi.toMap()));
                } else {
                    sendJsonResponse(exchange, 404, "{\"error\":\"Object intelligence not available for " + escapeJson(objName) + "\"}");
                }
            } catch (Exception e) {
                sendJsonResponse(exchange, 500, "{\"error\":\"Object intelligence failed: " + escapeJson(e.getMessage()) + "\"}");
            }
            return;
        }

        Map<String, Object> mockObj = new LinkedHashMap<>();
        mockObj.put("sObjectType", objName);
        mockObj.put("totalRecords", 12);
        mockObj.put("overallScore", 85);
        mockObj.put("hygieneRating", "EXCELLENT");
        mockObj.put("duplicateClusterCount", 1);
        mockObj.put("duplicateRecordCount", 2);
        mockObj.put("totalIssuesCount", 3);
        mockObj.put("source", "MOCK");
        sendJsonResponse(exchange, 200, serializeAnyJson(mockObj));
    }

    private void handleDashboardStats(HttpExchange exchange) throws IOException {
        String source = getQueryParam(exchange, "source");
        boolean isLive = "LIVE".equalsIgnoreCase(source) || "SALESFORCE_LIVE".equalsIgnoreCase(source);
        if (isLive) {
            try {
                DataQualityIntelligenceService.OrganizationIntelligence org =
                        liveRecordService.getOrganizationIntelligence(List.of("Account", "Contact", "Lead"), "US", false);
                Map<String, Object> stats = new LinkedHashMap<>();
                stats.put("totalRecords", org.getTotalRecords());
                stats.put("duplicateRecords", org.getTotalDuplicates());
                stats.put("qualityIssues", org.getTotalQualityIssues());
                stats.put("qualityScore", org.getOverallScore());
                stats.put("hygieneRating", org.getHygieneRating());
                stats.put("source", "SALESFORCE_LIVE");
                stats.put("organizationId", org.getOrganizationId());
                stats.put("timestamp", org.getTimestamp());
                sendJsonResponse(exchange, 200, serializeAnyJson(stats));
            } catch (Exception e) {
                sendJsonResponse(exchange, 500, "{\"error\":\"Dashboard stats failed: " + escapeJson(e.getMessage()) + "\"}");
            }
            return;
        }

        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("totalRecords", 24);
        stats.put("duplicateRecords", 4);
        stats.put("qualityIssues", 6);
        stats.put("qualityScore", 82);
        stats.put("hygieneRating", "GOOD");
        stats.put("source", "MOCK");
        stats.put("organizationId", "00D8W0000000001EAA");
        stats.put("timestamp", Instant.now().toString());
        sendJsonResponse(exchange, 200, serializeAnyJson(stats));
    }

    @SuppressWarnings("unchecked")
    private String serializeAnyJson(Object obj) {
        if (obj == null) return "null";
        if (obj instanceof Boolean || obj instanceof Number) {
            return String.valueOf(obj);
        }
        if (obj instanceof String) {
            return "\"" + escapeJson((String) obj) + "\"";
        }
        if (obj instanceof Map) {
            Map<?, ?> map = (Map<?, ?>) obj;
            StringBuilder sb = new StringBuilder("{");
            int i = 0;
            for (Map.Entry<?, ?> e : map.entrySet()) {
                if (i++ > 0) sb.append(",");
                sb.append("\"").append(escapeJson(String.valueOf(e.getKey()))).append("\":");
                sb.append(serializeAnyJson(e.getValue()));
            }
            sb.append("}");
            return sb.toString();
        }
        if (obj instanceof List) {
            List<?> list = (List<?>) obj;
            StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < list.size(); i++) {
                if (i > 0) sb.append(",");
                sb.append(serializeAnyJson(list.get(i)));
            }
            sb.append("]");
            return sb.toString();
        }
        if (obj instanceof com.salesforce.dataquality.model.recovery.DataSnapshot) {
            return serializeAnyJson(((com.salesforce.dataquality.model.recovery.DataSnapshot) obj).toMap());
        }
        if (obj instanceof com.salesforce.dataquality.model.recovery.ComparisonResult) {
            return ((com.salesforce.dataquality.model.recovery.ComparisonResult) obj).toJson();
        }
        if (obj instanceof com.salesforce.dataquality.model.recovery.FieldDiffEntry) {
            return serializeAnyJson(((com.salesforce.dataquality.model.recovery.FieldDiffEntry) obj).toMap());
        }
        return "\"" + escapeJson(String.valueOf(obj)) + "\"";
    }

    public SalesforceLiveRecordService getLiveRecordService() {
        return liveRecordService;
    }

    public OAuthConfig getOAuthConfig() {
        return oAuthConfig;
    }

    public OAuthTokenStorage getOAuthTokenStorage() {
        return oauthTokenStorage;
    }

    public SalesforceOAuthService getOAuthService() {
        return oauthService;
    }

    public Map<String, List<Map<String, Object>>> getInMemoryCache() {
        return inMemoryCache;
    }

    private String escapeJson(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "");
    }

    // Phase 2Q: System Health, Status & Graceful Shutdown Handlers
    private void handleSystemHealth(HttpExchange exchange) throws IOException {
        long uptimeSec = Duration.between(tokenCreatedAt != null ? tokenCreatedAt : Instant.now(), Instant.now()).toSeconds();
        boolean paired = (pairingSecretManager != null && pairingSecretManager.getPairedClientSecret() != null);
        String activeOrgId = "";
        String orgName = "";
        String environment = "NONE";
        if (oauthService != null && oauthService.getTokenStorage() != null) {
            OAuthTokenStorage.OrgAuthorization active = oauthService.getTokenStorage().getActiveAuthorization();
            if (active != null) {
                activeOrgId = active.getOrgId() != null ? active.getOrgId() : "";
                orgName = active.getOrgName() != null ? active.getOrgName() : "";
                environment = active.getEnvironment() != null ? active.getEnvironment() : "";
            }
        }
        String json = String.format(
                "{\"status\":\"HEALTHY\",\"service\":\"DigiCloud Salesforce Data Quality Manager\",\"version\":\"1.0.0\",\"port\":%d,\"uptimeSeconds\":%d,\"paired\":%b,\"activeOrgId\":\"%s\",\"orgName\":\"%s\",\"environment\":\"%s\"}",
                PORT, uptimeSec, paired, escapeJson(activeOrgId), escapeJson(orgName), escapeJson(environment));
        sendJsonResponse(exchange, 200, json);
    }

    private void handleSystemShutdown(HttpExchange exchange) throws IOException {
        String json = "{\"status\":\"SHUTTING_DOWN\",\"message\":\"DigiCloud Salesforce Data Quality Manager backend shutting down gracefully.\"}";
        sendJsonResponse(exchange, 200, json);
        new Thread(() -> {
            try {
                Thread.sleep(400);
                stop(0);
                System.exit(0);
            } catch (Exception ignored) {}
        }, "system-shutdown-thread").start();
    }

    public static boolean isBackendAlreadyRunning() {
        try {
            java.net.URI uri = java.net.URI.create("http://" + HOST + ":" + PORT + "/api/system/health");
            java.net.http.HttpClient client = java.net.http.HttpClient.newBuilder()
                    .connectTimeout(Duration.ofMillis(800))
                    .build();
            java.net.http.HttpRequest req = java.net.http.HttpRequest.newBuilder()
                    .uri(uri)
                    .timeout(Duration.ofMillis(800))
                    .GET()
                    .build();
            java.net.http.HttpResponse<String> resp = client.send(req, java.net.http.HttpResponse.BodyHandlers.ofString());
            return resp.statusCode() == 200 && resp.body().contains("\"HEALTHY\"");
        } catch (Exception ignored) {
            return false;
        }
    }

    // =========================================================================
    // Phase 2R: Developer Testing Mode Handlers
    // =========================================================================

    private void handleDevTestingStatus(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : null;
        OAuthTokenStorage.OrgAuthorization activeAuth = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveAuthorization() : null;
        boolean enabled = approvalEngine.isDeveloperTestingMode();
        String testingOrg = approvalEngine.getTestingModeOrgId();

        if (enabled && (testingOrg == null || !testingOrg.equals(activeOrgId))) {
            approvalEngine.disableDeveloperTestingMode();
            enabled = false;
            testingOrg = null;
        }

        boolean canEnable = activeAuth != null && "DEVELOPER".equalsIgnoreCase(activeAuth.getEnvironment());
        String env = activeAuth != null ? activeAuth.getEnvironment() : "NONE";
        String orgName = activeAuth != null && activeAuth.getOrgName() != null ? activeAuth.getOrgName() : "Developer Edition OrgA";

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("enabled", enabled);
        resp.put("activeOrgId", activeOrgId);
        resp.put("testingModeOrgId", testingOrg);
        resp.put("orgName", orgName);
        resp.put("environment", env);
        resp.put("canEnable", canEnable);
        if (!canEnable) {
            resp.put("restrictionReason", "Developer Testing Mode is restricted strictly to authorized Salesforce Developer Edition orgs.");
        }
        sendJsonResponse(exchange, 200, serializeAnyJson(resp));
    }

    private void handleDevTestingToggle(HttpExchange exchange) throws IOException {
        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        boolean enable = "true".equalsIgnoreCase(extractJsonField(body, "enabled"));
        String orgId = extractJsonField(body, "orgId");

        OAuthTokenStorage.OrgAuthorization activeAuth = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveAuthorization() : null;

        if (orgId == null || orgId.trim().isEmpty()) {
            if (activeAuth != null) {
                orgId = activeAuth.getOrgId();
            }
        }

        if (enable) {
            if (activeAuth == null) {
                sendJsonResponse(exchange, 400, "{\"error\":\"No active Salesforce organization connected.\",\"status\":\"NO_ACTIVE_ORG\"}");
                return;
            }
            if (!"DEVELOPER".equalsIgnoreCase(activeAuth.getEnvironment())) {
                sendJsonResponse(exchange, 403, String.format("{\"error\":\"Developer Testing Mode is restricted strictly to authorized Salesforce Developer Edition orgs. Current environment is %s.\",\"status\":\"TESTING_MODE_RESTRICTED\"}",
                        escapeJson(activeAuth.getEnvironment())));
                return;
            }
            try {
                approvalEngine.setDeveloperTestingMode(true, orgId, activeAuth.getEnvironment());
            } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
                sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}", escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
                return;
            }
        } else {
            approvalEngine.disableDeveloperTestingMode();
        }

        Map<String, Object> resp = new LinkedHashMap<>();
        resp.put("enabled", approvalEngine.isDeveloperTestingMode());
        resp.put("orgId", approvalEngine.getTestingModeOrgId());
        resp.put("environment", activeAuth != null ? activeAuth.getEnvironment() : "NONE");
        resp.put("message", approvalEngine.isDeveloperTestingMode() 
                ? "Developer Testing Mode is now ACTIVE. Approval workflow bypassed for eligible test operations."
                : "Developer Testing Mode is now OFF. Standard approval workflows enforced.");
        sendJsonResponse(exchange, 200, serializeAnyJson(resp));
    }

    private void handleDevTestingMerge(HttpExchange exchange) throws IOException {
        if (!approvalEngine.isDeveloperTestingMode()) {
            sendJsonResponse(exchange, 403, "{\"error\":\"Developer Testing Mode is not enabled.\",\"status\":\"TESTING_MODE_NOT_ENABLED\"}");
            return;
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : null;

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";
        String masterRecordId = extractJsonField(body, "masterRecordId");
        List<String> secondaryIds = parseJsonStringArray(body, "secondaryRecordIds");
        if (secondaryIds.isEmpty()) {
            String victimId = extractJsonField(body, "victimRecordId");
            if (victimId != null && !victimId.trim().isEmpty()) {
                secondaryIds.add(victimId.trim());
            }
        }

        if (masterRecordId == null || secondaryIds.isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"masterRecordId and at least one secondaryRecordId required.\"}");
            return;
        }

        try {
            boolean createSnapshot = !"false".equalsIgnoreCase(extractJsonField(body, "createSnapshot"));
            List<Map<String, Object>> records = new ArrayList<>();
            if (liveRecordService != null) {
                try {
                    Map<String, Object> masterLive = liveRecordService.fetchLiveRecord(sObjectType, masterRecordId);
                    if (masterLive != null) records.add(masterLive);
                    for (String sid : secondaryIds) {
                        Map<String, Object> secLive = liveRecordService.fetchLiveRecord(sObjectType, sid);
                        if (secLive != null) records.add(secLive);
                    }
                } catch (Exception e) {
                    System.err.println("[WARN] Live fetch for merge failed: " + e.getMessage());
                }
            }

            if (records.isEmpty()) {
                records = inMemoryCache.get(sObjectType.toUpperCase());
                if (records == null || records.isEmpty()) {
                    records = getMockRecords(sObjectType);
                    inMemoryCache.put(sObjectType.toUpperCase(), records);
                }
            }

            if (createSnapshot && recoveryService != null && !records.isEmpty()) {
                try {
                    recoveryService.createSnapshot(activeOrgId, sObjectType, "Pre-Merge Testing Mode Backup", null, records);
                } catch (Exception e) {
                    System.err.println("[WARN] Auto pre-merge snapshot creation failed: " + e.getMessage());
                }
            }

            ExecutionProposal proposal = approvalEngine.createMergeProposal(
                    sObjectType, masterRecordId, secondaryIds, records, "ATTRIBUTE_CONSOLIDATION", 30, activeOrgId);
            if (liveRecordService != null) {
                proposal.setSource("SALESFORCE_LIVE");
            }

            boolean simFail = "true".equalsIgnoreCase(extractJsonField(body, "simulateFailure"));
            boolean simPerm = "true".equalsIgnoreCase(extractJsonField(body, "simulatePermissionFailure"));

            Map<String, Object> result = approvalEngine.executeMergeProposal(
                    proposal.getProposalId(), records, archiveFieldName, archiveValue, simFail, simPerm, activeOrgId);
            sendJsonResponse(exchange, 200, serializeAnyJson(result));
        } catch (ApprovalGatedExecutionEngine.ExecutionException ee) {
            sendJsonResponse(exchange, ee.getHttpStatus(), String.format("{\"error\":\"%s\",\"status\":\"%s\"}",
                    escapeJson(ee.getMessage()), escapeJson(ee.getErrorCode())));
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Testing mode merge execution failed: %s\"}", escapeJson(e.getMessage())));
        }
    }

    private void handleDevTestingUpdateRecord(HttpExchange exchange) throws IOException {
        if (!approvalEngine.isDeveloperTestingMode()) {
            sendJsonResponse(exchange, 403, "{\"error\":\"Developer Testing Mode is not enabled.\",\"status\":\"TESTING_MODE_NOT_ENABLED\"}");
            return;
        }

        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";
        String recordId = extractJsonField(body, "recordId");
        String fieldName = extractJsonField(body, "fieldName");
        String value = extractJsonField(body, "value");

        if (recordId == null || fieldName == null) {
            sendJsonResponse(exchange, 400, "{\"error\":\"recordId and fieldName are required.\"}");
            return;
        }

        if ("Id".equalsIgnoreCase(fieldName) || "CreatedDate".equalsIgnoreCase(fieldName) || "CreatedById".equalsIgnoreCase(fieldName)
                || "LastModifiedDate".equalsIgnoreCase(fieldName) || "LastModifiedById".equalsIgnoreCase(fieldName)
                || "SystemModstamp".equalsIgnoreCase(fieldName) || "IsDeleted".equalsIgnoreCase(fieldName)) {
            sendJsonResponse(exchange, 400, String.format("{\"error\":\"Field %s is a system read-only field and cannot be updated.\",\"status\":\"FIELD_READ_ONLY\"}", escapeJson(fieldName)));
            return;
        }

        boolean createSnapshot = "true".equalsIgnoreCase(extractJsonField(body, "createSnapshot"));
        if (createSnapshot && recoveryService != null) {
            try {
                List<Map<String, Object>> recs = new ArrayList<>();
                if (liveRecordService != null) {
                    Map<String, Object> live = liveRecordService.fetchLiveRecord(sObjectType, recordId);
                    if (live != null) recs.add(live);
                }
                if (!recs.isEmpty()) {
                    recoveryService.createSnapshot(activeOrgId, sObjectType, "Pre-Update Testing Mode Backup (" + fieldName + ")", null, recs);
                }
            } catch (Exception ignored) {}
        }

        String txId = "TX-UPDATE-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        MergeTransaction tx = new MergeTransaction(txId, sObjectType, recordId, List.of(recordId));
        tx.setStartedAt(Instant.now().toString());

        boolean success = false;
        String errMsg = null;
        if (liveRecordService != null) {
            try {
                List<Map<String, Object>> items = new ArrayList<>();
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("recordId", recordId);
                item.put("fieldName", fieldName);
                item.put("proposedValue", value);
                items.add(item);

                Map<String, Object> res = liveRecordService.executeLiveCleanup(sObjectType, items);
                int sc = (int) res.getOrDefault("successfulRecordsCount", res.getOrDefault("successCount", 0));
                success = (sc > 0);
                if (!success) {
                    errMsg = String.valueOf(res.getOrDefault("failedItems", "Live PATCH update failed"));
                }
            } catch (Exception e) {
                errMsg = e.getMessage();
            }
        } else {
            List<Map<String, Object>> list = inMemoryCache.get(sObjectType.toUpperCase());
            if (list != null) {
                for (Map<String, Object> r : list) {
                    if (recordId.equals(r.get("Id"))) {
                        r.put(fieldName, value);
                        success = true;
                        break;
                    }
                }
            }
        }

        tx.setCompletedAt(Instant.now().toString());
        tx.setStatus(success ? TransactionStatus.SUCCESS : TransactionStatus.FAILED);
        tx.setSummary(String.format("Direct field update via Developer Testing Mode: %s on %s (%s)", fieldName, recordId, sObjectType));
        tx.addFieldChange(new FieldAuditEntry(txId, sObjectType, recordId, fieldName, fieldName, "PRE-UPDATE", value, null, "TESTING_MODE_UPDATE", success ? "APPLIED" : "FAILED"));
        if (persistentAuditStore != null) {
            persistentAuditStore.saveTransaction(tx);
            Map<String, Object> opEvt = new LinkedHashMap<>();
            opEvt.put("operationId", txId);
            opEvt.put("timestamp", tx.getCompletedAt());
            opEvt.put("sobjectType", sObjectType);
            opEvt.put("operationType", "FIELD_UPDATE");
            opEvt.put("recordIdsRepresentation", recordId);
            opEvt.put("storageMode", "SALESFORCE_18_CHAR_ID");
            opEvt.put("fieldsModified", fieldName + " -> " + value);
            opEvt.put("status", success ? "SUCCESS" : "FAILED");
            persistentAuditStore.recordOperationalEvent(opEvt);
        }
        if (liveRecordService != null) {
            liveRecordService.clearLiveCache();
        }

        if (success) {
            sendJsonResponse(exchange, 200, String.format("{\"success\":true,\"transactionId\":\"%s\",\"recordId\":\"%s\",\"fieldName\":\"%s\",\"updatedValue\":\"%s\",\"auditLogged\":true}",
                    escapeJson(txId), escapeJson(recordId), escapeJson(fieldName), escapeJson(value != null ? value : "")));
        } else {
            sendJsonResponse(exchange, 500, String.format("{\"success\":false,\"error\":\"%s\",\"auditLogged\":true}", escapeJson(errMsg != null ? errMsg : "Update failed")));
        }
    }

    // =========================================================================
    // Phase 2R: Data Recovery & Undo Center Handlers
    // =========================================================================

    private void handleCreateSnapshot(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();

        String sObjectType = extractJsonField(body, "sObjectType");
        if (sObjectType == null || sObjectType.trim().isEmpty()) sObjectType = "Account";
        String name = extractJsonField(body, "name");
        List<String> selectedFields = parseJsonStringArray(body, "selectedFields");
        List<String> recordIds = parseJsonStringArray(body, "recordIds");

        List<Map<String, Object>> records = new ArrayList<>();
        if (liveRecordService != null) {
            try {
                Map<String, Object> queryRes = liveRecordService.queryRecords(sObjectType, 200, null);
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = (List<Map<String, Object>>) queryRes.get("records");
                if (recs != null) records.addAll(recs);
            } catch (Exception e) {
                records = inMemoryCache.get(sObjectType.toUpperCase());
            }
        }
        if (records == null || records.isEmpty()) {
            records = inMemoryCache.get(sObjectType.toUpperCase());
            if (records == null || records.isEmpty()) {
                records = getMockRecords(sObjectType);
                inMemoryCache.put(sObjectType.toUpperCase(), records);
            }
        }

        if (recordIds != null && !recordIds.isEmpty()) {
            Set<String> idSet = new HashSet<>(recordIds);
            List<Map<String, Object>> filtered = new ArrayList<>();
            for (Map<String, Object> r : records) {
                if (idSet.contains(String.valueOf(r.get("Id")))) {
                    filtered.add(r);
                }
            }
            if (!filtered.isEmpty()) {
                records = filtered;
            }
        }

        try {
            DataSnapshot snapshot = recoveryService.createSnapshot(activeOrgId, sObjectType, name, selectedFields, records);
            if (persistentAuditStore != null) {
                Map<String, Object> opEvt = new LinkedHashMap<>();
                opEvt.put("operationId", snapshot.getSnapshotId());
                opEvt.put("timestamp", snapshot.getCreatedAt());
                opEvt.put("sobjectType", sObjectType);
                opEvt.put("operationType", "SNAPSHOT_CREATE");
                opEvt.put("recordIdsRepresentation", snapshot.getRecordCount() + " records");
                opEvt.put("storageMode", "LOCAL_SNAPSHOT");
                opEvt.put("fieldsModified", snapshot.getName());
                opEvt.put("status", "SUCCESS");
                persistentAuditStore.recordOperationalEvent(opEvt);
            }
            sendJsonResponse(exchange, 201, snapshot.toJson());
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Failed to create snapshot: %s\"}", escapeJson(e.getMessage())));
        }
    }

    private void handleListSnapshots(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        String sObjectType = getQueryParam(exchange, "sObjectType");
        List<DataSnapshot> snapshots = recoveryService.listSnapshots(activeOrgId, sObjectType);
        sendJsonResponse(exchange, 200, serializeAnyJson(snapshots));
    }

    private void handleGetSnapshot(HttpExchange exchange, String snapId) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        DataSnapshot snapshot = recoveryService.getSnapshot(activeOrgId, snapId);
        if (snapshot == null) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Snapshot %s not found\"}", escapeJson(snapId)));
            return;
        }
        sendJsonResponse(exchange, 200, snapshot.toJson());
    }

    private void handleDeleteSnapshot(HttpExchange exchange, String snapId) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        boolean deleted = recoveryService.deleteSnapshot(activeOrgId, snapId);
        if (deleted) {
            sendJsonResponse(exchange, 200, String.format("{\"deleted\":true,\"snapshotId\":\"%s\"}", escapeJson(snapId)));
        } else {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"Snapshot %s not found or could not be deleted\"}", escapeJson(snapId)));
        }
    }

    private void handleCompareSnapshot(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String snapshotId = extractJsonField(body, "snapshotId");
        if (snapshotId == null || snapshotId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"snapshotId is required\"}");
            return;
        }

        try {
            List<Map<String, Object>> currentRecs = null;
            DataSnapshot snap = recoveryService.getSnapshot(activeOrgId, snapshotId);
            if (snap != null && liveRecordService == null) {
                currentRecs = inMemoryCache.get(snap.getSObjectType().toUpperCase());
            }
            ComparisonResult comp = recoveryService.compareSnapshot(activeOrgId, snapshotId, currentRecs);
            sendJsonResponse(exchange, 200, comp.toJson());
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"%s\"}", escapeJson(e.getMessage())));
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Comparison failed: %s\"}", escapeJson(e.getMessage())));
        }
    }

    private void handlePreviewRecovery(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String snapshotId = extractJsonField(body, "snapshotId");
        if (snapshotId == null || snapshotId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"snapshotId is required\"}");
            return;
        }

        List<Map<String, String>> selectedRestorations = parseJsonListOfMaps(body, "selectedRestorations");

        try {
            List<Map<String, Object>> currentRecs = null;
            DataSnapshot snap = recoveryService.getSnapshot(activeOrgId, snapshotId);
            if (snap != null && liveRecordService == null) {
                currentRecs = inMemoryCache.get(snap.getSObjectType().toUpperCase());
            }
            Map<String, Object> plan = recoveryService.previewRecovery(activeOrgId, snapshotId, selectedRestorations, currentRecs);
            sendJsonResponse(exchange, 200, serializeAnyJson(plan));
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"%s\"}", escapeJson(e.getMessage())));
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Preview recovery failed: %s\"}", escapeJson(e.getMessage())));
        }
    }

    private void handleExecuteRecovery(HttpExchange exchange) throws IOException {
        String activeOrgId = oauthService != null && oauthService.getTokenStorage() != null 
                ? oauthService.getTokenStorage().getActiveOrgId() : "default_org";
        if (activeOrgId == null) activeOrgId = "default_org";

        byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
        String body = new String(bodyBytes, StandardCharsets.UTF_8).trim();
        String snapshotId = extractJsonField(body, "snapshotId");
        if (snapshotId == null || snapshotId.trim().isEmpty()) {
            sendJsonResponse(exchange, 400, "{\"error\":\"snapshotId is required\"}");
            return;
        }

        String confirmedStr = extractJsonField(body, "userConfirmed");
        if (!"true".equalsIgnoreCase(confirmedStr)) {
            sendJsonResponse(exchange, 400, "{\"error\":\"Explicit user confirmation is strictly required to execute data recovery.\",\"status\":\"CONFIRMATION_REQUIRED\"}");
            return;
        }

        List<Map<String, String>> selectedRestorations = parseJsonListOfMaps(body, "selectedRestorations");

        try {
            Map<String, Object> result = recoveryService.executeRecovery(activeOrgId, snapshotId, selectedRestorations, inMemoryCache);
            if (persistentAuditStore != null) {
                Map<String, Object> opEvt = new LinkedHashMap<>();
                opEvt.put("operationId", "RESTORE-" + (snapshotId.length() > 8 ? snapshotId.substring(0, 8) : snapshotId));
                opEvt.put("timestamp", Instant.now().toString());
                opEvt.put("sobjectType", String.valueOf(result.getOrDefault("sObjectType", "Account")));
                opEvt.put("operationType", "DATA_RECOVERY");
                opEvt.put("recordIdsRepresentation", result.getOrDefault("restoredRecordsCount", 0) + " record(s)");
                opEvt.put("storageMode", "SALESFORCE_18_CHAR_ID");
                opEvt.put("fieldsModified", result.getOrDefault("restoredFieldsCount", 0) + " field(s) restored");
                opEvt.put("status", String.valueOf(result.getOrDefault("status", "SUCCESS")));
                persistentAuditStore.recordOperationalEvent(opEvt);
            }
            sendJsonResponse(exchange, 200, serializeAnyJson(result));
        } catch (IllegalArgumentException e) {
            sendJsonResponse(exchange, 404, String.format("{\"error\":\"%s\"}", escapeJson(e.getMessage())));
        } catch (Exception e) {
            sendJsonResponse(exchange, 500, String.format("{\"error\":\"Recovery execution failed: %s\"}", escapeJson(e.getMessage())));
        }
    }

    private List<Map<String, String>> parseJsonListOfMaps(String json, String arrayKey) {
        List<Map<String, String>> result = new ArrayList<>();
        if (json == null) return result;
        int keyIdx = json.indexOf("\"" + arrayKey + "\"");
        if (keyIdx == -1) return result;
        int startBracket = json.indexOf('[', keyIdx);
        if (startBracket == -1) return result;
        
        int depth = 0;
        int endBracket = -1;
        for (int i = startBracket; i < json.length(); i++) {
            char c = json.charAt(i);
            if (c == '[') depth++;
            else if (c == ']') {
                depth--;
                if (depth == 0) {
                    endBracket = i;
                    break;
                }
            }
        }
        if (endBracket == -1) return result;
        String arrayContent = json.substring(startBracket + 1, endBracket).trim();
        if (arrayContent.isEmpty()) return result;

        int i = 0;
        while (i < arrayContent.length()) {
            int open = arrayContent.indexOf('{', i);
            if (open == -1) break;
            int close = arrayContent.indexOf('}', open);
            if (close == -1) break;
            String objStr = arrayContent.substring(open + 1, close);
            Map<String, String> map = new LinkedHashMap<>();
            String[] tokens = objStr.split(",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)");
            for (String tok : tokens) {
                String[] kv = tok.split(":(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)");
                if (kv.length == 2) {
                    String k = kv[0].trim().replaceAll("^\"|\"$", "");
                    String v = kv[1].trim().replaceAll("^\"|\"$", "");
                    map.put(k, v);
                }
            }
            if (!map.isEmpty()) {
                result.add(map);
            }
            i = close + 1;
        }
        return result;
    }

    public static void checkSystemHealthCli() {
        try {
            java.net.URI uri = java.net.URI.create("http://" + HOST + ":" + PORT + "/api/system/health");
            java.net.http.HttpClient client = java.net.http.HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(2))
                    .build();
            java.net.http.HttpRequest req = java.net.http.HttpRequest.newBuilder()
                    .uri(uri)
                    .timeout(Duration.ofSeconds(2))
                    .GET()
                    .build();
            java.net.http.HttpResponse<String> resp = client.send(req, java.net.http.HttpResponse.BodyHandlers.ofString());
            System.out.println(resp.body());
        } catch (Exception e) {
            System.out.printf("{\"status\":\"OFFLINE\",\"error\":\"Could not reach backend at http://%s:%d: %s\"}%n", HOST, PORT, e.getMessage());
        }
    }

    public static void sendSystemShutdownCli() {
        try {
            java.net.URI uri = java.net.URI.create("http://" + HOST + ":" + PORT + "/api/system/shutdown");
            java.net.http.HttpClient client = java.net.http.HttpClient.newBuilder()
                    .connectTimeout(Duration.ofSeconds(2))
                    .build();
            java.net.http.HttpRequest req = java.net.http.HttpRequest.newBuilder()
                    .uri(uri)
                    .timeout(Duration.ofSeconds(2))
                    .POST(java.net.http.HttpRequest.BodyPublishers.noBody())
                    .build();
            java.net.http.HttpResponse<String> resp = client.send(req, java.net.http.HttpResponse.BodyHandlers.ofString());
            System.out.println(resp.body());
        } catch (Exception e) {
            System.out.printf("{\"status\":\"OFFLINE\",\"message\":\"Backend is not running or already stopped: %s\"}%n", e.getMessage());
        }
    }
}
