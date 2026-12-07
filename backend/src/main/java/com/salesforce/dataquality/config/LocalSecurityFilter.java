package com.salesforce.dataquality.config;

import com.salesforce.dataquality.service.LocalPairingSecretManager;
import com.salesforce.dataquality.service.SessionTokenService;
import jakarta.servlet.*;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;

import java.io.IOException;

/**
 * Security filter enforcing:
 * 1. Loopback origin validation (127.0.0.1 / localhost only)
 * 2. SEC-06 Remediation: Exact Extension ID Origin verification (rejects prefix-only matches)
 * 3. SEC-07 Remediation: Secure token provisioning with local pairing key defense against non-browser callers
 * 4. 256-bit cryptographically secure session token check (X-Extension-Session-Token header)
 */
@Component
public class LocalSecurityFilter implements Filter {

    public static final String SESSION_TOKEN_HEADER = "X-Extension-Session-Token";
    public static final String PAIRING_KEY_HEADER = "X-Local-Pairing-Key";

    private final SessionTokenService sessionTokenService;
    private final LocalSecurityProperties properties;
    private final LocalPairingSecretManager pairingSecretManager;

    public LocalSecurityFilter(SessionTokenService sessionTokenService,
                               LocalSecurityProperties properties,
                               LocalPairingSecretManager pairingSecretManager) {
        this.sessionTokenService = sessionTokenService;
        this.properties = properties;
        this.pairingSecretManager = pairingSecretManager != null ? pairingSecretManager : new LocalPairingSecretManager();
    }

    public LocalSecurityFilter(SessionTokenService sessionTokenService, LocalSecurityProperties properties) {
        this(sessionTokenService, properties, new LocalPairingSecretManager());
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {

        HttpServletRequest httpRequest = (HttpServletRequest) request;
        HttpServletResponse httpResponse = (HttpServletResponse) response;

        String path = httpRequest.getRequestURI();
        String method = httpRequest.getMethod();

        // Allow CORS preflight OPTIONS requests to proceed so browser can perform handshake
        if ("OPTIONS".equalsIgnoreCase(method)) {
            chain.doFilter(request, response);
            return;
        }

        // 1. Enforce local loopback address restriction
        String remoteAddr = httpRequest.getRemoteAddr();
        if (!"127.0.0.1".equals(remoteAddr) && !"0:0:0:0:0:0:0:1".equals(remoteAddr) && !"localhost".equalsIgnoreCase(remoteAddr)) {
            httpResponse.setStatus(HttpServletResponse.SC_FORBIDDEN);
            httpResponse.setContentType("application/json");
            httpResponse.getWriter().write("{\"error\":\"Forbidden: Local loopback connections only\"}");
            return;
        }

        // 2. SEC-06: Exact Origin validation when Origin header is present
        // Strictly allows ONLY the configured Chrome Extension Origin.
        // Zero localhost browser origin exceptions are permitted.
        String origin = httpRequest.getHeader("Origin");
        String expectedOrigin = properties.getSecurity().getExpectedOrigin();

        if (origin != null && !origin.trim().isEmpty()) {
            boolean isAuthorizedOrigin = origin.equals(expectedOrigin);

            if (!isAuthorizedOrigin) {
                httpResponse.setStatus(HttpServletResponse.SC_FORBIDDEN);
                httpResponse.setContentType("application/json");
                httpResponse.getWriter().write("{\"error\":\"Forbidden: Unauthorized request origin (" + origin + ")\"}");
                return;
            }
        }

        // 3a. SEC-07: Pairing endpoint authorization
        if (path.startsWith("/api/security/pair")) {
            if (origin == null || !origin.equals(expectedOrigin)) {
                httpResponse.setStatus(HttpServletResponse.SC_FORBIDDEN);
                httpResponse.setContentType("application/json");
                httpResponse.getWriter().write("{\"error\":\"Forbidden: Unauthorized request origin (" + origin + ")\"}");
                return;
            }
            chain.doFilter(request, response);
            return;
        }

        // 3b. SEC-07: Handshake endpoint authorization with Paired Client Secret check
        // Defends against Local Process Origin Spoofing
        if (path.startsWith("/api/security/handshake")) {
            if (origin == null || !origin.equals(expectedOrigin)) {
                httpResponse.setStatus(HttpServletResponse.SC_FORBIDDEN);
                httpResponse.setContentType("application/json");
                httpResponse.getWriter().write("{\"error\":\"Forbidden: Unauthorized request origin (" + origin + ")\"}");
                return;
            }

            String clientSecret = httpRequest.getHeader("X-Extension-Client-Secret");
            if (clientSecret == null || clientSecret.trim().isEmpty()) {
                clientSecret = httpRequest.getHeader(PAIRING_KEY_HEADER);
            }

            if (pairingSecretManager == null || !pairingSecretManager.validateClientSecret(clientSecret)) {
                httpResponse.setStatus(HttpServletResponse.SC_FORBIDDEN);
                httpResponse.setContentType("application/json");
                httpResponse.getWriter().write("{\"error\":\"Forbidden: Extension is not paired with local backend. User approval required.\",\"status\":\"UNPAIRED\"}");
                return;
            }

            chain.doFilter(request, response);
            return;
        }

        // 4. Validate 256-bit session token on all protected /api/ routes
        if (path.startsWith("/api/")) {
            String tokenHeader = httpRequest.getHeader(SESSION_TOKEN_HEADER);
            if (!sessionTokenService.validateToken(tokenHeader)) {
                httpResponse.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
                httpResponse.setContentType("application/json");
                httpResponse.getWriter().write("{\"error\":\"Unauthorized: Invalid or missing 256-bit session token\"}");
                return;
            }
        }

        chain.doFilter(request, response);
    }
}
