package com.salesforce.dataquality.model.dto;

import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import java.util.List;

public class DuplicateGroupDTO {
    private String clusterId;
    private int confidenceScore; // 0 to 100%
    private List<String> matchReasons;
    private List<SalesforceRecord> records;
    private String suggestedMasterId;
    private String masterSelectionReason;

    public DuplicateGroupDTO() {}

    public DuplicateGroupDTO(String clusterId, int confidenceScore, List<String> matchReasons,
                             List<SalesforceRecord> records, String suggestedMasterId, String masterSelectionReason) {
        this.clusterId = clusterId;
        this.confidenceScore = confidenceScore;
        this.matchReasons = matchReasons;
        this.records = records;
        this.suggestedMasterId = suggestedMasterId;
        this.masterSelectionReason = masterSelectionReason;
    }

    public String getClusterId() { return clusterId; }
    public void setClusterId(String clusterId) { this.clusterId = clusterId; }

    public int getConfidenceScore() { return confidenceScore; }
    public void setConfidenceScore(int confidenceScore) { this.confidenceScore = confidenceScore; }

    public List<String> getMatchReasons() { return matchReasons; }
    public void setMatchReasons(List<String> matchReasons) { this.matchReasons = matchReasons; }

    public List<SalesforceRecord> getRecords() { return records; }
    public void setRecords(List<SalesforceRecord> records) { this.records = records; }

    public String getSuggestedMasterId() { return suggestedMasterId; }
    public void setSuggestedMasterId(String suggestedMasterId) { this.suggestedMasterId = suggestedMasterId; }

    public String getMasterSelectionReason() { return masterSelectionReason; }
    public void setMasterSelectionReason(String masterSelectionReason) { this.masterSelectionReason = masterSelectionReason; }
}
