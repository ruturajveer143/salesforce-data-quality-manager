package com.salesforce.dataquality.model.recovery;

/**
 * Phase 2R: Field-level comparison entry between stored snapshot and current Salesforce state.
 */
public class FieldDiffEntry {

    public enum DiffType {
        MODIFIED,
        CLEARED,
        POPULATED_NEW,
        MISSING_RECORD,
        UNCHANGED
    }

    private String recordId;
    private String recordName;
    private String fieldName;
    private String fieldLabel;
    private Object snapshotValue;
    private Object currentValue;
    private DiffType diffType;
    private boolean isReadOnly;
    private boolean canRestore;
    private String reason;

    public FieldDiffEntry() {}

    public FieldDiffEntry(String recordId, String recordName, String fieldName, String fieldLabel,
                          Object snapshotValue, Object currentValue, DiffType diffType,
                          boolean isReadOnly, boolean canRestore, String reason) {
        this.recordId = recordId;
        this.recordName = recordName;
        this.fieldName = fieldName;
        this.fieldLabel = fieldLabel != null ? fieldLabel : fieldName;
        this.snapshotValue = snapshotValue;
        this.currentValue = currentValue;
        this.diffType = diffType;
        this.isReadOnly = isReadOnly;
        this.canRestore = canRestore;
        this.reason = reason;
    }

    public String getRecordId() { return recordId; }
    public void setRecordId(String recordId) { this.recordId = recordId; }

    public String getRecordName() { return recordName; }
    public void setRecordName(String recordName) { this.recordName = recordName; }

    public String getFieldName() { return fieldName; }
    public void setFieldName(String fieldName) { this.fieldName = fieldName; }

    public String getFieldLabel() { return fieldLabel; }
    public void setFieldLabel(String fieldLabel) { this.fieldLabel = fieldLabel; }

    public Object getSnapshotValue() { return snapshotValue; }
    public void setSnapshotValue(Object snapshotValue) { this.snapshotValue = snapshotValue; }

    public Object getCurrentValue() { return currentValue; }
    public void setCurrentValue(Object currentValue) { this.currentValue = currentValue; }

    public DiffType getDiffType() { return diffType; }
    public void setDiffType(DiffType diffType) { this.diffType = diffType; }

    public boolean isReadOnly() { return isReadOnly; }
    public void setReadOnly(boolean readOnly) { isReadOnly = readOnly; }

    public boolean isCanRestore() { return canRestore; }
    public void setCanRestore(boolean canRestore) { this.canRestore = canRestore; }

    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }

    public java.util.Map<String, Object> toMap() {
        java.util.Map<String, Object> map = new java.util.LinkedHashMap<>();
        map.put("recordId", recordId);
        map.put("recordName", recordName);
        map.put("fieldName", fieldName);
        map.put("fieldLabel", fieldLabel);
        map.put("snapshotValue", snapshotValue);
        map.put("currentValue", currentValue);
        map.put("diffType", diffType != null ? diffType.name() : "UNCHANGED");
        map.put("isReadOnly", isReadOnly);
        map.put("canRestore", canRestore);
        map.put("reason", reason);
        return map;
    }
}
