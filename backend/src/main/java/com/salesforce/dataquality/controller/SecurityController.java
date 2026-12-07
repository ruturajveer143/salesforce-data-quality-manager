package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.service.LocalPairingSecretManager;
import com.salesforce.dataquality.service.SessionTokenService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * Controller handling local loopback user pairing, session token provisioning, and rotation.
 */
@RestController
@RequestMapping("/api/security")
public class SecurityController {

    private final SessionTokenService sessionTokenService;
    private final LocalPairingSecretManager pairingSecretManager;

    public SecurityController(SessionTokenService sessionTokenService, LocalPairingSecretManager pairingSecretManager) {
        this.sessionTokenService = sessionTokenService;
        this.pairingSecretManager = pairingSecretManager != null ? pairingSecretManager : new LocalPairingSecretManager();
    }

    public SecurityController(SessionTokenService sessionTokenService) {
        this(sessionTokenService, new LocalPairingSecretManager());
    }

    /**
     * SEC-07: Pairing endpoint for user-approved pairing code verification.
     */
    @PostMapping("/pair")
    public ResponseEntity<Map<String, Object>> pair(@RequestBody(required = false) Map<String, String> body) {
        String code = body != null ? body.get("pairingCode") : null;
        LocalPairingSecretManager.PairingStatus status = (pairingSecretManager != null)
                ? pairingSecretManager.attemptPairing(code)
                : LocalPairingSecretManager.PairingStatus.INVALID_CODE;

        switch (status) {
            case SUCCESS:
                return ResponseEntity.ok(Map.of(
                        "status", "PAIRED",
                        "pairedClientSecret", pairingSecretManager.getPairedClientSecret(),
                        "sessionToken", sessionTokenService.getActiveToken()
                ));
            case EXPIRED:
                return ResponseEntity.status(403).body(Map.of("error", "Forbidden: Pairing code has expired", "status", "EXPIRED"));
            case ALREADY_CONSUMED:
                return ResponseEntity.status(403).body(Map.of("error", "Forbidden: Pairing code has already been consumed", "status", "ALREADY_CONSUMED"));
            case INVALID_CODE:
            default:
                return ResponseEntity.status(403).body(Map.of("error", "Forbidden: Invalid pairing code", "status", "INVALID_CODE"));
        }
    }

    /**
     * Handshake endpoint for the paired Chrome Extension to obtain the 256-bit session token.
     * Supports both GET and POST (Chrome MV3 extension background service worker uses POST to attach exact Origin).
     * Accessible strictly from 127.0.0.1 / localhost with valid client secret.
     */
    @RequestMapping(value = "/handshake", method = {RequestMethod.GET, RequestMethod.POST})
    public ResponseEntity<Map<String, Object>> handshake() {
        return ResponseEntity.ok(Map.of(
                "sessionToken", sessionTokenService.getActiveToken(),
                "tokenType", "256-bit-hex",
                "createdAt", sessionTokenService.getTokenCreatedAt().toString(),
                "status", "CONNECTED"
        ));
    }

    /**
     * Rotates the 256-bit session token with a 60-second grace period for in-flight requests.
     */
    @PostMapping("/rotate")
    public ResponseEntity<Map<String, Object>> rotate() {
        String newToken = sessionTokenService.rotateToken();
        return ResponseEntity.ok(Map.of(
                "sessionToken", newToken,
                "status", "ROTATED",
                "gracePeriodSeconds", 60
        ));
    }
}
