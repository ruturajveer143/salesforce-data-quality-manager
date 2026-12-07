package com.salesforce.dataquality.model.transaction;

/**
 * Detailed field-level change audit entry.
 * Captures before and after states with survivorship strategy and source record attribution.
 */
public class FieldAuditEntry {

    private String transactionId;
    private String sObjectType;
    private String recordId;
    private String fieldApiName;
    private String fieldLabel;
    private String oldValue;
    private String newValue;
    private String sourceRecordId;
    private String survivorshipStrategy;
    private String status; // APPLIED, SKIPPED, FAILED
    private String errorMessage;

    public FieldAuditEntry() {}

    public FieldAuditEntry(String transactionId, String sObjectType, String recordId,
                           String fieldApiName, String fieldLabel, String oldValue,
                           String newValue, String sourceRecordId, String survivorshipStrategy,
                           String status) {
        this.transactionId = transactionId;
        this.sObjectType = sObjectType;
        this.recordId = recordId;
        this.fieldApiName = fieldApiName;
        this.fieldLabel = fieldLabel != null ? fieldLabel : fieldApiName;
        this.oldValue = oldValue;
        this.newValue = newValue;
        this.sourceRecordId = sourceRecordId;
        this.survivorshipStrategy = survivorshipStrategy;
        this.status = status;
    }

    public String getTransactionId() {
        return transactionId;
    }

    public void setTransactionId(String transactionId) {
        this.transactionId = transactionId;
    }

    public String getSObjectType() {
        return sObjectType;
    }

    public void setSObjectType(String sObjectType) {
        this.sObjectType = sObjectType;
    }

    public String getRecordId() {
        return recordId;
    }

    public void setRecordId(String recordId) {
        this.recordId = recordId;
    }

    public String getFieldApiName() {
        return fieldApiName;
    }

    public void setFieldApiName(String fieldApiName) {
        this.fieldApiName = fieldApiName;
    }

    public String getFieldLabel() {
        return fieldLabel;
    }

    public void setFieldLabel(String fieldLabel) {
        this.fieldLabel = fieldLabel;
    }

    public String getOldValue() {
        return oldValue;
    }

    public void setOldValue(String oldValue) {
        this.oldValue = oldValue;
    }

    public String getNewValue() {
        return newValue;
    }

    public void setNewValue(String newValue) {
        this.newValue = newValue;
    }

    public String getSourceRecordId() {
        return sourceRecordId;
    }

    public void setSourceRecordId(String sourceRecordId) {
        this.sourceRecordId = sourceRecordId;
    }

    public String getSurvivorshipStrategy() {
        return survivorshipStrategy;
    }

    public void setSurvivorshipStrategy(String survivorshipStrategy) {
        this.survivorshipStrategy = survivorshipStrategy;
    }

    public String getStatus() {
        return status;
    }

    public void setStatus(String status) {
        this.status = status;
    }

    public String getErrorMessage() {
        return errorMessage;
    }

    public void setErrorMessage(String errorMessage) {
        this.errorMessage = errorMessage;
    }
}
