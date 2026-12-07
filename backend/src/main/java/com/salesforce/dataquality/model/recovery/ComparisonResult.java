package com.salesforce.dataquality.model.recovery;

import java.util.ArrayList;
import java.util.List;

/**
 * Phase 2R: Snapshot Comparison Result.
 * Aggregates all detected differences between a local snapshot and the active Salesforce state.
 */
public class ComparisonResult {

    private String snapshotId;
    private String orgId;
    private String sObjectType;
    private int totalSnapshotRecords;
    private int matchingRecords;
    private int missingRecords;
    private int recordsWithDifferences;
    private int totalFieldDifferences;
    private int clearedFieldsCount;
    private List<FieldDiffEntry> diffs = new ArrayList<>();
    private List<String> missingRecordIds = new ArrayList<>();

    public ComparisonResult() {}

    public String getSnapshotId() { return snapshotId; }
    public void setSnapshotId(String snapshotId) { this.snapshotId = snapshotId; }

    public String getOrgId() { return orgId; }
    public void setOrgId(String orgId) { this.orgId = orgId; }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public int getTotalSnapshotRecords() { return totalSnapshotRecords; }
    public void setTotalSnapshotRecords(int totalSnapshotRecords) { this.totalSnapshotRecords = totalSnapshotRecords; }

    public int getMatchingRecords() { return matchingRecords; }
    public void setMatchingRecords(int matchingRecords) { this.matchingRecords = matchingRecords; }

    public int getMissingRecords() { return missingRecords; }
    public void setMissingRecords(int missingRecords) { this.missingRecords = missingRecords; }

    public int getRecordsWithDifferences() { return recordsWithDifferences; }
    public void setRecordsWithDifferences(int recordsWithDifferences) { this.recordsWithDifferences = recordsWithDifferences; }

    public int getTotalFieldDifferences() { return totalFieldDifferences; }
    public void setTotalFieldDifferences(int totalFieldDifferences) { this.totalFieldDifferences = totalFieldDifferences; }

    public int getClearedFieldsCount() { return clearedFieldsCount; }
    public void setClearedFieldsCount(int clearedFieldsCount) { this.clearedFieldsCount = clearedFieldsCount; }

    public List<FieldDiffEntry> getDiffs() { return diffs; }
    public void setDiffs(List<FieldDiffEntry> diffs) { this.diffs = diffs != null ? diffs : new ArrayList<>(); }

    public List<String> getMissingRecordIds() { return missingRecordIds; }
    public void setMissingRecordIds(List<String> missingRecordIds) { this.missingRecordIds = missingRecordIds != null ? missingRecordIds : new ArrayList<>(); }

    public void addDiff(FieldDiffEntry diff) {
        if (diff != null) {
            this.diffs.add(diff);
            if (diff.getDiffType() != FieldDiffEntry.DiffType.UNCHANGED) {
                this.totalFieldDifferences++;
                if (diff.getDiffType() == FieldDiffEntry.DiffType.CLEARED) {
                    this.clearedFieldsCount++;
                }
            }
        }
    }

    public java.util.Map<String, Object> toMap() {
        java.util.Map<String, Object> map = new java.util.LinkedHashMap<>();
        map.put("snapshotId", snapshotId);
        map.put("orgId", orgId);
        map.put("sObjectType", sObjectType);
        map.put("totalSnapshotRecords", totalSnapshotRecords);
        map.put("matchingRecords", matchingRecords);
        map.put("missingRecords", missingRecords);
        map.put("recordsWithDifferences", recordsWithDifferences);
        map.put("totalFieldDifferences", totalFieldDifferences);
        map.put("clearedFieldsCount", clearedFieldsCount);
        List<java.util.Map<String, Object>> diffList = new ArrayList<>();
        for (FieldDiffEntry d : diffs) {
            diffList.add(d.toMap());
        }
        map.put("diffs", diffList);
        map.put("missingRecordIds", missingRecordIds);
        return map;
    }

    public String toJson() {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"snapshotId\":\"").append(escape(snapshotId)).append("\",");
        sb.append("\"orgId\":\"").append(escape(orgId)).append("\",");
        sb.append("\"sObjectType\":\"").append(escape(sObjectType)).append("\",");
        sb.append("\"totalSnapshotRecords\":").append(totalSnapshotRecords).append(",");
        sb.append("\"matchingRecords\":").append(matchingRecords).append(",");
        sb.append("\"missingRecords\":").append(missingRecords).append(",");
        sb.append("\"recordsWithDifferences\":").append(recordsWithDifferences).append(",");
        sb.append("\"totalFieldDifferences\":").append(totalFieldDifferences).append(",");
        sb.append("\"clearedFieldsCount\":").append(clearedFieldsCount).append(",");
        sb.append("\"missingRecordIds\":[");
        for (int i = 0; i < missingRecordIds.size(); i++) {
            sb.append("\"").append(escape(missingRecordIds.get(i))).append("\"");
            if (i < missingRecordIds.size() - 1) sb.append(",");
        }
        sb.append("],\"diffs\":[");
        for (int i = 0; i < diffs.size(); i++) {
            FieldDiffEntry d = diffs.get(i);
            sb.append("{");
            sb.append("\"recordId\":\"").append(escape(d.getRecordId())).append("\",");
            sb.append("\"recordName\":\"").append(escape(d.getRecordName())).append("\",");
            sb.append("\"fieldName\":\"").append(escape(d.getFieldName())).append("\",");
            sb.append("\"fieldLabel\":\"").append(escape(d.getFieldLabel())).append("\",");
            sb.append("\"snapshotValue\":").append(d.getSnapshotValue() != null ? "\"" + escape(String.valueOf(d.getSnapshotValue())) + "\"" : "null").append(",");
            sb.append("\"currentValue\":").append(d.getCurrentValue() != null ? "\"" + escape(String.valueOf(d.getCurrentValue())) + "\"" : "null").append(",");
            sb.append("\"diffType\":\"").append(d.getDiffType() != null ? d.getDiffType().name() : "UNCHANGED").append("\",");
            sb.append("\"isReadOnly\":").append(d.isReadOnly()).append(",");
            sb.append("\"canRestore\":").append(d.isCanRestore()).append(",");
            sb.append("\"reason\":").append(d.getReason() != null ? "\"" + escape(d.getReason()) + "\"" : "null");
            sb.append("}");
            if (i < diffs.size() - 1) sb.append(",");
        }
        sb.append("]}");
        return sb.toString();
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t");
    }
}
