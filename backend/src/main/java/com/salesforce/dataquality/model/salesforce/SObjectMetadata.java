package com.salesforce.dataquality.model.salesforce;

import java.util.List;

/**
 * Metadata descriptor for a Salesforce sObject.
 */
public class SObjectMetadata {

    private String apiName;
    private String label;
    private boolean custom;
    private boolean supportsNativeMerge;
    private List<String> keyFields;

    public SObjectMetadata() {}

    public SObjectMetadata(String apiName, String label, boolean custom, boolean supportsNativeMerge, List<String> keyFields) {
        this.apiName = apiName;
        this.label = label;
        this.custom = custom;
        this.supportsNativeMerge = supportsNativeMerge;
        this.keyFields = keyFields;
    }

    public String getApiName() { return apiName; }
    public void setApiName(String apiName) { this.apiName = apiName; }

    public String getLabel() { return label; }
    public void setLabel(String label) { this.label = label; }

    public boolean isCustom() { return custom; }
    public void setCustom(boolean custom) { this.custom = custom; }

    public boolean isSupportsNativeMerge() { return supportsNativeMerge; }
    public void setSupportsNativeMerge(boolean supportsNativeMerge) { this.supportsNativeMerge = supportsNativeMerge; }

    public List<String> getKeyFields() { return keyFields; }
    public void setKeyFields(List<String> keyFields) { this.keyFields = keyFields; }
}
