package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.SalesforceOAuthService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * Spring Boot REST Controller handling Salesforce OAuth 2.0 PKCE flow.
 * Guarded by LocalSecurityFilter (strict Origin check & 256-bit session token).
 * Pure public-client PKCE: NO client secret is ever sent, requested, or exposed.
 */
@RestController
@RequestMapping("/api/oauth")
public class OAuthController {

    private final SalesforceOAuthService oAuthService;

    public OAuthController(SalesforceOAuthService oAuthService) {
        this.oAuthService = oAuthService != null ? oAuthService : new SalesforceOAuthService();
    }

    public OAuthController() {
        this(new SalesforceOAuthService());
    }

    @GetMapping("/config")
    public ResponseEntity<Map<String, String>> getConfig() {
        OAuthConfig config = oAuthService.getOAuthConfig();
        return ResponseEntity.ok(Map.of(
                "clientId", config.getClientId(),
                "loginEnv", config.getLoginEnv(),
                "redirectUri", config.getRedirectUri(),
                "scopes", config.getScopes()
        ));
    }

    @PostMapping("/config")
    public ResponseEntity<Map<String, String>> updateConfig(@RequestBody Map<String, String> body) {
        OAuthConfig config = oAuthService.getOAuthConfig();
        if (body.containsKey("clientId")) {
            config.setClientId(body.get("clientId"));
        }
        if (body.containsKey("loginEnv")) {
            config.setLoginEnv(body.get("loginEnv"));
        }
        try {
            config.saveConfiguration();
        } catch (Exception ignored) {}

        return ResponseEntity.ok(Map.of(
                "status", "SAVED",
                "clientId", config.getClientId(),
                "loginEnv", config.getLoginEnv()
        ));
    }

    @PostMapping("/initiate")
    public ResponseEntity<Map<String, String>> initiate(@RequestBody(required = false) Map<String, String> body) {
        String env = body != null ? body.get("environment") : null;
        String clientId = body != null ? body.get("clientId") : null;
        String redirectUri = body != null ? body.get("redirectUri") : null;

        try {
            Map<String, String> result = oAuthService.initiateAuthorization(env, clientId, redirectUri);
            return ResponseEntity.ok(result);
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        }
    }

    @PostMapping("/callback")
    public ResponseEntity<Map<String, Object>> callback(@RequestBody Map<String, String> body) {
        String txId = body.get("transactionId");
        String state = body.get("state");
        String code = body.get("code");
        String redirectUri = body.get("redirectUri");

        try {
            Map<String, Object> result = oAuthService.exchangeAuthorizationCode(txId, state, code, redirectUri);
            return ResponseEntity.ok(result);
        } catch (IllegalStateException | IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.status(502).body(Map.of("error", "Salesforce token exchange failure: " + e.getMessage()));
        }
    }

    @GetMapping("/status")
    public ResponseEntity<Map<String, Object>> getStatus() {
        return ResponseEntity.ok(oAuthService.getConnectionStatus());
    }

    @PostMapping("/refresh")
    public ResponseEntity<Map<String, Object>> refresh() {
        try {
            Map<String, Object> result = oAuthService.refreshAccessToken();
            return ResponseEntity.ok(result);
        } catch (Exception e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        }
    }

    @PostMapping("/disconnect")
    public ResponseEntity<Map<String, Object>> disconnect() {
        return ResponseEntity.ok(oAuthService.disconnect());
    }
}
