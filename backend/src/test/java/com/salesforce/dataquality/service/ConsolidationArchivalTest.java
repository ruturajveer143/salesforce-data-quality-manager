package com.salesforce.dataquality.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.dto.MergeProposalDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

public class ConsolidationArchivalTest {

    @Test
    public void testCustomObjectConsolidationSkipsArchivalWhenFieldNull() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        // Condition 3: Default is null
        props.getConsolidation().setArchiveFieldName(null);

        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());
        MergeResolutionService service = new MergeResolutionService(props, mockData);

        List<SalesforceRecord> records = mockData.queryRecords("Project_Milestone__c");
        MergeProposalDTO proposal = service.createMergeProposal("Project_Milestone__c", records.get(0).getId(), records);

        assertEquals(MergeProposalDTO.MergeStrategy.ATTRIBUTE_CONSOLIDATION, proposal.getMergeStrategy());
        assertNull(proposal.getArchiveField(), "Archive field must be null when not configured");
        assertFalse(proposal.isArchivalUpdateWillBePerformed(), "Archival update must be skipped when archive field is null");
        assertTrue(proposal.isReversible());
    }

    @Test
    public void testCustomObjectConsolidationAppliesConfiguredField() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        props.getConsolidation().setArchiveFieldName("Custom_Archive_Status__c");
        props.getConsolidation().setArchiveValue("Archived");

        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());
        MergeResolutionService service = new MergeResolutionService(props, mockData);

        List<SalesforceRecord> records = mockData.queryRecords("Project_Milestone__c");
        MergeProposalDTO proposal = service.createMergeProposal("Project_Milestone__c", records.get(0).getId(), records);

        assertEquals("Custom_Archive_Status__c", proposal.getArchiveField());
        assertEquals("Archived", proposal.getArchiveValue());
        assertTrue(proposal.isArchivalUpdateWillBePerformed());
    }

    @Test
    public void testStandardAccountUsesNativeMerge() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        MockSalesforceDataService mockData = new MockSalesforceDataService(new ObjectMapper());
        MergeResolutionService service = new MergeResolutionService(props, mockData);

        List<SalesforceRecord> records = mockData.queryRecords("Account");
        MergeProposalDTO proposal = service.createMergeProposal("Account", records.get(0).getId(), records);

        assertEquals(MergeProposalDTO.MergeStrategy.SALESFORCE_NATIVE, proposal.getMergeStrategy());
        assertFalse(proposal.isReversible(), "Salesforce native merge must be flagged as non-reversible");
    }
}
