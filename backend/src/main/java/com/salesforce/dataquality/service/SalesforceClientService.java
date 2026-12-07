package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.salesforce.SObjectMetadata;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;

import java.util.List;

/**
 * Abstraction boundary for Salesforce data retrieval.
 * Supports synthetic mock data initially; extensible to Salesforce REST API in future phases.
 */
public interface SalesforceClientService {

    List<SalesforceRecord> queryRecords(String sObjectType);

    SObjectMetadata getMetadata(String sObjectType);

    List<String> getSupportedObjects();
}
