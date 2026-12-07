package com.salesforce.dataquality.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.CorsRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * CORS configuration permitting only the authorized Chrome Extension origin.
 * Localhost browser origins are strictly prohibited (SEC-06 & Section 1).
 */
@Configuration
public class WebConfig implements WebMvcConfigurer {

    private final LocalSecurityProperties properties;

    public WebConfig(LocalSecurityProperties properties) {
        this.properties = properties;
    }

    public WebConfig() {
        this(new LocalSecurityProperties());
    }

    @Override
    public void addCorsMappings(CorsRegistry registry) {
        String expectedOrigin = properties.getSecurity().getExpectedOrigin();
        registry.addMapping("/api/**")
                .allowedOrigins(expectedOrigin)
                .allowedMethods("GET", "POST", "OPTIONS")
                .allowedHeaders("Content-Type", "Accept", "X-Extension-Session-Token", "X-Extension-Client-Secret", "X-Local-Pairing-Key")
                .exposedHeaders("X-Extension-Session-Token")
                .allowCredentials(false)
                .maxAge(3600);
    }
}
