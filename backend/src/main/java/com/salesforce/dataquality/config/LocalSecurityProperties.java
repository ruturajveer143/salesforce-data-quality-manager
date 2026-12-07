package com.salesforce.dataquality.config;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.context.annotation.Configuration;

/**
 * Configuration properties for loopback security, audit retention, and custom object consolidation.
 */
@Configuration
@ConfigurationProperties(prefix = "dataquality")
public class LocalSecurityProperties {

    public enum RecordIdStorageMode {
        HASHED,
        PSEUDONYMIZED,
        FULL,
        NONE
    }

    private AuditConfig audit = new AuditConfig();
    private SecurityConfig security = new SecurityConfig();
    private ConsolidationConfig consolidation = new ConsolidationConfig();
    private PhoneConfig phone = new PhoneConfig();
    private CacheConfig cache = new CacheConfig();

    public static class AuditConfig {
        private RecordIdStorageMode recordIdMode = RecordIdStorageMode.HASHED;
        private int retentionDays = 30;
        private boolean autoPurgeEnabled = true;

        public RecordIdStorageMode getRecordIdMode() { return recordIdMode; }
        public void setRecordIdMode(RecordIdStorageMode recordIdMode) { this.recordIdMode = recordIdMode; }
        public int getRetentionDays() { return retentionDays; }
        public void setRetentionDays(int retentionDays) { this.retentionDays = retentionDays; }
        public boolean isAutoPurgeEnabled() { return autoPurgeEnabled; }
        public void setAutoPurgeEnabled(boolean autoPurgeEnabled) { this.autoPurgeEnabled = autoPurgeEnabled; }
    }

    public static class SecurityConfig {
        private int tokenLengthBits = 256;
        // SEC-06 Remediation: Exact Extension ID allowlisting (default development ID, configurable in application.yml)
        private String allowedExtensionId = "ikjppnacdcbkblmpnlaeaaofmnopgbjk";
        private String allowedOriginPrefix = "chrome-extension://";
        private int tokenRotationGracePeriodSeconds = 60;
        // SEC-07 Remediation: Local pairing secret configuration
        private String pairingKeyPath = null;
        private boolean enforceExactOrigin = true;

        public int getTokenLengthBits() { return tokenLengthBits; }
        public void setTokenLengthBits(int tokenLengthBits) { this.tokenLengthBits = tokenLengthBits; }
        public String getAllowedExtensionId() { return allowedExtensionId; }
        public void setAllowedExtensionId(String allowedExtensionId) { this.allowedExtensionId = allowedExtensionId; }
        public String getAllowedOriginPrefix() { return allowedOriginPrefix; }
        public void setAllowedOriginPrefix(String allowedOriginPrefix) { this.allowedOriginPrefix = allowedOriginPrefix; }
        public int getTokenRotationGracePeriodSeconds() { return tokenRotationGracePeriodSeconds; }
        public void setTokenRotationGracePeriodSeconds(int tokenRotationGracePeriodSeconds) {
            this.tokenRotationGracePeriodSeconds = tokenRotationGracePeriodSeconds;
        }
        public String getPairingKeyPath() { return pairingKeyPath; }
        public void setPairingKeyPath(String pairingKeyPath) { this.pairingKeyPath = pairingKeyPath; }
        public boolean isEnforceExactOrigin() { return enforceExactOrigin; }
        public void setEnforceExactOrigin(boolean enforceExactOrigin) { this.enforceExactOrigin = enforceExactOrigin; }

        public String getExpectedOrigin() {
            return "chrome-extension://" + (allowedExtensionId != null ? allowedExtensionId : "");
        }
    }

    public static class ConsolidationConfig {
        // Condition 3: Default is null. Does not assume Status__c exists.
        private String archiveFieldName = null;
        private String archiveValue = "Merged";

        public String getArchiveFieldName() { return archiveFieldName; }
        public void setArchiveFieldName(String archiveFieldName) { this.archiveFieldName = archiveFieldName; }
        public String getArchiveValue() { return archiveValue; }
        public void setArchiveValue(String archiveValue) { this.archiveValue = archiveValue; }
    }

    public static class PhoneConfig {
        private String defaultRegion = "US";
        private boolean enforceExplicitCountryCode = false;

        public String getDefaultRegion() { return defaultRegion; }
        public void setDefaultRegion(String defaultRegion) { this.defaultRegion = defaultRegion; }
        public boolean isEnforceExplicitCountryCode() { return enforceExplicitCountryCode; }
        public void setEnforceExplicitCountryCode(boolean enforceExplicitCountryCode) {
            this.enforceExplicitCountryCode = enforceExplicitCountryCode;
        }
    }

    public static class CacheConfig {
        private int ttlMinutes = 30;

        public int getTtlMinutes() { return ttlMinutes; }
        public void setTtlMinutes(int ttlMinutes) { this.ttlMinutes = ttlMinutes; }
    }

    public AuditConfig getAudit() { return audit; }
    public void setAudit(AuditConfig audit) { this.audit = audit; }
    public SecurityConfig getSecurity() { return security; }
    public void setSecurity(SecurityConfig security) { this.security = security; }
    public ConsolidationConfig getConsolidation() { return consolidation; }
    public void setConsolidation(ConsolidationConfig consolidation) { this.consolidation = consolidation; }
    public PhoneConfig getPhone() { return phone; }
    public void setPhone(PhoneConfig phone) { this.phone = phone; }
    public CacheConfig getCache() { return cache; }
    public void setCache(CacheConfig cache) { this.cache = cache; }
}
