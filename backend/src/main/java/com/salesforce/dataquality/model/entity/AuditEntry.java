package com.salesforce.dataquality.model.entity;

import jakarta.persistence.*;
import java.time.Instant;

/**
 * Audit log entity stored in embedded H2.
 * Stores strictly operational metadata - ZERO customer PII.
 * Record IDs are stored in the user-configured mode (HASHED, PSEUDONYMIZED, FULL, or NONE).
 */
@Entity
@Table(name = "audit_log", indexes = {
    @Index(name = "idx_audit_timestamp", columnList = "timestamp")
})
public class AuditEntry {

    @Id
    @Column(name = "operation_id", length = 64, nullable = false)
    private String operationId;

    @Column(name = "timestamp", nullable = false)
    private Instant timestamp;

    @Column(name = "sobject_type", length = 80, nullable = false)
    private String sObjectType;

    @Column(name = "operation_type", length = 40, nullable = false)
    private String operationType; // BULK_CLEANUP, MERGE, COMPENSATING_ACTION

    @Column(name = "record_ids", length = 4000, nullable = false)
    private String recordIdsRepresentation;

    @Column(name = "storage_mode", length = 20, nullable = false)
    private String storageMode;

    @Column(name = "fields_modified", length = 1000)
    private String fieldsModified;

    @Column(name = "status", length = 30, nullable = false)
    private String status; // SUCCESS, FAILED, PARTIAL

    @Column(name = "failure_reason", length = 1000)
    private String failureReason;

    public AuditEntry() {}

    public AuditEntry(String operationId, Instant timestamp, String sObjectType, String operationType,
                      String recordIdsRepresentation, String storageMode, String fieldsModified,
                      String status, String failureReason) {
        this.operationId = operationId;
        this.timestamp = timestamp;
        this.sObjectType = sObjectType;
        this.operationType = operationType;
        this.recordIdsRepresentation = recordIdsRepresentation;
        this.storageMode = storageMode;
        this.fieldsModified = fieldsModified;
        this.status = status;
        this.failureReason = failureReason;
    }

    public String getOperationId() { return operationId; }
    public void setOperationId(String operationId) { this.operationId = operationId; }

    public Instant getTimestamp() { return timestamp; }
    public void setTimestamp(Instant timestamp) { this.timestamp = timestamp; }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public String getOperationType() { return operationType; }
    public void setOperationType(String operationType) { this.operationType = operationType; }

    public String getRecordIdsRepresentation() { return recordIdsRepresentation; }
    public void setRecordIdsRepresentation(String recordIdsRepresentation) { this.recordIdsRepresentation = recordIdsRepresentation; }

    public String getStorageMode() { return storageMode; }
    public void setStorageMode(String storageMode) { this.storageMode = storageMode; }

    public String getFieldsModified() { return fieldsModified; }
    public void setFieldsModified(String fieldsModified) { this.fieldsModified = fieldsModified; }

    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }

    public String getFailureReason() { return failureReason; }
    public void setFailureReason(String failureReason) { this.failureReason = failureReason; }
}
