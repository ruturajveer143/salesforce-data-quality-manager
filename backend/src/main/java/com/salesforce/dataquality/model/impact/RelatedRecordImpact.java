package com.salesforce.dataquality.model.impact;

/**
 * Audit and preview model for a child/related record impacted by a merge operation.
 */
public class RelatedRecordImpact {

    private String relatedObjectApiName;
    private String childRecordId;
    private String childRecordName;
    private String originalParentId;
    private String newParentId;
    private String status; // REPARENTED, PRESERVED, FAILED
    private String errorDetails;

    public RelatedRecordImpact() {}

    public RelatedRecordImpact(String relatedObjectApiName, String childRecordId, String childRecordName,
                               String originalParentId, String newParentId, String status) {
        this.relatedObjectApiName = relatedObjectApiName;
        this.childRecordId = childRecordId;
        this.childRecordName = childRecordName;
        this.originalParentId = originalParentId;
        this.newParentId = newParentId;
        this.status = status;
    }

    public String getRelatedObjectApiName() {
        return relatedObjectApiName;
    }

    public void setRelatedObjectApiName(String relatedObjectApiName) {
        this.relatedObjectApiName = relatedObjectApiName;
    }

    public String getChildRecordId() {
        return childRecordId;
    }

    public void setChildRecordId(String childRecordId) {
        this.childRecordId = childRecordId;
    }

    public String getChildRecordName() {
        return childRecordName;
    }

    public void setChildRecordName(String childRecordName) {
        this.childRecordName = childRecordName;
    }

    public String getOriginalParentId() {
        return originalParentId;
    }

    public void setOriginalParentId(String originalParentId) {
        this.originalParentId = originalParentId;
    }

    public String getNewParentId() {
        return newParentId;
    }

    public void setNewParentId(String newParentId) {
        this.newParentId = newParentId;
    }

    public String getStatus() {
        return status;
    }

    public void setStatus(String status) {
        this.status = status;
    }

    public String getErrorDetails() {
        return errorDetails;
    }

    public void setErrorDetails(String errorDetails) {
        this.errorDetails = errorDetails;
    }
}
