package com.salesforce.dataquality.model.recovery;

import java.time.Instant;
import java.util.*;

/**
 * Phase 2R: Local Data Snapshot Model.
 * Represents a point-in-time snapshot of Salesforce records and field values
 * isolated strictly by Org ID and persisted locally under ~/.salesforce-dqm/snapshots/{orgId}/.
 */
public class DataSnapshot {

    private String snapshotId;
    private String orgId;
    private String sObjectType;
    private String name;
    private String createdAt;
    private int recordCount;
    private List<String> selectedFields;
    private Map<String, Map<String, Object>> records;

    public DataSnapshot() {
        this.selectedFields = new ArrayList<>();
        this.records = new LinkedHashMap<>();
        this.createdAt = Instant.now().toString();
    }

    public DataSnapshot(String snapshotId, String orgId, String sObjectType, String name) {
        this();
        this.snapshotId = snapshotId;
        this.orgId = orgId != null ? orgId.trim() : "";
        this.sObjectType = sObjectType != null ? sObjectType.trim() : "";
        this.name = name != null ? name.trim() : "";
    }

    public String getSnapshotId() { return snapshotId; }
    public void setSnapshotId(String snapshotId) { this.snapshotId = snapshotId; }

    public String getOrgId() { return orgId; }
    public void setOrgId(String orgId) { this.orgId = orgId; }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }

    public String getCreatedAt() { return createdAt; }
    public void setCreatedAt(String createdAt) { this.createdAt = createdAt; }

    public int getRecordCount() { return recordCount > 0 ? recordCount : records.size(); }
    public void setRecordCount(int recordCount) { this.recordCount = recordCount; }

    public List<String> getSelectedFields() { return selectedFields; }
    public void setSelectedFields(List<String> selectedFields) { this.selectedFields = selectedFields; }

    public Map<String, Map<String, Object>> getRecords() { return records; }
    public void setRecords(Map<String, Map<String, Object>> records) {
        this.records = records != null ? records : new LinkedHashMap<>();
        this.recordCount = this.records.size();
    }

    public void addRecord(String recordId, Map<String, Object> fields) {
        if (recordId != null && fields != null) {
            this.records.put(recordId, new LinkedHashMap<>(fields));
            this.recordCount = this.records.size();
        }
    }

    public Map<String, Object> getRecord(String recordId) {
        return this.records.get(recordId);
    }

    public Map<String, Object> toMap() {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("snapshotId", snapshotId);
        map.put("orgId", orgId);
        map.put("sObjectType", sObjectType);
        map.put("name", name);
        map.put("createdAt", createdAt);
        map.put("recordCount", getRecordCount());
        map.put("selectedFields", selectedFields);
        map.put("records", records);
        return map;
    }

    public String toJson() {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"snapshotId\":\"").append(escape(snapshotId)).append("\",");
        sb.append("\"orgId\":\"").append(escape(orgId)).append("\",");
        sb.append("\"sObjectType\":\"").append(escape(sObjectType)).append("\",");
        sb.append("\"name\":\"").append(escape(name)).append("\",");
        sb.append("\"createdAt\":\"").append(escape(createdAt)).append("\",");
        sb.append("\"recordCount\":").append(getRecordCount()).append(",");
        sb.append("\"selectedFields\":[");
        for (int i = 0; i < selectedFields.size(); i++) {
            sb.append("\"").append(escape(selectedFields.get(i))).append("\"");
            if (i < selectedFields.size() - 1) sb.append(",");
        }
        sb.append("],\"records\":{");
        int rIdx = 0;
        int rTotal = records.size();
        for (Map.Entry<String, Map<String, Object>> entry : records.entrySet()) {
            sb.append("\"").append(escape(entry.getKey())).append("\":{");
            int fIdx = 0;
            int fTotal = entry.getValue().size();
            for (Map.Entry<String, Object> fe : entry.getValue().entrySet()) {
                sb.append("\"").append(escape(fe.getKey())).append("\":");
                Object val = fe.getValue();
                if (val == null) {
                    sb.append("null");
                } else if (val instanceof Boolean || val instanceof Number) {
                    sb.append(val);
                } else {
                    sb.append("\"").append(escape(String.valueOf(val))).append("\"");
                }
                if (++fIdx < fTotal) sb.append(",");
            }
            sb.append("}");
            if (++rIdx < rTotal) sb.append(",");
        }
        sb.append("}}");
        return sb.toString();
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t");
    }
}
