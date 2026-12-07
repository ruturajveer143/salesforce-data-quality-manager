package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

public class SessionTokenServiceTest {

    @Test
    public void testTokenGenerationIs256BitHex() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        SessionTokenService service = new SessionTokenService(props);

        String token = service.getActiveToken();
        assertNotNull(token);
        // 256 bits = 32 bytes = 64 hex characters
        assertEquals(64, token.length(), "Token must be 64 hex chars (256 bits)");
        assertTrue(token.matches("^[0-9a-f]{64}$"), "Token must contain lowercase hex characters");
    }

    @Test
    public void testValidationSuccessAndFailure() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        SessionTokenService service = new SessionTokenService(props);

        String active = service.getActiveToken();
        assertTrue(service.validateToken(active));
        assertFalse(service.validateToken("invalid-token"));
        assertFalse(service.validateToken(null));
        assertFalse(service.validateToken(""));
    }

    @Test
    public void testRotationWithGracePeriod() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        props.getSecurity().setTokenRotationGracePeriodSeconds(60);
        SessionTokenService service = new SessionTokenService(props);

        String initialToken = service.getActiveToken();
        String newToken = service.rotateToken();

        assertNotEquals(initialToken, newToken);
        assertEquals(64, newToken.length());

        // During grace period, both new token and initial token validate
        assertTrue(service.validateToken(newToken), "New token must validate");
        assertTrue(service.validateToken(initialToken), "Old token must validate during grace period");
    }
}
