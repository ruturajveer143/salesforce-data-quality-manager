package com.salesforce.dataquality.model.transaction;

import com.salesforce.dataquality.model.impact.RelatedRecordImpact;

import java.time.Instant;
import java.util.*;

/**
 * Enterprise Merge Transaction record representing a single controlled merge operation.
 * Tracks the complete lifecycle from DRAFT/PREVIEWED through SUCCESS or FAILED.
 */
public class MergeTransaction {

    private String transactionId;
    private String orgId;
    private String sObjectType;
    private String masterRecordId;
    private String masterRecordName;
    private List<String> duplicateRecordIds = new ArrayList<>();
    private List<String> duplicateRecordNames = new ArrayList<>();
    private String executedBy = "System Administrator";
    private String createdAt;
    private String startedAt;
    private String completedAt;
    private TransactionStatus status = TransactionStatus.DRAFT;
    private String summary;
    private int totalRecordsProcessed;
    private int successfulOperations;
    private int failedOperations;
    private String errorDetails;
    private long durationMs;
    private boolean mock = true;
    private String source = "MOCK";
    private Map<String, String> survivorshipStrategies = new LinkedHashMap<>();
    private List<FieldAuditEntry> fieldChanges = new ArrayList<>();
    private List<RelatedRecordImpact> relatedRecordImpacts = new ArrayList<>();

    // Phase 2F: Salesforce Audit Persistence Synchronization Metadata
    private String salesforceSyncStatus = "PENDING"; // PENDING, SYNCED, FAILED, PENDING_RETRY
    private String salesforceRecordId;
    private String lastSyncAttemptAt;
    private String syncErrorMessage;
    private int syncRetryCount;

    public MergeTransaction() {
        this.transactionId = "TX-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        this.createdAt = Instant.now().toString();
    }

    public MergeTransaction(String transactionId, String sObjectType, String masterRecordId, List<String> duplicateRecordIds) {
        this.transactionId = transactionId != null ? transactionId : "TX-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        this.sObjectType = sObjectType;
        this.masterRecordId = masterRecordId;
        if (duplicateRecordIds != null) {
            this.duplicateRecordIds.addAll(duplicateRecordIds);
        }
        this.createdAt = Instant.now().toString();
        this.totalRecordsProcessed = 1 + (duplicateRecordIds != null ? duplicateRecordIds.size() : 0);
    }

    public boolean transitionTo(TransactionStatus newStatus) {
        if (this.status != null && !this.status.canTransitionTo(newStatus)) {
            return false;
        }
        this.status = newStatus;
        return true;
    }

    public String getTransactionId() {
        return transactionId;
    }

    public void setTransactionId(String transactionId) {
        this.transactionId = transactionId;
    }

    public String getOrgId() {
        return orgId;
    }

    public void setOrgId(String orgId) {
        this.orgId = orgId;
    }

    public String getSObjectType() {
        return sObjectType;
    }

    public void setSObjectType(String sObjectType) {
        this.sObjectType = sObjectType;
    }

    public String getMasterRecordId() {
        return masterRecordId;
    }

    public void setMasterRecordId(String masterRecordId) {
        this.masterRecordId = masterRecordId;
    }

    public String getMasterRecordName() {
        return masterRecordName;
    }

    public void setMasterRecordName(String masterRecordName) {
        this.masterRecordName = masterRecordName;
    }

    public List<String> getDuplicateRecordIds() {
        return duplicateRecordIds;
    }

    public void setDuplicateRecordIds(List<String> duplicateRecordIds) {
        this.duplicateRecordIds = duplicateRecordIds != null ? new ArrayList<>(duplicateRecordIds) : new ArrayList<>();
    }

    public List<String> getDuplicateRecordNames() {
        return duplicateRecordNames;
    }

    public void setDuplicateRecordNames(List<String> duplicateRecordNames) {
        this.duplicateRecordNames = duplicateRecordNames != null ? new ArrayList<>(duplicateRecordNames) : new ArrayList<>();
    }

    public String getExecutedBy() {
        return executedBy;
    }

    public void setExecutedBy(String executedBy) {
        this.executedBy = executedBy;
    }

    public String getCreatedAt() {
        return createdAt;
    }

