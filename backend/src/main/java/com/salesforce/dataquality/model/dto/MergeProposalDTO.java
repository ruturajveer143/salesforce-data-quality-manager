package com.salesforce.dataquality.model.dto;

import java.util.List;
import java.util.Map;

/**
 * Merge & consolidation proposal.
 * Differentiates between standard objects (native merge API) and custom objects (attribute consolidation).
 * If archiveField is null, skips archival updates without assuming any status field exists.
 */
public class MergeProposalDTO {

    public enum MergeStrategy {
        SALESFORCE_NATIVE,
        ATTRIBUTE_CONSOLIDATION
    }

    private String sObjectType;
    private String masterRecordId;
    private List<String> secondaryRecordIds;
    private MergeStrategy mergeStrategy;
    private String archiveField; // Configurable; if null, archival update is skipped
    private String archiveValue;
    private boolean archivalUpdateWillBePerformed;
    private Map<String, String> fieldSurvivorDecisions; // fieldName -> recordId providing surviving value
    private String relatedRecordsSummary;
    private boolean reversible;
    private String safetyNotice;

    public MergeProposalDTO() {}

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public String getMasterRecordId() { return masterRecordId; }
    public void setMasterRecordId(String masterRecordId) { this.masterRecordId = masterRecordId; }

    public List<String> getSecondaryRecordIds() { return secondaryRecordIds; }
    public void setSecondaryRecordIds(List<String> secondaryRecordIds) { this.secondaryRecordIds = secondaryRecordIds; }

    public MergeStrategy getMergeStrategy() { return mergeStrategy; }
    public void setMergeStrategy(MergeStrategy mergeStrategy) { this.mergeStrategy = mergeStrategy; }

    public String getArchiveField() { return archiveField; }
    public void setArchiveField(String archiveField) { this.archiveField = archiveField; }

    public String getArchiveValue() { return archiveValue; }
    public void setArchiveValue(String archiveValue) { this.archiveValue = archiveValue; }

    public boolean isArchivalUpdateWillBePerformed() { return archivalUpdateWillBePerformed; }
    public void setArchivalUpdateWillBePerformed(boolean archivalUpdateWillBePerformed) {
        this.archivalUpdateWillBePerformed = archivalUpdateWillBePerformed;
    }

    public Map<String, String> getFieldSurvivorDecisions() { return fieldSurvivorDecisions; }
    public void setFieldSurvivorDecisions(Map<String, String> fieldSurvivorDecisions) {
        this.fieldSurvivorDecisions = fieldSurvivorDecisions;
    }

    public String getRelatedRecordsSummary() { return relatedRecordsSummary; }
    public void setRelatedRecordsSummary(String relatedRecordsSummary) {
        this.relatedRecordsSummary = relatedRecordsSummary;
    }

    public boolean isReversible() { return reversible; }
    public void setReversible(boolean reversible) { this.reversible = reversible; }

    public String getSafetyNotice() { return safetyNotice; }
    public void setSafetyNotice(String safetyNotice) { this.safetyNotice = safetyNotice; }
}
