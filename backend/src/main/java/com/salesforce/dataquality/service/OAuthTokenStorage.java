package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.SalesforceDomainUtil;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Secure multi-org token management for Salesforce OAuth 2.0.
 * Guarantees:
 * 1. Access tokens are held exclusively in volatile RAM cache per Org ID; never persisted to disk or logged.
 * 2. Refresh tokens are encrypted at rest using AES-256-GCM (12-byte IV, 128-bit authentication tag).
 * 3. Multi-Org Isolation: Zero cross-org token reuse; state is maintained separately for each verified Org ID.
 * 4. Backward Compatibility: Preserves legacy single-org API signatures and files.
 * 5. Disconnect explicitly wipes both RAM and disk token storage.
 */
public class OAuthTokenStorage {

    private static final String AES_ALGORITHM = "AES";
    private static final String CIPHER_TRANSFORMATION = "AES/GCM/NoPadding";
    private static final int GCM_TAG_LENGTH_BITS = 128;
    private static final int GCM_IV_LENGTH_BYTES = 12;
    private static final int AES_KEY_SIZE_BITS = 256;

    private final Path keystorePath;
    private final Path tokenStoragePath;
    private final SecureRandom secureRandom = new SecureRandom();

    private SecretKey encryptionKey;

    // Multi-Org Registry (Org ID -> OrgAuthorization)
    private final Map<String, OrgAuthorization> authorizedOrgs = new ConcurrentHashMap<>();
    private volatile String activeOrgId;

    // Volatile RAM-only token cache for active org (legacy backward compatibility)
    private volatile String volatileAccessToken;
    private volatile Instant accessTokenExpiry;
    private volatile String instanceUrl;
    private volatile String orgId;
    private volatile String userId;
    private volatile String username;
    private volatile String verifiedApiVersion;
    private volatile Instant connectedSince;

    /**
     * Data Transfer & Domain Model representing an authorized Salesforce Org connection.
     */
    public static class OrgAuthorization {
        private final String orgId;
        private String orgName;
        private String instanceUrl;
        private String environment; // PRODUCTION, SANDBOX, DEVELOPER
        private String myDomain;
        private String userId;
        private String username;
        private String encryptedRefreshToken;
        private volatile String volatileAccessToken;
        private volatile Instant accessTokenExpiry;
        private String verifiedApiVersion;
        private Instant connectedSince;
        private Instant lastConnectedAt;
        private boolean isMock = false;

        public OrgAuthorization(String orgId, String instanceUrl, String environment) {
            this.orgId = orgId != null ? orgId.trim() : "";
            this.instanceUrl = instanceUrl != null ? instanceUrl.trim() : "";
            this.environment = environment != null ? environment.trim() : SalesforceDomainUtil.classifyEnvironment(instanceUrl);
            this.myDomain = SalesforceDomainUtil.extractMyDomain(this.instanceUrl);
            this.connectedSince = Instant.now();
            this.lastConnectedAt = Instant.now();
        }

        public String getOrgId() { return orgId; }
        public String getOrgName() { return orgName; }
        public void setOrgName(String orgName) { this.orgName = orgName; }
        public String getInstanceUrl() { return instanceUrl; }
        public void setInstanceUrl(String instanceUrl) {
            this.instanceUrl = instanceUrl;
            this.myDomain = SalesforceDomainUtil.extractMyDomain(instanceUrl);
        }
        public String getEnvironment() { return environment; }
        public void setEnvironment(String environment) { this.environment = environment; }
        public String getMyDomain() { return myDomain; }
        public String getUserId() { return userId; }
        public void setUserId(String userId) { this.userId = userId; }
        public String getUsername() { return username; }
        public void setUsername(String username) { this.username = username; }
        public String getEncryptedRefreshToken() { return encryptedRefreshToken; }
        public void setEncryptedRefreshToken(String encryptedRefreshToken) { this.encryptedRefreshToken = encryptedRefreshToken; }

        public String getVolatileAccessToken() {
            if (volatileAccessToken == null) return null;
            if (accessTokenExpiry != null && Instant.now().isAfter(accessTokenExpiry)) {
                return null; // Expired
            }
            return volatileAccessToken;
        }