    public void setCreatedAt(String createdAt) {
        this.createdAt = createdAt;
    }

    public String getStartedAt() {
        return startedAt;
    }

    public void setStartedAt(String startedAt) {
        this.startedAt = startedAt;
    }

    public String getCompletedAt() {
        return completedAt;
    }

    public void setCompletedAt(String completedAt) {
        this.completedAt = completedAt;
    }

    public TransactionStatus getStatus() {
        return status;
    }

    public void setStatus(TransactionStatus status) {
        this.status = status;
    }

    public String getSummary() {
        return summary;
    }

    public void setSummary(String summary) {
        this.summary = summary;
    }

    public int getTotalRecordsProcessed() {
        return totalRecordsProcessed;
    }

    public void setTotalRecordsProcessed(int totalRecordsProcessed) {
        this.totalRecordsProcessed = totalRecordsProcessed;
    }

    public int getSuccessfulOperations() {
        return successfulOperations;
    }

    public void setSuccessfulOperations(int successfulOperations) {
        this.successfulOperations = successfulOperations;
    }

    public int getFailedOperations() {
        return failedOperations;
    }

    public void setFailedOperations(int failedOperations) {
        this.failedOperations = failedOperations;
    }

    public String getErrorDetails() {
        return errorDetails;
    }

    public void setErrorDetails(String errorDetails) {
        this.errorDetails = errorDetails;
    }

    public long getDurationMs() {
        return durationMs;
    }

    public void setDurationMs(long durationMs) {
        this.durationMs = durationMs;
    }

    public boolean isMock() {
        return mock;
    }

    public void setMock(boolean mock) {
        this.mock = mock;
    }

    public String getSource() {
        return source;
    }

    public void setSource(String source) {
        this.source = source;
    }

    public Map<String, String> getSurvivorshipStrategies() {
        return survivorshipStrategies;
    }

    public void setSurvivorshipStrategies(Map<String, String> survivorshipStrategies) {
        this.survivorshipStrategies = survivorshipStrategies != null ? new LinkedHashMap<>(survivorshipStrategies) : new LinkedHashMap<>();
    }

    public List<FieldAuditEntry> getFieldChanges() {
        return fieldChanges;
    }

    public void setFieldChanges(List<FieldAuditEntry> fieldChanges) {
        this.fieldChanges = fieldChanges != null ? new ArrayList<>(fieldChanges) : new ArrayList<>();
    }

    public void addFieldChange(FieldAuditEntry entry) {
        this.fieldChanges.add(entry);
    }

    public List<RelatedRecordImpact> getRelatedRecordImpacts() {
        return relatedRecordImpacts;
    }

    public void setRelatedRecordImpacts(List<RelatedRecordImpact> relatedRecordImpacts) {
        this.relatedRecordImpacts = relatedRecordImpacts != null ? new ArrayList<>(relatedRecordImpacts) : new ArrayList<>();
    }

    public void addRelatedRecordImpact(RelatedRecordImpact impact) {
        this.relatedRecordImpacts.add(impact);
    }

    public String getSalesforceSyncStatus() {
        return salesforceSyncStatus != null ? salesforceSyncStatus : "PENDING";
    }

    public void setSalesforceSyncStatus(String salesforceSyncStatus) {
        this.salesforceSyncStatus = salesforceSyncStatus;
    }

    public String getSalesforceRecordId() {
        return salesforceRecordId;
    }

    public void setSalesforceRecordId(String salesforceRecordId) {
        this.salesforceRecordId = salesforceRecordId;
    }

    public String getLastSyncAttemptAt() {
        return lastSyncAttemptAt;
    }

    public void setLastSyncAttemptAt(String lastSyncAttemptAt) {
        this.lastSyncAttemptAt = lastSyncAttemptAt;
    }

    public String getSyncErrorMessage() {
        return syncErrorMessage;
    }

    public void setSyncErrorMessage(String syncErrorMessage) {
        this.syncErrorMessage = syncErrorMessage;
    }

    public int getSyncRetryCount() {
        return syncRetryCount;
    }

    public void setSyncRetryCount(int syncRetryCount) {
        this.syncRetryCount = syncRetryCount;
    }
}
