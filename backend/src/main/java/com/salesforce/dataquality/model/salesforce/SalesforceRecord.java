package com.salesforce.dataquality.model.salesforce;

import java.util.HashMap;
import java.util.Map;

/**
 * Volatile in-memory representation of a Salesforce record.
 * Stored in memory only during active session - never persisted to disk.
 */
public class SalesforceRecord {

    private String id;
    private String name;
    private String sObjectType;
    private String lastModifiedDate;
    private Map<String, Object> fields = new HashMap<>();

    public SalesforceRecord() {}

    public SalesforceRecord(String id, String name, String sObjectType) {
        this.id = id;
        this.name = name;
        this.sObjectType = sObjectType;
    }

    public String getId() { return id; }
    public void setId(String id) { this.id = id; }

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public String getLastModifiedDate() { return lastModifiedDate; }
    public void setLastModifiedDate(String lastModifiedDate) { this.lastModifiedDate = lastModifiedDate; }

    public Map<String, Object> getFields() { return fields; }
    public void setFields(Map<String, Object> fields) { this.fields = fields; }

    public Object getField(String fieldName) {
        return fields != null ? fields.get(fieldName) : null;
    }

    public String getStringField(String fieldName) {
        Object val = getField(fieldName);
        return val != null ? String.valueOf(val).trim() : null;
    }

    public void setField(String fieldName, Object value) {
        if (this.fields == null) {
            this.fields = new HashMap<>();
        }
        this.fields.put(fieldName, value);
    }
}
