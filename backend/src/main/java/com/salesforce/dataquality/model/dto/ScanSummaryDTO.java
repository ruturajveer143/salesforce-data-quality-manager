package com.salesforce.dataquality.model.dto;

import java.time.Instant;

public class ScanSummaryDTO {
    private String sObjectType;
    private int totalRecordsScanned;
    private int duplicateClusterCount;
    private int qualityIssueCount;
    private long scanDurationMs;
    private Instant scanTimestamp;

    public ScanSummaryDTO() {}

    public ScanSummaryDTO(String sObjectType, int totalRecordsScanned, int duplicateClusterCount,
                          int qualityIssueCount, long scanDurationMs, Instant scanTimestamp) {
        this.sObjectType = sObjectType;
        this.totalRecordsScanned = totalRecordsScanned;
        this.duplicateClusterCount = duplicateClusterCount;
        this.qualityIssueCount = qualityIssueCount;
        this.scanDurationMs = scanDurationMs;
        this.scanTimestamp = scanTimestamp;
    }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public int getTotalRecordsScanned() { return totalRecordsScanned; }
    public void setTotalRecordsScanned(int totalRecordsScanned) { this.totalRecordsScanned = totalRecordsScanned; }

    public int getDuplicateClusterCount() { return duplicateClusterCount; }
    public void setDuplicateClusterCount(int duplicateClusterCount) { this.duplicateClusterCount = duplicateClusterCount; }

    public int getQualityIssueCount() { return qualityIssueCount; }
    public void setQualityIssueCount(int qualityIssueCount) { this.qualityIssueCount = qualityIssueCount; }

    public long getScanDurationMs() { return scanDurationMs; }
    public void setScanDurationMs(long scanDurationMs) { this.scanDurationMs = scanDurationMs; }

    public Instant getScanTimestamp() { return scanTimestamp; }
    public void setScanTimestamp(Instant scanTimestamp) { this.scanTimestamp = scanTimestamp; }
}
