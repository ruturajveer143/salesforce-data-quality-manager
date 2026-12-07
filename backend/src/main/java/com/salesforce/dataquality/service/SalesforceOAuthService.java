package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.PkceUtil;
import com.salesforce.dataquality.algorithm.SalesforceDomainUtil;
import com.salesforce.dataquality.config.OAuthConfig;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Salesforce OAuth 2.0 Authorization Code Grant + PKCE Service.
 * Implements RFC 7636 Public Client flow:
 * - NO Consumer Secret sent or required.
 * - S256 Code Challenge.
 * - Single-use pending transactions with 300s TTL.
 * - Read-only API verification (/services/data/) on successful connection.
 */
public class SalesforceOAuthService {

    public static final long TRANSACTION_TTL_SECONDS = 300; // 5 minutes

    private final OAuthConfig oAuthConfig;
    private final OAuthTokenStorage tokenStorage;
    private final HttpTransport transport;

    @FunctionalInterface
    public interface HttpTransport {
        HttpResponse<String> send(HttpRequest request) throws IOException, InterruptedException;
    }

    // Short-lived pending authorization transactions: txId -> PendingTransaction
    private final Map<String, PendingTransaction> pendingTransactions = new ConcurrentHashMap<>();
    private volatile String lastTokenExchangeRequestBody;

    public String getLastTokenExchangeRequestBody() {
        return lastTokenExchangeRequestBody;
    }

    public static class PendingTransaction {
        private final String transactionId;
        private final String state;
        private final String codeVerifier;
        private final String redirectUri;
        private final String environment;
        private final Instant createdAt;

        public PendingTransaction(String transactionId, String state, String codeVerifier, String redirectUri, String environment) {
            this.transactionId = transactionId;
            this.state = state;
            this.codeVerifier = codeVerifier;
            this.redirectUri = redirectUri;
            this.environment = environment;
            this.createdAt = Instant.now();
        }

        public String getTransactionId() { return transactionId; }
        public String getState() { return state; }
        public String getCodeVerifier() { return codeVerifier; }
        public String getRedirectUri() { return redirectUri; }
        public String getEnvironment() { return environment; }
        public Instant getCreatedAt() { return createdAt; }

        public boolean isExpired() {
            return Instant.now().isAfter(createdAt.plusSeconds(TRANSACTION_TTL_SECONDS));
        }
    }

    public SalesforceOAuthService() {
        this(new OAuthConfig(), new OAuthTokenStorage(), (HttpTransport) null);
    }

    public SalesforceOAuthService(OAuthConfig oAuthConfig, OAuthTokenStorage tokenStorage) {
        this(oAuthConfig, tokenStorage, (HttpTransport) null);
    }

    public SalesforceOAuthService(OAuthConfig oAuthConfig, OAuthTokenStorage tokenStorage, HttpTransport transport) {
        this.oAuthConfig = oAuthConfig != null ? oAuthConfig : new OAuthConfig();
        this.tokenStorage = tokenStorage != null ? tokenStorage : new OAuthTokenStorage();
        this.transport = transport;
    }

