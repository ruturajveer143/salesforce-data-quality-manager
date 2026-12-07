package com.salesforce.dataquality.config;

import java.io.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Properties;

/**
 * Local configurable OAuth 2.0 settings for Salesforce Developer Org authentication.
 * As a public client using PKCE (RFC 7636), no Consumer Secret is requested or stored.
 */
public class OAuthConfig {

    public static final String DEFAULT_REDIRECT_URI = "https://ikjppnacdcbkblmpnlaeaaofmnopgbjk.chromiumapp.org/";
    public static final String DEFAULT_SCOPES = "api refresh_token offline_access";

    public static final String PROD_LOGIN_URL = "https://login.salesforce.com";
    public static final String SANDBOX_LOGIN_URL = "https://test.salesforce.com";

    private final Path configFilePath;

    private String clientId = "";
    private String loginEnv = "PRODUCTION"; // "PRODUCTION" or "SANDBOX"
    private String redirectUri = DEFAULT_REDIRECT_URI;
    private String scopes = DEFAULT_SCOPES;

    public OAuthConfig() {
        this(resolveDefaultConfigPath());
    }

    public OAuthConfig(Path configFilePath) {
        this.configFilePath = configFilePath;
        loadConfiguration();
    }

    private static Path resolveDefaultConfigPath() {
        String userHome = System.getProperty("user.home");
        Path dir = Paths.get(userHome, ".salesforce-dqm");
        try {
            if (!Files.exists(dir)) {
                Files.createDirectories(dir);
            }
        } catch (IOException e) {
            dir = Paths.get(System.getProperty("java.io.tmpdir"), ".salesforce-dqm");
            try {
                if (!Files.exists(dir)) {
                    Files.createDirectories(dir);
                }
            } catch (IOException ignored) {}
        }
        return dir.resolve("oauth-config.properties");
    }

    public synchronized void loadConfiguration() {
        if (configFilePath != null && Files.exists(configFilePath)) {
            Properties props = new Properties();
            try (InputStream in = Files.newInputStream(configFilePath)) {
                props.load(in);
                this.clientId = props.getProperty("oauth.clientId", this.clientId).trim();
                this.loginEnv = props.getProperty("oauth.loginEnv", this.loginEnv).trim();
                this.redirectUri = props.getProperty("oauth.redirectUri", this.redirectUri).trim();
                this.scopes = props.getProperty("oauth.scopes", this.scopes).trim();
            } catch (Exception ignored) {
            }
        }
    }

    public synchronized void saveConfiguration() throws IOException {
        if (configFilePath == null) return;
        if (configFilePath.getParent() != null && !Files.exists(configFilePath.getParent())) {
            Files.createDirectories(configFilePath.getParent());
        }

        Properties props = new Properties();
        props.setProperty("oauth.clientId", this.clientId != null ? this.clientId : "");
        props.setProperty("oauth.loginEnv", this.loginEnv != null ? this.loginEnv : "PRODUCTION");
        props.setProperty("oauth.redirectUri", this.redirectUri != null ? this.redirectUri : DEFAULT_REDIRECT_URI);
        props.setProperty("oauth.scopes", this.scopes != null ? this.scopes : DEFAULT_SCOPES);

        try (OutputStream out = Files.newOutputStream(configFilePath)) {
            props.store(out, "Salesforce DQM - OAuth 2.0 PKCE Configuration (Public Client)");
        }
    }

    public String getLoginBaseUrl() {
        if ("SANDBOX".equalsIgnoreCase(this.loginEnv)) {
            return SANDBOX_LOGIN_URL;
        }
        return PROD_LOGIN_URL;
    }

    public String getAuthorizeUrl() {
        return getLoginBaseUrl() + "/services/oauth2/authorize";
    }

    public String getTokenUrl() {
        return getLoginBaseUrl() + "/services/oauth2/token";
    }

    public String getRevokeUrl(String instanceUrl) {
        if (instanceUrl != null && !instanceUrl.trim().isEmpty()) {
            return instanceUrl.replaceAll("/+$", "") + "/services/oauth2/revoke";
        }
        return getLoginBaseUrl() + "/services/oauth2/revoke";
    }

    // Getters and Setters
    public String getClientId() {
        return clientId;
    }

    public void setClientId(String clientId) {
        this.clientId = clientId != null ? clientId.trim() : "";
    }

    public String getLoginEnv() {
        return loginEnv;
    }

    public void setLoginEnv(String loginEnv) {
        if ("SANDBOX".equalsIgnoreCase(loginEnv)) {
            this.loginEnv = "SANDBOX";
        } else {
            this.loginEnv = "PRODUCTION";
        }
    }

    public String getRedirectUri() {
        return redirectUri;
    }

    public void setRedirectUri(String redirectUri) {
        this.redirectUri = redirectUri != null ? redirectUri.trim() : DEFAULT_REDIRECT_URI;
    }

    public String getScopes() {
        return scopes;
    }

    public void setScopes(String scopes) {
        this.scopes = scopes != null ? scopes.trim() : DEFAULT_SCOPES;
    }

    public Path getConfigFilePath() {
        return configFilePath;
    }
}
