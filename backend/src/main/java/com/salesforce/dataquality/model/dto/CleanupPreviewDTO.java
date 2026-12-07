package com.salesforce.dataquality.model.dto;

public class CleanupPreviewDTO {
    private String recordId;
    private String recordName;
    private String fieldName;
    private String currentValue;
    private String proposedValue;
    private String ruleApplied;
    private String severity; // INFO, WARNING
    private boolean approved;

    public CleanupPreviewDTO() {}

    public CleanupPreviewDTO(String recordId, String recordName, String fieldName, String currentValue,
                             String proposedValue, String ruleApplied, String severity, boolean approved) {
        this.recordId = recordId;
        this.recordName = recordName;
        this.fieldName = fieldName;
        this.currentValue = currentValue;
        this.proposedValue = proposedValue;
        this.ruleApplied = ruleApplied;
        this.severity = severity;
        this.approved = approved;
    }

    public String getRecordId() { return recordId; }
    public void setRecordId(String recordId) { this.recordId = recordId; }

    public String getRecordName() { return recordName; }
    public void setRecordName(String recordName) { this.recordName = recordName; }

    public String getFieldName() { return fieldName; }
    public void setFieldName(String fieldName) { this.fieldName = fieldName; }

    public String getCurrentValue() { return currentValue; }
    public void setCurrentValue(String currentValue) { this.currentValue = currentValue; }

    public String getProposedValue() { return proposedValue; }
    public void setProposedValue(String proposedValue) { this.proposedValue = proposedValue; }

    public String getRuleApplied() { return ruleApplied; }
    public void setRuleApplied(String ruleApplied) { this.ruleApplied = ruleApplied; }

    public String getSeverity() { return severity; }
    public void setSeverity(String severity) { this.severity = severity; }

    public boolean isApproved() { return approved; }
    public void setApproved(boolean approved) { this.approved = approved; }
}
