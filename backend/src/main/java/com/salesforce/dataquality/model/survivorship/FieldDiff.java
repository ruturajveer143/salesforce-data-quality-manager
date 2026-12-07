package com.salesforce.dataquality.model.survivorship;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Encapsulates the field-level comparison and survivorship decision for a single field
 * across all participating duplicate records.
 */
public class FieldDiff {

    private String fieldName;
    private String fieldLabel;
    private Object masterValue;
    private Map<String, Object> duplicateValues = new LinkedHashMap<>();
    private Object survivingValue;
    private String sourceRecordId;
    private SurvivorshipStrategy strategy = SurvivorshipStrategy.KEEP_MASTER_VALUE;
    private boolean changed;
    private boolean readOnly;
    private String reason;

    public FieldDiff() {}

    public FieldDiff(String fieldName, String fieldLabel, Object masterValue, boolean readOnly) {
        this.fieldName = fieldName;
        this.fieldLabel = fieldLabel != null ? fieldLabel : fieldName;
        this.masterValue = masterValue;
        this.survivingValue = masterValue;
        this.readOnly = readOnly;
        this.changed = false;
    }

    public String getFieldName() {
        return fieldName;
    }

    public void setFieldName(String fieldName) {
        this.fieldName = fieldName;
    }

    public String getFieldLabel() {
        return fieldLabel;
    }

    public void setFieldLabel(String fieldLabel) {
        this.fieldLabel = fieldLabel;
    }

    public Object getMasterValue() {
        return masterValue;
    }

    public void setMasterValue(Object masterValue) {
        this.masterValue = masterValue;
    }

    public Map<String, Object> getDuplicateValues() {
        return Collections.unmodifiableMap(duplicateValues);
    }

    public void addDuplicateValue(String recordId, Object value) {
        this.duplicateValues.put(recordId, value);
    }

    public void setDuplicateValues(Map<String, Object> duplicateValues) {
        this.duplicateValues = duplicateValues != null ? new LinkedHashMap<>(duplicateValues) : new LinkedHashMap<>();
    }

    public Object getSurvivingValue() {
        return survivingValue;
    }

    public void setSurvivingValue(Object survivingValue) {
        this.survivingValue = survivingValue;
    }

    public String getSourceRecordId() {
        return sourceRecordId;
    }

    public void setSourceRecordId(String sourceRecordId) {
        this.sourceRecordId = sourceRecordId;
    }

    public SurvivorshipStrategy getStrategy() {
        return strategy;
    }

    public void setStrategy(SurvivorshipStrategy strategy) {
        this.strategy = strategy;
    }

    public boolean isChanged() {
        return changed;
    }

    public void setChanged(boolean changed) {
        this.changed = changed;
    }

    public boolean isReadOnly() {
        return readOnly;
    }

    public void setReadOnly(boolean readOnly) {
        this.readOnly = readOnly;
    }

    public String getReason() {
        return reason;
    }

    public void setReason(String reason) {
        this.reason = reason;
    }
}
