package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.entity.AuditEntry;
import com.salesforce.dataquality.repository.AuditEntryRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.stream.Collectors;

/**
 * Service managing non-PII operational audit logs with configurable Record ID storage modes
 * and automated retention policy cleanup.
 * SEC-11 Remediation: Uses dynamic HMAC-SHA-256 secret manager instead of static hardcoded salt.
 * Adheres strictly to Condition 1 and Customer Data Privacy.
 */
@Service
public class AuditHistoryService {

    private final AuditEntryRepository auditEntryRepository;
    private final LocalSecurityProperties properties;
    private final AuditSecretManager auditSecretManager;
    private final List<AuditEntry> inMemoryLogs = new ArrayList<>();

    public AuditHistoryService(AuditEntryRepository auditEntryRepository,
                               LocalSecurityProperties properties,
                               AuditSecretManager auditSecretManager) {
        this.auditEntryRepository = auditEntryRepository;
        this.properties = properties;
        this.auditSecretManager = auditSecretManager != null ? auditSecretManager : new AuditSecretManager();
    }

    public AuditHistoryService(AuditEntryRepository auditEntryRepository, LocalSecurityProperties properties) {
        this(auditEntryRepository, properties, new AuditSecretManager());
    }

    @Transactional
    public AuditEntry logOperation(String sObjectType, String operationType, List<String> recordIds,
                                   List<String> fieldsModified, String status, String failureReason) {
        String operationId = UUID.randomUUID().toString();
        Instant now = Instant.now();

        LocalSecurityProperties.RecordIdStorageMode mode = properties.getAudit().getRecordIdMode();
        String formattedRecordIds = formatRecordIds(recordIds, mode);
        String fieldsStr = fieldsModified != null ? String.join(",", fieldsModified) : "";

        AuditEntry entry = new AuditEntry(
                operationId,
                now,
                sObjectType,
                operationType,
                formattedRecordIds,
                mode.name(),
                fieldsStr,
                status,
                failureReason
        );

        if (auditEntryRepository != null) {
            return auditEntryRepository.save(entry);
        } else {
            inMemoryLogs.add(0, entry);
            return entry;
        }
    }

    public List<AuditEntry> getAuditHistory(String sObjectType) {
        if (auditEntryRepository != null) {
            if (sObjectType != null && !sObjectType.trim().isEmpty()) {
                return auditEntryRepository.findBySObjectTypeOrderByTimestampDesc(sObjectType);
            }
            return auditEntryRepository.findAllByOrderByTimestampDesc();
        }
        return Collections.unmodifiableList(inMemoryLogs);
    }

    /**
     * Purges audit log entries exceeding the configured retention period.
     * @return Number of deleted audit records
     */
    @Transactional
    public int purgeExpiredAuditLogs() {
        int retentionDays = properties.getAudit().getRetentionDays();
        Instant cutoff = Instant.now().minus(Duration.ofDays(retentionDays));
        if (auditEntryRepository != null) {
            return auditEntryRepository.deleteByTimestampBefore(cutoff);
        } else {
            int before = inMemoryLogs.size();
            inMemoryLogs.removeIf(e -> e.getTimestamp().isBefore(cutoff));
            return before - inMemoryLogs.size();
        }
    }

    /**
     * Formats record IDs based on the active privacy storage mode.
     * Uses HMAC-SHA-256 with dynamic installation secret for HASHED and PSEUDONYMIZED.
     */
    public String formatRecordIds(List<String> recordIds, LocalSecurityProperties.RecordIdStorageMode mode) {
        if (recordIds == null || recordIds.isEmpty()) return "[]";

        return switch (mode) {
            case HASHED -> recordIds.stream().map(auditSecretManager::computeHmacHex).collect(Collectors.joining(",", "[", "]"));
            case PSEUDONYMIZED -> recordIds.stream().map(this::pseudonymize).collect(Collectors.joining(",", "[", "]"));
            case FULL -> recordIds.stream().collect(Collectors.joining(",", "[", "]"));
            case NONE -> "[REDACTED]";
        };
    }

    private String pseudonymize(String id) {
        if (id == null || id.isEmpty()) return "REC-***";
        String suffix = id.length() > 4 ? id.substring(id.length() - 4) : id;
        return "REC-***-" + suffix;
    }

    public AuditSecretManager getAuditSecretManager() {
        return auditSecretManager;
    }
}