        public void setVolatileAccessToken(String accessToken, long expiresInSeconds) {
            this.volatileAccessToken = accessToken;
            this.accessTokenExpiry = expiresInSeconds != 0 ? Instant.now().plusSeconds(expiresInSeconds) : Instant.now().plusSeconds(7200);
            this.lastConnectedAt = Instant.now();
        }

        public boolean hasValidAccessToken() {
            return getVolatileAccessToken() != null;
        }

        public boolean hasRefreshToken() {
            return encryptedRefreshToken != null && !encryptedRefreshToken.trim().isEmpty();
        }

        public String getVerifiedApiVersion() { return verifiedApiVersion; }
        public void setVerifiedApiVersion(String verifiedApiVersion) { this.verifiedApiVersion = verifiedApiVersion; }
        public Instant getConnectedSince() { return connectedSince; }
        public void setConnectedSince(Instant connectedSince) { this.connectedSince = connectedSince; }
        public Instant getLastConnectedAt() { return lastConnectedAt; }
        public void setLastConnectedAt(Instant lastConnectedAt) { this.lastConnectedAt = lastConnectedAt; }
        public boolean isMock() { return isMock; }
        public void setMock(boolean isMock) { this.isMock = isMock; }

        public Map<String, Object> toSafeMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("orgId", orgId);
            map.put("orgName", orgName != null ? orgName : ("Org " + (orgId.length() >= 8 ? orgId.substring(0, 8) : orgId)));
            map.put("instanceUrl", instanceUrl);
            map.put("environment", environment);
            map.put("myDomain", myDomain);
            map.put("userId", userId);
            map.put("username", username);
            map.put("verifiedApiVersion", verifiedApiVersion);
            map.put("isMock", isMock);
            map.put("isFixture", isMock);
            map.put("hasValidAccessToken", hasValidAccessToken());
            map.put("hasRefreshToken", hasRefreshToken());
            map.put("connectedSince", connectedSince != null ? connectedSince.toString() : null);
            map.put("lastConnectedAt", lastConnectedAt != null ? lastConnectedAt.toString() : null);
            return map;
        }
    }

    public OAuthTokenStorage() {
        this(resolveDefaultKeystorePath(), resolveDefaultTokenStoragePath());
    }

    public OAuthTokenStorage(Path keystorePath, Path tokenStoragePath) {
        this.keystorePath = keystorePath;
        this.tokenStoragePath = tokenStoragePath;
        loadOrInitializeKeystore();
        loadStoredOrgs();
    }

    private static Path resolveDefaultKeystorePath() {
        return getBaseDir().resolve("oauth-keystore.properties");
    }

    private static Path resolveDefaultTokenStoragePath() {
        return getBaseDir().resolve("oauth-tokens.properties");
    }

    private static Path getBaseDir() {
        String userHome = System.getProperty("user.home");
        Path dir = Paths.get(userHome, ".salesforce-dqm");
        try {
            if (!Files.exists(dir)) {
                Files.createDirectories(dir);
            }
        } catch (Exception e) {
            dir = Paths.get(System.getProperty("java.io.tmpdir"), ".salesforce-dqm");
            try {
                if (!Files.exists(dir)) {
                    Files.createDirectories(dir);
                }
            } catch (Exception ignored) {}
        }
        return dir;
    }

    private synchronized void loadOrInitializeKeystore() {
        try {
            if (keystorePath != null && Files.exists(keystorePath)) {
                Properties props = new Properties();
                try (InputStream in = Files.newInputStream(keystorePath)) {
                    props.load(in);
                }
                String hexKey = props.getProperty("oauth.masterKey");
                if (hexKey != null && !hexKey.trim().isEmpty()) {
                    byte[] raw = HexFormat.of().parseHex(hexKey.trim());
                    this.encryptionKey = new SecretKeySpec(raw, AES_ALGORITHM);
                    return;
                }
            }

            // Generate new 256-bit AES master key
            KeyGenerator keyGen = KeyGenerator.getInstance(AES_ALGORITHM);
            keyGen.init(AES_KEY_SIZE_BITS, secureRandom);
            this.encryptionKey = keyGen.generateKey();

            if (keystorePath != null) {
                if (keystorePath.getParent() != null && !Files.exists(keystorePath.getParent())) {
                    Files.createDirectories(keystorePath.getParent());
                }
                Properties props = new Properties();
                props.setProperty("oauth.masterKey", HexFormat.of().formatHex(encryptionKey.getEncoded()));
                try (OutputStream out = Files.newOutputStream(keystorePath)) {
                    props.store(out, "Salesforce DQM - OAuth AES-256-GCM Master Key");
                }
                restrictFilePermissions(keystorePath);
            }
        } catch (Exception e) {
            try {
                KeyGenerator keyGen = KeyGenerator.getInstance(AES_ALGORITHM);
                keyGen.init(AES_KEY_SIZE_BITS, secureRandom);
                this.encryptionKey = keyGen.generateKey();
            } catch (NoSuchAlgorithmException ignored) {}
        }
    }

    /**
     * Loads multi-org configuration and legacy metadata from disk on startup.
     */
    private synchronized void loadStoredOrgs() {
        if (tokenStoragePath == null || !Files.exists(tokenStoragePath)) {
            return;
        }

        Properties props = new Properties();
        try (InputStream in = Files.newInputStream(tokenStoragePath)) {
            props.load(in);
        } catch (Exception e) {
            return;
        }

        // 1. Identify distinct Org IDs from org.<orgId>.* keys
        Set<String> discoveredOrgIds = new HashSet<>();
        for (String key : props.stringPropertyNames()) {
            if (key.startsWith("org.") && key.contains(".instanceUrl")) {
                String sub = key.substring(4);
                int dotIdx = sub.indexOf('.');
                if (dotIdx > 0) {
                    discoveredOrgIds.add(sub.substring(0, dotIdx));
                }
            }
        }

        // 2. Build OrgAuthorization instances
        for (String id : discoveredOrgIds) {
            String inst = props.getProperty("org." + id + ".instanceUrl", "");
            String env = props.getProperty("org." + id + ".environment");
            if (env == null || env.trim().isEmpty() || "PRODUCTION".equalsIgnoreCase(env.trim())) {
                String classified = SalesforceDomainUtil.classifyEnvironment(inst);
                if (!"PRODUCTION".equalsIgnoreCase(classified)) {
                    env = classified;
                } else if (env == null || env.trim().isEmpty()) {
                    env = "PRODUCTION";
                }
            }
            OrgAuthorization auth = new OrgAuthorization(id, inst, env);
            auth.setOrgName(props.getProperty("org." + id + ".orgName", ""));
            auth.setUserId(props.getProperty("org." + id + ".userId", ""));
            auth.setUsername(props.getProperty("org." + id + ".username", ""));
            auth.setEncryptedRefreshToken(props.getProperty("org." + id + ".refreshToken.encrypted", ""));
            auth.setVerifiedApiVersion(props.getProperty("org." + id + ".verifiedApiVersion", ""));

            String connectedSinceStr = props.getProperty("org." + id + ".connectedSince");
            if (connectedSinceStr != null) {
                try { auth.setConnectedSince(Instant.parse(connectedSinceStr)); } catch (Exception ignored) {}
            }
            String lastConnectedStr = props.getProperty("org." + id + ".lastConnectedAt");
            if (lastConnectedStr != null) {
                try { auth.setLastConnectedAt(Instant.parse(lastConnectedStr)); } catch (Exception ignored) {}
            }

            boolean isMock = "true".equalsIgnoreCase(props.getProperty("org." + id + ".isMock"))
                    || id.startsWith("00D900000001SBOX")
                    || id.startsWith("00D800000002PROD")
                    || (auth.getOrgName() != null && auth.getOrgName().contains("[FIXTURE]"));
            auth.setMock(isMock);

            authorizedOrgs.put(id, auth);
        }

        // 3. Fallback: Parse legacy single-org properties if no multi-org keys exist or if missing
        String legacyOrgId = props.getProperty("oauth.orgId");
        String legacyRefreshToken = props.getProperty("oauth.refreshToken.encrypted");
        String legacyInstanceUrl = props.getProperty("oauth.instanceUrl");
        if (legacyOrgId != null && !legacyOrgId.trim().isEmpty() && !authorizedOrgs.containsKey(legacyOrgId.trim())) {
            String env = SalesforceDomainUtil.classifyEnvironment(legacyInstanceUrl);
            OrgAuthorization legacyAuth = new OrgAuthorization(legacyOrgId.trim(), legacyInstanceUrl, env);
            legacyAuth.setEncryptedRefreshToken(legacyRefreshToken);
            legacyAuth.setUserId(props.getProperty("oauth.userId", ""));
            authorizedOrgs.put(legacyOrgId.trim(), legacyAuth);
        }

        // 4. Set active org ID
        String savedActive = props.getProperty("oauth.activeOrgId");
        if (savedActive != null && authorizedOrgs.containsKey(savedActive.trim())) {
            this.activeOrgId = savedActive.trim();
        } else if (legacyOrgId != null && authorizedOrgs.containsKey(legacyOrgId.trim())) {
            this.activeOrgId = legacyOrgId.trim();
        } else if (!authorizedOrgs.isEmpty()) {
            this.activeOrgId = authorizedOrgs.keySet().iterator().next();
        }

        // Sync legacy volatile fields
        syncActiveOrgToLegacyFields();
    }

    private void syncActiveOrgToLegacyFields() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) {
            this.orgId = active.getOrgId();
            this.instanceUrl = active.getInstanceUrl();
            this.userId = active.getUserId();
            this.username = active.getUsername();
            this.volatileAccessToken = active.getVolatileAccessToken();
            this.verifiedApiVersion = active.getVerifiedApiVersion();
            this.connectedSince = active.getConnectedSince();
        }
    }

    private void restrictFilePermissions(Path path) {
        if (path == null) return;
        try {
            File file = path.toFile();
            file.setReadable(false, false);
            file.setReadable(true, true);
            file.setWritable(false, false);
            file.setWritable(true, true);
        } catch (Exception ignored) {}
    }

    /**
     * Encrypts plaintext string using AES-256-GCM.
     * Output format: Base64(12-byte IV + ciphertext + 16-byte GCM tag).
     */
    public String encrypt(String plaintext) {
        if (plaintext == null || plaintext.isEmpty()) return null;
        try {
            byte[] iv = new byte[GCM_IV_LENGTH_BYTES];
            secureRandom.nextBytes(iv);

            Cipher cipher = Cipher.getInstance(CIPHER_TRANSFORMATION);
            GCMParameterSpec spec = new GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv);
            cipher.init(Cipher.ENCRYPT_MODE, encryptionKey, spec);

            byte[] cipherBytes = cipher.doFinal(plaintext.getBytes(StandardCharsets.UTF_8));
            byte[] payload = new byte[iv.length + cipherBytes.length];
            System.arraycopy(iv, 0, payload, 0, iv.length);
            System.arraycopy(cipherBytes, 0, payload, iv.length, cipherBytes.length);

            return Base64.getEncoder().encodeToString(payload);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to encrypt token data with AES-256-GCM", e);
        }
    }

    /**
     * Decrypts AES-256-GCM encrypted string.
     */
    public String decrypt(String base64Payload) {
        if (base64Payload == null || base64Payload.isEmpty()) return null;
        try {
            byte[] payload = Base64.getDecoder().decode(base64Payload);
            if (payload.length < GCM_IV_LENGTH_BYTES) {
                throw new IllegalArgumentException("Payload too short for GCM IV");
            }

            byte[] iv = new byte[GCM_IV_LENGTH_BYTES];
            System.arraycopy(payload, 0, iv, 0, GCM_IV_LENGTH_BYTES);

            int cipherLen = payload.length - GCM_IV_LENGTH_BYTES;
            byte[] cipherBytes = new byte[cipherLen];
            System.arraycopy(payload, GCM_IV_LENGTH_BYTES, cipherBytes, 0, cipherLen);

            Cipher cipher = Cipher.getInstance(CIPHER_TRANSFORMATION);
            GCMParameterSpec spec = new GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv);
            cipher.init(Cipher.DECRYPT_MODE, encryptionKey, spec);

            byte[] plainBytes = cipher.doFinal(cipherBytes);
            return new String(plainBytes, StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to decrypt token data (invalid key, tag or ciphertext)", e);
        }
    }

    // =========================================================================
    // Multi-Org Authorization Registry API
    // =========================================================================

    /**
     * Stores or updates an OrgAuthorization in memory and persists to disk.
     */
    public synchronized void storeOrgAuthorization(OrgAuthorization auth) throws IOException {
        if (auth == null || auth.getOrgId() == null || auth.getOrgId().trim().isEmpty()) {
            return;
        }

        authorizedOrgs.put(auth.getOrgId(), auth);
        this.activeOrgId = auth.getOrgId();
        syncActiveOrgToLegacyFields();
        persistAllOrgsToDisk();
    }

    /**
     * Removes an authorized org and updates disk persistence.
     */
    public synchronized void removeOrgAuthorization(String orgId) {
        if (orgId == null || orgId.trim().isEmpty()) return;

        authorizedOrgs.remove(orgId.trim());
        if (orgId.equals(this.activeOrgId)) {
            this.activeOrgId = !authorizedOrgs.isEmpty() ? authorizedOrgs.keySet().iterator().next() : null;
            syncActiveOrgToLegacyFields();
        }
        persistAllOrgsToDisk();
    }

    /**
     * Loads mock test org fixtures into the multi-org registry for testing.
     * Guaranteed: NEVER modifies or overwrites the real connected Developer Edition org.
     */
    public synchronized void loadMockFixtures() {
        OrgAuthorization sb = com.salesforce.dataquality.fixtures.MockOrgFixtures.createSandboxFixture(this);
        sb.setVolatileAccessToken("mock_sand_token_acme_88912", 7200);
        authorizedOrgs.put(sb.getOrgId(), sb);

        OrgAuthorization pr = com.salesforce.dataquality.fixtures.MockOrgFixtures.createEmeaProdFixture(this);
        pr.setVolatileAccessToken("mock_prod_token_emea_37194", 7200);
        authorizedOrgs.put(pr.getOrgId(), pr);

        persistAllOrgsToDisk();
    }

    /**
     * Unloads mock test org fixtures, returning registry to clean single-org state.
     * Guaranteed: Keeps real connected org intact.
     */
    public synchronized void unloadMockFixtures() {
        authorizedOrgs.remove(com.salesforce.dataquality.fixtures.MockOrgFixtures.FIXTURE_SANDBOX_ORG_ID);
        authorizedOrgs.remove(com.salesforce.dataquality.fixtures.MockOrgFixtures.FIXTURE_PROD_ORG_ID);

        // Reset active org to a non-mock org if currently pointing to a mock fixture
        if (activeOrgId == null || com.salesforce.dataquality.fixtures.MockOrgFixtures.isMockOrg(activeOrgId)) {
            activeOrgId = authorizedOrgs.keySet().stream()
                    .filter(id -> !com.salesforce.dataquality.fixtures.MockOrgFixtures.isMockOrg(id))
                    .findFirst()
                    .orElse(!authorizedOrgs.isEmpty() ? authorizedOrgs.keySet().iterator().next() : null);
            syncActiveOrgToLegacyFields();
        }
        persistAllOrgsToDisk();
    }

    /**
     * Persists all authorized orgs to disk in oauth-tokens.properties.
     */
    private synchronized void persistAllOrgsToDisk() {
        if (tokenStoragePath == null) return;
        try {
            if (tokenStoragePath.getParent() != null && !Files.exists(tokenStoragePath.getParent())) {
                Files.createDirectories(tokenStoragePath.getParent());
            }

            Properties props = new Properties();

            if (activeOrgId != null) {
                props.setProperty("oauth.activeOrgId", activeOrgId);
            }

            for (OrgAuthorization auth : authorizedOrgs.values()) {
                String id = auth.getOrgId();
                if (auth.getInstanceUrl() != null) props.setProperty("org." + id + ".instanceUrl", auth.getInstanceUrl());
                if (auth.getOrgName() != null) props.setProperty("org." + id + ".orgName", auth.getOrgName());
                if (auth.getEnvironment() != null) props.setProperty("org." + id + ".environment", auth.getEnvironment());
                if (auth.getMyDomain() != null) props.setProperty("org." + id + ".myDomain", auth.getMyDomain());
                if (auth.getUserId() != null) props.setProperty("org." + id + ".userId", auth.getUserId());
                if (auth.getUsername() != null) props.setProperty("org." + id + ".username", auth.getUsername());
                if (auth.getEncryptedRefreshToken() != null) props.setProperty("org." + id + ".refreshToken.encrypted", auth.getEncryptedRefreshToken());
                if (auth.getVerifiedApiVersion() != null) props.setProperty("org." + id + ".verifiedApiVersion", auth.getVerifiedApiVersion());
                if (auth.getConnectedSince() != null) props.setProperty("org." + id + ".connectedSince", auth.getConnectedSince().toString());
                if (auth.getLastConnectedAt() != null) props.setProperty("org." + id + ".lastConnectedAt", auth.getLastConnectedAt().toString());
                if (auth.isMock()) props.setProperty("org." + id + ".isMock", "true");
            }

            // Write active org in legacy keys for full backward compatibility
            OrgAuthorization active = getActiveAuthorization();
            if (active != null) {
                if (active.getEncryptedRefreshToken() != null) props.setProperty("oauth.refreshToken.encrypted", active.getEncryptedRefreshToken());
                if (active.getInstanceUrl() != null) props.setProperty("oauth.instanceUrl", active.getInstanceUrl());
                props.setProperty("oauth.orgId", active.getOrgId());
                if (active.getUserId() != null) props.setProperty("oauth.userId", active.getUserId());
            }
            props.setProperty("oauth.updatedAt", Instant.now().toString());

            try (OutputStream out = Files.newOutputStream(tokenStoragePath)) {
                props.store(out, "Salesforce DQM - Encrypted Multi-Org OAuth Tokens (AES-256-GCM)");
            }
            restrictFilePermissions(tokenStoragePath);
        } catch (Exception ignored) {}
    }

    /**
     * Finds an authorized org matching a given hostname or instance URL.
     */
    public OrgAuthorization findOrgByHostname(String hostname) {
        if (hostname == null || hostname.trim().isEmpty()) {
            return null;
        }
        for (OrgAuthorization auth : authorizedOrgs.values()) {
            if (SalesforceDomainUtil.matchesOrg(hostname, auth.getInstanceUrl())) {
                return auth;
            }
        }
        return null;
    }

    /**
     * Finds an authorized org by Org ID (supports 15 or 18 character IDs).
     */
    public OrgAuthorization findOrgById(String orgId) {
        if (orgId == null || orgId.trim().isEmpty()) {
            return null;
        }
        for (OrgAuthorization auth : authorizedOrgs.values()) {
            if (SalesforceDomainUtil.isSameOrg(auth.getOrgId(), orgId)) {
                return auth;
            }
        }
        return null;
    }

    /**
     * Resolves matching org using either Org ID or hostname context.
     */
    public OrgAuthorization findMatchingOrg(String hostname, String orgId) {
        if (orgId != null && !orgId.trim().isEmpty()) {
            OrgAuthorization byId = findOrgById(orgId);
            if (byId != null) return byId;
        }
        if (hostname != null && !hostname.trim().isEmpty()) {
            return findOrgByHostname(hostname);
        }
        return null;
    }

    /**
     * Returns all currently authorized orgs.
     */
    public Map<String, OrgAuthorization> getAuthorizedOrgs() {
        return Collections.unmodifiableMap(authorizedOrgs);
    }

    public String getActiveOrgId() {
        return activeOrgId;
    }

    public synchronized void setActiveOrgId(String orgId) {
        if (orgId != null && authorizedOrgs.containsKey(orgId)) {
            this.activeOrgId = orgId;
            syncActiveOrgToLegacyFields();
            persistAllOrgsToDisk();
        }
    }

    public OrgAuthorization getActiveAuthorization() {
        if (activeOrgId != null) {
            return authorizedOrgs.get(activeOrgId);
        }
        if (!authorizedOrgs.isEmpty()) {
            return authorizedOrgs.values().iterator().next();
        }
        return null;
    }

    /**
     * Decrypts refresh token for a specific Org ID.
     */
    public synchronized String getDecryptedRefreshToken(String orgId) {
        OrgAuthorization auth = findOrgById(orgId);
        if (auth != null && auth.getEncryptedRefreshToken() != null) {
            return decrypt(auth.getEncryptedRefreshToken());
        }
        return null;
    }

    /**
     * Decrypts refresh token for the active org.
     */
    public synchronized String getDecryptedRefreshToken() {
        if (activeOrgId != null) {
            String token = getDecryptedRefreshToken(activeOrgId);
            if (token != null) return token;
        }
        // Fallback to legacy
        Properties props = loadStoredMetadata();
        String enc = props.getProperty("oauth.refreshToken.encrypted");
        if (enc != null && !enc.trim().isEmpty()) {
            return decrypt(enc.trim());
        }
        return null;
    }

    /**
     * Retrieves volatile access token for a specific Org ID (Strict Zero Cross-Org Token Reuse).
     */
    public String getVolatileAccessToken(String orgId) {
        OrgAuthorization auth = findOrgById(orgId);
        return auth != null ? auth.getVolatileAccessToken() : null;
    }

    /**
     * Sets volatile session token for a specific Org ID.
     */
    public void setSessionTokens(String targetOrgId, String accessToken, long expiresInSeconds) {
        OrgAuthorization auth = findOrgById(targetOrgId);
        if (auth != null) {
            auth.setVolatileAccessToken(accessToken, expiresInSeconds);
            if (targetOrgId.equals(this.activeOrgId)) {
                this.volatileAccessToken = accessToken;
                this.accessTokenExpiry = expiresInSeconds != 0 ? Instant.now().plusSeconds(expiresInSeconds) : Instant.now().plusSeconds(7200);
            }
        }
    }

    // =========================================================================
    // Legacy Single-Org Backward Compatibility API
    // =========================================================================

    public synchronized void storeRefreshToken(String refreshToken, String instanceUrl, String orgId, String userId) throws IOException {
        String env = SalesforceDomainUtil.classifyEnvironment(instanceUrl);
        OrgAuthorization auth = new OrgAuthorization(orgId, instanceUrl, env);
        auth.setUserId(userId);
        if (refreshToken != null && !refreshToken.trim().isEmpty()) {
            auth.setEncryptedRefreshToken(encrypt(refreshToken.trim()));
        }
        storeOrgAuthorization(auth);
    }

    public synchronized Properties loadStoredMetadata() {
        Properties props = new Properties();
        if (tokenStoragePath != null && Files.exists(tokenStoragePath)) {
            try (InputStream in = Files.newInputStream(tokenStoragePath)) {
                props.load(in);
            } catch (Exception ignored) {}
        }
        return props;
    }

    public void setSessionTokens(String accessToken, long expiresInSeconds, String instanceUrl, String orgId, String userId, String username) {
        OrgAuthorization auth = findOrgById(orgId);
        if (auth == null && orgId != null) {
            auth = new OrgAuthorization(orgId, instanceUrl, SalesforceDomainUtil.classifyEnvironment(instanceUrl));
            auth.setUserId(userId);
            auth.setUsername(username);
            authorizedOrgs.put(orgId, auth);
            this.activeOrgId = orgId;
        }
        if (auth != null) {
            auth.setVolatileAccessToken(accessToken, expiresInSeconds);
            if (instanceUrl != null) auth.setInstanceUrl(instanceUrl);
            if (userId != null) auth.setUserId(userId);
            if (username != null) auth.setUsername(username);
            this.activeOrgId = auth.getOrgId();
        }

        this.volatileAccessToken = accessToken;
        this.accessTokenExpiry = expiresInSeconds != 0 ? Instant.now().plusSeconds(expiresInSeconds) : Instant.now().plusSeconds(7200);
        if (instanceUrl != null) this.instanceUrl = instanceUrl;
        if (orgId != null) this.orgId = orgId;
        if (userId != null) this.userId = userId;
        if (username != null) this.username = username;
        if (this.connectedSince == null) {
            this.connectedSince = Instant.now();
        }
    }

    public String getVolatileAccessToken() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) {
            return active.getVolatileAccessToken();
        }
        if (volatileAccessToken == null) return null;
        if (accessTokenExpiry != null && Instant.now().isAfter(accessTokenExpiry)) {
            return null;
        }
        return volatileAccessToken;
    }

    public boolean hasValidAccessToken() {
        return getVolatileAccessToken() != null;
    }

    public boolean hasValidAccessToken(String targetOrgId) {
        OrgAuthorization auth = findOrgById(targetOrgId);
        return auth != null && auth.hasValidAccessToken();
    }

    public boolean hasRefreshToken() {
        return getDecryptedRefreshToken() != null;
    }

    public boolean hasRefreshToken(String targetOrgId) {
        OrgAuthorization auth = findOrgById(targetOrgId);
        return auth != null && auth.hasRefreshToken();
    }

    public String getInstanceUrl() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null && active.getInstanceUrl() != null && !active.getInstanceUrl().isEmpty()) {
            return active.getInstanceUrl();
        }
        if (instanceUrl != null && !instanceUrl.trim().isEmpty()) {
            return instanceUrl;
        }
        Properties p = loadStoredMetadata();
        return p.getProperty("oauth.instanceUrl");
    }

    public void setInstanceUrl(String instanceUrl) {
        this.instanceUrl = instanceUrl;
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) {
            active.setInstanceUrl(instanceUrl);
        }
    }

    public String getOrgId() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) return active.getOrgId();
        if (orgId != null) return orgId;
        Properties p = loadStoredMetadata();
        return p.getProperty("oauth.orgId");
    }

    public String getUserId() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) return active.getUserId();
        if (userId != null) return userId;
        Properties p = loadStoredMetadata();
        return p.getProperty("oauth.userId");
    }

    public String getUsername() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) return active.getUsername();
        return username;
    }

    public void setUsername(String username) {
        this.username = username;
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) active.setUsername(username);
    }

    public String getVerifiedApiVersion() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) return active.getVerifiedApiVersion();
        return verifiedApiVersion;
    }

    public void setVerifiedApiVersion(String verifiedApiVersion) {
        this.verifiedApiVersion = verifiedApiVersion;
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) active.setVerifiedApiVersion(verifiedApiVersion);
    }

    public Instant getConnectedSince() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null) return active.getConnectedSince();
        return connectedSince;
    }

    public String getEnvironment() {
        OrgAuthorization active = getActiveAuthorization();
        if (active != null && active.getEnvironment() != null) return active.getEnvironment();
        return null;
    }

    /**
     * Wipes active org tokens and clears metadata.
     */
    public synchronized void clearTokens() {
        if (activeOrgId != null) {
            removeOrgAuthorization(activeOrgId);
        }
        this.volatileAccessToken = null;
        this.accessTokenExpiry = null;
        this.instanceUrl = null;
        this.orgId = null;
        this.userId = null;
        this.username = null;
        this.verifiedApiVersion = null;
        this.connectedSince = null;

        if (authorizedOrgs.isEmpty() && tokenStoragePath != null && Files.exists(tokenStoragePath)) {
            try {
                Files.delete(tokenStoragePath);
            } catch (Exception ignored) {}
        }
    }

    /**
     * Completely wipes all authorized orgs from RAM and disk.
     */
    public synchronized void clearAllTokens() {
        authorizedOrgs.clear();
        this.activeOrgId = null;
        this.volatileAccessToken = null;
        this.accessTokenExpiry = null;
        this.instanceUrl = null;
        this.orgId = null;
        this.userId = null;
        this.username = null;
        this.verifiedApiVersion = null;
        this.connectedSince = null;

        if (tokenStoragePath != null && Files.exists(tokenStoragePath)) {
            try {
                Files.delete(tokenStoragePath);
            } catch (Exception ignored) {}
        }
    }

    public Path getKeystorePath() {
        return keystorePath;
    }

    public Path getTokenStoragePath() {
        return tokenStoragePath;
    }
}
