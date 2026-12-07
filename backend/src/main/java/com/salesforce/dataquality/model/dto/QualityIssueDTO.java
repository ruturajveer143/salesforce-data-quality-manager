package com.salesforce.dataquality.model.dto;

public class QualityIssueDTO {

    public enum IssueType {
        MISSING_REQUIRED_FIELD,
        INVALID_PHONE_FORMAT,
        UNRESOLVED_COUNTRY_CODE,
        EMAIL_DOMAIN_TYPO_SUGGESTION,
        EXCESSIVE_WHITESPACE,
        INCONSISTENT_CASING
    }

    private String recordId;
    private String recordName;
    private String fieldName;
    private IssueType issueType;
    private String currentValue;
    private String suggestedCorrection;
    private String advisoryMessage;
    private boolean requiresUserApproval;

    public QualityIssueDTO() {}

    public QualityIssueDTO(String recordId, String recordName, String fieldName, IssueType issueType,
                           String currentValue, String suggestedCorrection, String advisoryMessage,
                           boolean requiresUserApproval) {
        this.recordId = recordId;
        this.recordName = recordName;
        this.fieldName = fieldName;
        this.issueType = issueType;
        this.currentValue = currentValue;
        this.suggestedCorrection = suggestedCorrection;
        this.advisoryMessage = advisoryMessage;
        this.requiresUserApproval = requiresUserApproval;
    }

    public String getRecordId() { return recordId; }
    public void setRecordId(String recordId) { this.recordId = recordId; }

    public String getRecordName() { return recordName; }
    public void setRecordName(String recordName) { this.recordName = recordName; }

    public String getFieldName() { return fieldName; }
    public void setFieldName(String fieldName) { this.fieldName = fieldName; }

    public IssueType getIssueType() { return issueType; }
    public void setIssueType(IssueType issueType) { this.issueType = issueType; }

    public String getCurrentValue() { return currentValue; }
    public void setCurrentValue(String currentValue) { this.currentValue = currentValue; }

    public String getSuggestedCorrection() { return suggestedCorrection; }
    public void setSuggestedCorrection(String suggestedCorrection) { this.suggestedCorrection = suggestedCorrection; }

    public String getAdvisoryMessage() { return advisoryMessage; }
    public void setAdvisoryMessage(String advisoryMessage) { this.advisoryMessage = advisoryMessage; }

    public boolean isRequiresUserApproval() { return requiresUserApproval; }
    public void setRequiresUserApproval(boolean requiresUserApproval) { this.requiresUserApproval = requiresUserApproval; }
}