    public HttpTransport getEffectiveTransport() {
        if (this.transport != null) {
            return this.transport;
        }
        return defaultTransport(HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(10))
                .build());
    }

    private static HttpTransport defaultTransport(HttpClient client) {
        return req -> client.send(req, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
    }

    /**
     * Purges expired pending transactions.
     */
    public void purgeExpiredTransactions() {
        pendingTransactions.entrySet().removeIf(entry -> entry.getValue().isExpired());
    }

    /**
     * Phase 2C: Initiates OAuth authorization flow by generating PKCE verifier, challenge, state,
     * binding to a single-use pending transaction, and assembling the Salesforce authorize URL.
     */
    public Map<String, String> initiateAuthorization(String env, String clientId, String redirectUri) {
        purgeExpiredTransactions();

        // Optional update of config
        if (clientId != null && !clientId.trim().isEmpty()) {
            oAuthConfig.setClientId(clientId.trim());
        }
        if (env != null && !env.trim().isEmpty()) {
            oAuthConfig.setLoginEnv(env.trim());
        }
        if (redirectUri != null && !redirectUri.trim().isEmpty()) {
            oAuthConfig.setRedirectUri(redirectUri.trim());
        }

        String effectiveClientId = oAuthConfig.getClientId();
        if (effectiveClientId == null || effectiveClientId.trim().isEmpty()) {
            throw new IllegalArgumentException("Salesforce Consumer Key (Client ID) is not configured.");
        }

        String effectiveRedirectUri = oAuthConfig.getRedirectUri();
        if (!OAuthConfig.DEFAULT_REDIRECT_URI.equals(effectiveRedirectUri)) {
            // Verify exact match
            throw new IllegalArgumentException("Invalid redirect URI. Expected: " + OAuthConfig.DEFAULT_REDIRECT_URI);
        }

        String codeVerifier = PkceUtil.generateCodeVerifier();
        String codeChallenge = PkceUtil.generateCodeChallenge(codeVerifier);
        String state = PkceUtil.generateState();
        String transactionId = UUID.randomUUID().toString();

        PendingTransaction tx = new PendingTransaction(
                transactionId,
                state,
                codeVerifier,
                effectiveRedirectUri,
                oAuthConfig.getLoginEnv()
        );
        pendingTransactions.put(transactionId, tx);

        // Build authorization URL
        StringBuilder authUrl = new StringBuilder();
        authUrl.append(oAuthConfig.getAuthorizeUrl());
        authUrl.append("?response_type=code");
        authUrl.append("&client_id=").append(urlEncode(effectiveClientId));
        authUrl.append("&redirect_uri=").append(urlEncode(effectiveRedirectUri));
        authUrl.append("&state=").append(urlEncode(state));
        authUrl.append("&code_challenge=").append(urlEncode(codeChallenge));
        authUrl.append("&code_challenge_method=S256");
        authUrl.append("&scope=").append(urlEncode(oAuthConfig.getScopes()));

        Map<String, String> result = new LinkedHashMap<>();
        result.put("transactionId", transactionId);
        result.put("state", state);
        result.put("authorizationUrl", authUrl.toString());
        result.put("redirectUri", effectiveRedirectUri);
        result.put("environment", oAuthConfig.getLoginEnv());
        return result;
    }

    /**
     * Phase 2C / 2D: Exchanges authorization code for tokens, enforces single-use transaction,
     * validates state, encrypts refresh token, stores volatile access token, and verifies read-only API access.
     */
    public Map<String, Object> exchangeAuthorizationCode(String transactionId, String state, String code, String redirectUri) throws Exception {
        if (transactionId == null || transactionId.trim().isEmpty()) {
            throw new IllegalArgumentException("transactionId is required");
        }
        if (code == null || code.trim().isEmpty()) {
            throw new IllegalArgumentException("Authorization code is required");
        }
        if (state == null || state.trim().isEmpty()) {
            throw new IllegalArgumentException("OAuth state parameter is required");
        }

        // 1. Atomically consume pending transaction (enforces single-use & prevents replay)
        PendingTransaction tx = pendingTransactions.remove(transactionId.trim());
        if (tx == null) {
            throw new IllegalStateException("OAuth transaction not found or already consumed (replay detected)");
        }

        // 2. Validate TTL
        if (tx.isExpired()) {
            throw new IllegalStateException("OAuth transaction expired (> " + TRANSACTION_TTL_SECONDS + " seconds)");
        }

        // 3. Constant-time state validation
        byte[] expectedStateBytes = tx.getState().getBytes(StandardCharsets.UTF_8);
        byte[] actualStateBytes = state.trim().getBytes(StandardCharsets.UTF_8);
        if (!MessageDigest.isEqual(expectedStateBytes, actualStateBytes)) {
            throw new IllegalStateException("Invalid or mismatched OAuth state parameter");
        }

        // 4. Validate redirect URI
        String expectedRedirect = tx.getRedirectUri();
        if (redirectUri != null && !redirectUri.trim().isEmpty() && !expectedRedirect.equals(redirectUri.trim())) {
            throw new IllegalStateException("Redirect URI mismatch between initiate and callback");
        }

        // 5. Construct token exchange POST request (STRICTLY NO client_secret)
        String clientId = oAuthConfig.getClientId();
        String formBody = "grant_type=authorization_code" +
                "&code=" + urlEncode(code.trim()) +
                "&client_id=" + urlEncode(clientId) +
                "&redirect_uri=" + urlEncode(expectedRedirect) +
                "&code_verifier=" + urlEncode(tx.getCodeVerifier());
        this.lastTokenExchangeRequestBody = formBody;

        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create(oAuthConfig.getTokenUrl()))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .header("Accept", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(formBody, StandardCharsets.UTF_8))
                .build();

        HttpResponse<String> response = getEffectiveTransport().send(request);
        int statusCode = response.statusCode();
        String responseBody = response.body();

        if (statusCode != 200) {
            String errorMsg = extractJsonString(responseBody, "error_description");
            if (errorMsg == null) errorMsg = extractJsonString(responseBody, "error");
            if (errorMsg == null) errorMsg = "HTTP " + statusCode + " token exchange failed";
            throw new IllegalStateException("Salesforce token exchange error: " + errorMsg);
        }

        // 6. Parse response (access_token, refresh_token, instance_url, id)
        String accessToken = extractJsonString(responseBody, "access_token");
        String refreshToken = extractJsonString(responseBody, "refresh_token");
        String instanceUrl = extractJsonString(responseBody, "instance_url");
        String idUrl = extractJsonString(responseBody, "id");

        if (accessToken == null || accessToken.trim().isEmpty()) {
            throw new IllegalStateException("Salesforce response missing access_token");
        }

        // Validate instanceUrl (must be valid HTTPS and not loopback/private)
        validateInstanceUrl(instanceUrl);

        // Extract Org ID and User ID from identity URL (e.g. https://login.salesforce.com/id/00D.../005...)
        String orgId = extractFromIdUrl(idUrl, 1);
        String userId = extractFromIdUrl(idUrl, 2);

        // 7. Store encrypted refresh token and metadata in multi-org storage
        String env = SalesforceDomainUtil.classifyEnvironment(instanceUrl);
        if (oAuthConfig.getLoginEnv() != null && !oAuthConfig.getLoginEnv().isEmpty()) {
            if ("SANDBOX".equalsIgnoreCase(oAuthConfig.getLoginEnv())) env = "SANDBOX";
        }
        OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(orgId, instanceUrl, env);
        auth.setUserId(userId);
        if (refreshToken != null && !refreshToken.trim().isEmpty()) {
            auth.setEncryptedRefreshToken(tokenStorage.encrypt(refreshToken.trim()));
        }

        // 8. Store access token strictly in volatile RAM cache
        auth.setVolatileAccessToken(accessToken, 7200);

        // 9. Phase 2C / 2F: Verify API access with read-only GET request to /services/data/
        String verifiedVersion = verifyReadOnlyApiAccess(instanceUrl, accessToken);
        auth.setVerifiedApiVersion(verifiedVersion);
        tokenStorage.storeOrgAuthorization(auth);

        // Also sync legacy session tokens for backward compatibility
        tokenStorage.setSessionTokens(accessToken, 7200, instanceUrl, orgId, userId, null);
        tokenStorage.setVerifiedApiVersion(verifiedVersion);

        // 10. Return safe metadata ONLY (Zero tokens/secrets)
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", "CONNECTED");
        result.put("environment", env);
        result.put("instanceUrl", instanceUrl);
        result.put("orgId", orgId);
        result.put("userId", userId);
        result.put("verifiedApiVersion", verifiedVersion);
        result.put("connectedSince", auth.getConnectedSince() != null ? auth.getConnectedSince().toString() : Instant.now().toString());
        return result;
    }

    /**
     * Refreshes access token for the active org using stored encrypted refresh token.
     */
    public Map<String, Object> refreshAccessToken() throws Exception {
        return refreshAccessToken(null);
    }

    /**
     * Refreshes access token for a specific Org ID using stored encrypted refresh token.
     * Enforces Multi-Org Isolation: Zero cross-org token reuse.
     */
    public Map<String, Object> refreshAccessToken(String targetOrgId) throws Exception {
        OAuthTokenStorage.OrgAuthorization auth = (targetOrgId != null && !targetOrgId.trim().isEmpty())
                ? tokenStorage.findOrgById(targetOrgId)
                : tokenStorage.getActiveAuthorization();

        String refreshToken = null;
        String instanceUrl = null;
        String orgId = null;

        if (auth != null) {
            refreshToken = tokenStorage.getDecryptedRefreshToken(auth.getOrgId());
            instanceUrl = auth.getInstanceUrl();
            orgId = auth.getOrgId();
        } else {
            refreshToken = tokenStorage.getDecryptedRefreshToken();
            instanceUrl = tokenStorage.getInstanceUrl();
            orgId = tokenStorage.getOrgId();
        }

        if (refreshToken == null || refreshToken.trim().isEmpty()) {
            if (orgId != null) tokenStorage.removeOrgAuthorization(orgId);
            throw new IllegalStateException("No refresh token available; re-authentication required.");
        }

        String clientId = oAuthConfig.getClientId();
        String formBody = "grant_type=refresh_token" +
                "&client_id=" + urlEncode(clientId) +
                "&refresh_token=" + urlEncode(refreshToken);

        String tokenEndpoint = oAuthConfig.getTokenUrl();
        if (instanceUrl != null && !instanceUrl.trim().isEmpty()) {
            tokenEndpoint = instanceUrl.replaceAll("/+$", "") + "/services/oauth2/token";
        }

        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create(tokenEndpoint))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .header("Accept", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(formBody, StandardCharsets.UTF_8))
                .build();

        HttpResponse<String> response = getEffectiveTransport().send(request);
        int statusCode = response.statusCode();
        String responseBody = response.body();

        if (statusCode != 200) {
            if (orgId != null) {
                tokenStorage.removeOrgAuthorization(orgId);
            }
            String errorMsg = extractJsonString(responseBody, "error_description");
            if (errorMsg == null) errorMsg = extractJsonString(responseBody, "error");
            throw new IllegalStateException("Failed to refresh Salesforce token: " + (errorMsg != null ? errorMsg : "HTTP " + statusCode));
        }

        String newAccessToken = extractJsonString(responseBody, "access_token");
        String returnedInstanceUrl = extractJsonString(responseBody, "instance_url");
        if (returnedInstanceUrl != null && !returnedInstanceUrl.isEmpty()) {
            instanceUrl = returnedInstanceUrl;
        }

        if (auth != null) {
            auth.setVolatileAccessToken(newAccessToken, 7200);
            if (returnedInstanceUrl != null) auth.setInstanceUrl(returnedInstanceUrl);
            tokenStorage.setActiveOrgId(auth.getOrgId());
        }
        tokenStorage.setSessionTokens(newAccessToken, 7200, instanceUrl, orgId, tokenStorage.getUserId(), tokenStorage.getUsername());

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", "CONNECTED");
        result.put("refreshedAt", Instant.now().toString());
        result.put("instanceUrl", instanceUrl);
        result.put("orgId", orgId);
        return result;
    }

    /**
     * Phase 2M: Automatically detects active Salesforce org from browser context and reconnects
     * using existing valid authorization and refresh tokens.
     */
    public Map<String, Object> detectAndReconnectOrg(String hostname, String detectedOrgId, String environment, String myDomain) {
        if (hostname == null || hostname.trim().isEmpty()) {
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("status", "DISCONNECTED");
            res.put("authorized", false);
            res.put("message", "No active Salesforce tab detected.");
            return res;
        }

        if (!SalesforceDomainUtil.isSalesforceDomain(hostname)) {
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("status", "NON_SALESFORCE");
            res.put("authorized", false);
            res.put("hostname", hostname);
            res.put("message", "Active tab is not a supported Salesforce domain.");
            return res;
        }

        String env = environment != null && !environment.trim().isEmpty()
                ? environment.trim()
                : SalesforceDomainUtil.classifyEnvironment(hostname);
        String domain = myDomain != null && !myDomain.trim().isEmpty()
                ? myDomain.trim()
                : SalesforceDomainUtil.extractMyDomain(hostname);

        // Find existing authorization by Org ID or Hostname
        OAuthTokenStorage.OrgAuthorization auth = tokenStorage.findMatchingOrg(hostname, detectedOrgId);

        if (auth == null) {
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("status", "AUTHORIZATION_REQUIRED");
            res.put("authorized", false);
            res.put("hostname", hostname);
            res.put("environment", env);
            res.put("myDomain", domain);
            res.put("detectedOrgId", detectedOrgId);
            res.put("message", "Salesforce org detected (" + hostname + "), but authorization is required.");
            return res;
        }

        // Validate or refresh access token
        boolean valid = auth.hasValidAccessToken();
        boolean refreshed = false;
        if (!valid && auth.hasRefreshToken()) {
            try {
                refreshAccessToken(auth.getOrgId());
                valid = true;
                refreshed = true;
            } catch (Exception e) {
                Map<String, Object> res = new LinkedHashMap<>();
                res.put("status", "AUTHORIZATION_REQUIRED");
                res.put("authorized", false);
                res.put("orgId", auth.getOrgId());
                res.put("hostname", hostname);
                res.put("environment", auth.getEnvironment());
                res.put("error", "Saved authorization expired or revoked: " + e.getMessage());
                return res;
            }
        }

        if (valid) {
            tokenStorage.setActiveOrgId(auth.getOrgId());
            auth.setLastConnectedAt(Instant.now());

            String displayName = auth.getOrgName();
            if (displayName == null || displayName.trim().isEmpty()) {
                displayName = "Developer Edition OrgA".equals(auth.getOrgName()) 
                        ? "Developer Edition OrgA" 
                        : "Salesforce Org (" + auth.getOrgId().substring(0, Math.min(8, auth.getOrgId().length())) + ")";
            }

            Map<String, Object> res = new LinkedHashMap<>();
            res.put("status", "CONNECTED");
            res.put("authorized", true);
            res.put("reconnected", true);
            res.put("refreshed", refreshed);
            res.put("orgId", auth.getOrgId());
            res.put("orgName", displayName);
            res.put("environment", auth.getEnvironment());
            res.put("instanceUrl", auth.getInstanceUrl());
            res.put("myDomain", auth.getMyDomain());
            res.put("userId", auth.getUserId());
            res.put("username", auth.getUsername());
            res.put("verifiedApiVersion", auth.getVerifiedApiVersion());
            res.put("lastConnectedAt", auth.getLastConnectedAt().toString());
            res.put("tokenValid", true);
            return res;
        } else {
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("status", "AUTHORIZATION_REQUIRED");
            res.put("authorized", false);
            res.put("orgId", auth.getOrgId());
            res.put("hostname", hostname);
            res.put("environment", auth.getEnvironment());
            res.put("error", "No valid access or refresh token available for this org.");
            return res;
        }
    }

    /**
     * Switches the active org context safely without leaking credentials.
     */
    public Map<String, Object> switchActiveOrg(String orgId) {
        OAuthTokenStorage.OrgAuthorization auth = tokenStorage.findOrgById(orgId);
        if (auth == null) {
            throw new IllegalArgumentException("Unknown Org ID: " + orgId);
        }
        tokenStorage.setActiveOrgId(auth.getOrgId());
        auth.setLastConnectedAt(Instant.now());

        Map<String, Object> res = new LinkedHashMap<>();
        res.put("status", "SWITCHED");
        res.put("activeOrgId", auth.getOrgId());
        res.put("orgName", auth.getOrgName());
        res.put("environment", auth.getEnvironment());
        res.put("instanceUrl", auth.getInstanceUrl());
        res.put("hasValidAccessToken", auth.hasValidAccessToken());
        return res;
    }

    /**
     * Lists all authorized orgs (Zero tokens or secrets exposed).
     */
    public List<Map<String, Object>> getAuthorizedOrgsList() {
        List<Map<String, Object>> list = new ArrayList<>();
        String currentActive = tokenStorage.getActiveOrgId();
        for (OAuthTokenStorage.OrgAuthorization auth : tokenStorage.getAuthorizedOrgs().values()) {
            Map<String, Object> m = auth.toSafeMap();
            m.put("isActive", auth.getOrgId().equals(currentActive));
            String tokenStatus;
            if (auth.hasValidAccessToken()) {
                tokenStatus = "CONNECTED";
            } else if (auth.hasRefreshToken()) {
                tokenStatus = "EXPIRED";
            } else {
                tokenStatus = "UNAUTHORIZED";
            }
            m.put("tokenStatus", tokenStatus);
            list.add(m);
        }
        return list;
    }

    /**
     * Phase 2D / 2M: Disconnects Salesforce org by revoking the token and wiping stored tokens.
     */
    public Map<String, Object> disconnect() {
        return disconnect(null);
    }

    public Map<String, Object> disconnect(String targetOrgId) {
        OAuthTokenStorage.OrgAuthorization auth = (targetOrgId != null && !targetOrgId.trim().isEmpty())
                ? tokenStorage.findOrgById(targetOrgId)
                : tokenStorage.getActiveAuthorization();

        String refreshToken = null;
        String instanceUrl = null;

        if (auth != null) {
            refreshToken = tokenStorage.getDecryptedRefreshToken(auth.getOrgId());
            instanceUrl = auth.getInstanceUrl();
        } else {
            refreshToken = tokenStorage.getDecryptedRefreshToken();
            instanceUrl = tokenStorage.getInstanceUrl();
        }

        if (refreshToken != null && !refreshToken.trim().isEmpty()) {
            try {
                String revokeUrl = oAuthConfig.getRevokeUrl(instanceUrl);
                String formBody = "token=" + urlEncode(refreshToken);

                HttpRequest request = HttpRequest.newBuilder()
                        .uri(URI.create(revokeUrl))
                        .header("Content-Type", "application/x-www-form-urlencoded")
                        .POST(HttpRequest.BodyPublishers.ofString(formBody, StandardCharsets.UTF_8))
                        .timeout(Duration.ofSeconds(5))
                        .build();

                getEffectiveTransport().send(request);
            } catch (Exception ignored) {
                // Best effort revocation; local wipe is mandatory
            }
        }

        if (auth != null) {
            tokenStorage.removeOrgAuthorization(auth.getOrgId());
        } else {
            tokenStorage.clearTokens();
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", "DISCONNECTED");
        result.put("message", "Salesforce connection revoked and tokens wiped.");
        return result;
    }

    /**
     * Phase 2C / 2F: Read-only GET request to /services/data/ versions endpoint.
     */
    public String verifyReadOnlyApiAccess(String instanceUrl, String accessToken) throws IOException, InterruptedException {
        String url = instanceUrl.replaceAll("/+$", "") + "/services/data/";

        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create(url))
                .header("Authorization", "Bearer " + accessToken)
                .header("Accept", "application/json")
                .GET()
                .timeout(Duration.ofSeconds(10))
                .build();

        HttpResponse<String> response = getEffectiveTransport().send(request);
        if (response.statusCode() != 200) {
            throw new IllegalStateException("Salesforce API versions check failed: HTTP " + response.statusCode());
        }

        String body = response.body();
        // Extract latest version (e.g. "version":"60.0" or "v60.0")
        Pattern pattern = Pattern.compile("\"version\"\\s*:\\s*\"([^\"]+)\"");
        Matcher matcher = pattern.matcher(body);
        String lastVersion = "v60.0";
        while (matcher.find()) {
            lastVersion = matcher.group(1);
        }
        return lastVersion.startsWith("v") ? lastVersion : "v" + lastVersion;
    }

    public Map<String, Object> getConnectionStatus() {
        boolean hasActiveAccess = tokenStorage.hasValidAccessToken();
        boolean hasRefresh = tokenStorage.hasRefreshToken();

        // If no volatile RAM access token exists but an encrypted refresh token is stored,
        // attempt an automatic transparent refresh so the session is restored on startup.
        if (!hasActiveAccess && hasRefresh && oAuthConfig.getClientId() != null && !oAuthConfig.getClientId().trim().isEmpty()) {
            try {
                String targetOrg = tokenStorage.getActiveOrgId();
                refreshAccessToken(targetOrg);
                hasActiveAccess = tokenStorage.hasValidAccessToken();
                hasRefresh = tokenStorage.hasRefreshToken();
            } catch (Exception ignored) {
                // If offline or expired, leave hasActiveAccess false to reflect EXPIRED accurately
                hasActiveAccess = false;
                hasRefresh = tokenStorage.hasRefreshToken();
            }
        }

        String status;
        if (hasActiveAccess) {
            status = "CONNECTED";
        } else if (hasRefresh) {
            status = "CONNECTION_EXPIRED";
        } else {
            status = "NOT_CONNECTED";
        }

        OAuthTokenStorage.OrgAuthorization activeAuth = tokenStorage.getActiveAuthorization();
        String environment = (activeAuth != null && activeAuth.getEnvironment() != null)
                ? activeAuth.getEnvironment()
                : (tokenStorage.getInstanceUrl() != null 
                        ? SalesforceDomainUtil.classifyEnvironment(tokenStorage.getInstanceUrl())
                        : oAuthConfig.getLoginEnv());
        boolean isMock = activeAuth != null && activeAuth.isMock();

        Map<String, Object> map = new LinkedHashMap<>();
        map.put("status", status);
        map.put("environment", environment);
        map.put("isMock", isMock);
        map.put("isFixture", isMock);
        map.put("clientIdConfigured", oAuthConfig.getClientId() != null && !oAuthConfig.getClientId().isEmpty());
        map.put("configuredClientIdMasked", maskClientId(oAuthConfig.getClientId()));
        map.put("redirectUri", oAuthConfig.getRedirectUri());
        map.put("instanceUrl", tokenStorage.getInstanceUrl());
        map.put("orgId", tokenStorage.getOrgId());
        map.put("userId", tokenStorage.getUserId());
        map.put("verifiedApiVersion", tokenStorage.getVerifiedApiVersion());
        map.put("connectedSince", tokenStorage.getConnectedSince() != null ? tokenStorage.getConnectedSince().toString() : null);
        return map;
    }

    private String maskClientId(String clientId) {
        if (clientId == null || clientId.isEmpty()) return "";
        if (clientId.length() <= 8) return "********";
        return clientId.substring(0, 4) + "..." + clientId.substring(clientId.length() - 4);
    }

    private void validateInstanceUrl(String url) {
        if (url == null || !url.startsWith("https://")) {
            throw new IllegalArgumentException("Invalid Salesforce instance URL: must use HTTPS protocol (" + url + ")");
        }
        String lower = url.toLowerCase();
        if (lower.contains("localhost") || lower.contains("127.0.0.1") || lower.contains("0.0.0.0")) {
            throw new IllegalArgumentException("Security violation: Salesforce instance URL cannot target loopback addresses");
        }
    }

    private String extractFromIdUrl(String idUrl, int partIndex) {
        if (idUrl == null) return null;
        // Format: https://login.salesforce.com/id/00DXXXXXXXXXXXX/005XXXXXXXXXXXX
        String[] parts = idUrl.split("/id/");
        if (parts.length >= 2) {
            String[] segments = parts[1].split("/");
            if (segments.length >= partIndex) {
                return segments[partIndex - 1];
            }
        }
        return null;
    }

    private String urlEncode(String val) {
        if (val == null) return "";
        return URLEncoder.encode(val, StandardCharsets.UTF_8);
    }

    private String extractJsonString(String json, String key) {
        if (json == null || key == null) return null;
        Pattern pattern = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*\"([^\"]+)\"");
        Matcher matcher = pattern.matcher(json);
        if (matcher.find()) {
            return matcher.group(1);
        }
        return null;
    }

    public OAuthConfig getOAuthConfig() { return oAuthConfig; }
    public OAuthTokenStorage getTokenStorage() { return tokenStorage; }
    public Map<String, PendingTransaction> getPendingTransactions() { return pendingTransactions; }
}
