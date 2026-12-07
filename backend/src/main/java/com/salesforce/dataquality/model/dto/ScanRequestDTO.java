package com.salesforce.dataquality.model.dto;

public class ScanRequestDTO {
    private String sObjectType;
    private String defaultRegion;
    private Boolean enforceExplicitCountryCode;

    public ScanRequestDTO() {}

    public ScanRequestDTO(String sObjectType, String defaultRegion, Boolean enforceExplicitCountryCode) {
        this.sObjectType = sObjectType;
        this.defaultRegion = defaultRegion;
        this.enforceExplicitCountryCode = enforceExplicitCountryCode;
    }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) { this.sObjectType = sObjectType; }

    public String getDefaultRegion() { return defaultRegion; }
    public void setDefaultRegion(String defaultRegion) { this.defaultRegion = defaultRegion; }

    public Boolean getEnforceExplicitCountryCode() { return enforceExplicitCountryCode; }
    public void setEnforceExplicitCountryCode(Boolean enforceExplicitCountryCode) {
        this.enforceExplicitCountryCode = enforceExplicitCountryCode;
    }
}
