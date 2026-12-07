package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.dto.MergeProposalDTO;
import com.salesforce.dataquality.model.salesforce.SObjectMetadata;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.springframework.stereotype.Service;

import java.util.*;

/**
 * Service for generating merge proposals.
 * Adheres strictly to:
 * 1. Native Salesforce merge is applied ONLY to supported standard objects (Account, Contact, Lead).
 * 2. Custom objects use attribute consolidation.
 * 3. Does NOT assume Status__c exists: uses configurable archive field, skips archival if null/not configured.
 * 4. Zero automated merges: matching scores are advisory only.
 */
@Service
public class MergeResolutionService {

    private final LocalSecurityProperties properties;
    private final SalesforceClientService salesforceClientService;

    public MergeResolutionService(LocalSecurityProperties properties, SalesforceClientService salesforceClientService) {
        this.properties = properties;
        this.salesforceClientService = salesforceClientService;
    }

    public MergeProposalDTO createMergeProposal(String sObjectType, String requestedMasterId, List<SalesforceRecord> clusterRecords) {
        MergeProposalDTO proposal = new MergeProposalDTO();
        proposal.setSObjectType(sObjectType);

        SObjectMetadata metadata = salesforceClientService.getMetadata(sObjectType);
        boolean isNativeSupported = metadata != null && metadata.isSupportsNativeMerge();

        // 1. Determine Merge Strategy
        if (isNativeSupported) {
            proposal.setMergeStrategy(MergeProposalDTO.MergeStrategy.SALESFORCE_NATIVE);
            proposal.setReversible(false);
            proposal.setSafetyNotice("Native Salesforce merge will re-parent child records and move secondary records to the Recycle Bin. Irreversible via automated rollback.");
            proposal.setRelatedRecordsSummary("Standard child re-parenting (Contacts, Opportunities, Tasks, Notes) will be performed by Salesforce native merge API.");
        } else {
            proposal.setMergeStrategy(MergeProposalDTO.MergeStrategy.ATTRIBUTE_CONSOLIDATION);
            proposal.setReversible(true);
            proposal.setSafetyNotice("Custom object consolidation copies surviving fields to master record. Secondary records are preserved or archived without deletion.");
            proposal.setRelatedRecordsSummary("Child record relationships are preserved; secondary records will NOT be hard-deleted.");
        }

        // 2. Resolve Master Record and Secondary Record IDs
        SalesforceRecord masterRecord = clusterRecords.stream()
                .filter(r -> r.getId().equals(requestedMasterId))
                .findFirst()
                .orElse(clusterRecords.get(0));

        proposal.setMasterRecordId(masterRecord.getId());

        List<String> secondaryIds = clusterRecords.stream()
                .map(SalesforceRecord::getId)
                .filter(id -> !id.equals(masterRecord.getId()))
                .toList();
        proposal.setSecondaryRecordIds(secondaryIds);

        // 3. Condition 3: Configurable Archival Field Handling
        String configuredArchiveField = properties.getConsolidation().getArchiveFieldName();
        String configuredArchiveValue = properties.getConsolidation().getArchiveValue();

        if (configuredArchiveField != null && !configuredArchiveField.trim().isEmpty()) {
            proposal.setArchiveField(configuredArchiveField.trim());
            proposal.setArchiveValue(configuredArchiveValue);
            proposal.setArchivalUpdateWillBePerformed(true);
        } else {
            // Strictly SKIPS archival update if not configured
            proposal.setArchiveField(null);
            proposal.setArchiveValue(null);
            proposal.setArchivalUpdateWillBePerformed(false);
        }

        // 4. Field Survival Decisions (Pick most complete/recent value across cluster)
        Map<String, String> fieldDecisions = new HashMap<>();
        Set<String> allFieldKeys = new HashSet<>();
        for (SalesforceRecord r : clusterRecords) {
            if (r.getFields() != null) {
                allFieldKeys.addAll(r.getFields().keySet());
            }
        }

        for (String fieldKey : allFieldKeys) {
            if ("Id".equalsIgnoreCase(fieldKey) || "LastModifiedDate".equalsIgnoreCase(fieldKey)) continue;

            // Default survivor is master record if master has value; otherwise take from secondary
            Object masterVal = masterRecord.getField(fieldKey);
            if (masterVal != null && !String.valueOf(masterVal).trim().isEmpty()) {
                fieldDecisions.put(fieldKey, masterRecord.getId());
            } else {
                for (SalesforceRecord secondary : clusterRecords) {
                    Object secVal = secondary.getField(fieldKey);
                    if (secVal != null && !String.valueOf(secVal).trim().isEmpty()) {
                        fieldDecisions.put(fieldKey, secondary.getId());
                        break;
                    }
                }
            }
        }
        proposal.setFieldSurvivorDecisions(fieldDecisions);

        return proposal;
    }
}
