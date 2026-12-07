package com.salesforce.dataquality.model.impact;

/**
 * Summary of related child records grouped by related object type.
 */
public class RelatedObjectSummary {

    private String relatedObjectApiName;
    private String relationshipField;
    private int childRecordCount;
    private boolean reparentingSupported;
    private String actionSummary;

    public RelatedObjectSummary() {}

    public RelatedObjectSummary(String relatedObjectApiName, String relationshipField,
                                int childRecordCount, boolean reparentingSupported, String actionSummary) {
        this.relatedObjectApiName = relatedObjectApiName;
        this.relationshipField = relationshipField;
        this.childRecordCount = childRecordCount;
        this.reparentingSupported = reparentingSupported;
        this.actionSummary = actionSummary;
    }

    public String getRelatedObjectApiName() {
        return relatedObjectApiName;
    }

    public void setRelatedObjectApiName(String relatedObjectApiName) {
        this.relatedObjectApiName = relatedObjectApiName;
    }

    public String getRelationshipField() {
        return relationshipField;
    }

    public void setRelationshipField(String relationshipField) {
        this.relationshipField = relationshipField;
    }

    public int getChildRecordCount() {
        return childRecordCount;
    }

    public void setChildRecordCount(int childRecordCount) {
        this.childRecordCount = childRecordCount;
    }

    public boolean isReparentingSupported() {
        return reparentingSupported;
    }

    public void setReparentingSupported(boolean reparentingSupported) {
        this.reparentingSupported = reparentingSupported;
    }

    public String getActionSummary() {
        return actionSummary;
    }

    public void setActionSummary(String actionSummary) {
        this.actionSummary = actionSummary;
    }
}
