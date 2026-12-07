package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.impact.RelatedObjectSummary;
import com.salesforce.dataquality.model.impact.RelatedRecordImpact;

import java.util.*;

/**
 * Service for analyzing and previewing the impact of duplicate record merge operations
 * on related child records (Contacts, Opportunities, Cases, Tasks, Events, and custom objects).
 */
public class RelatedRecordImpactService {

    /**
     * In-memory mock child record database for realistic simulation.
     * Maps parent recordId -> List of child record maps.
     */
    private final Map<String, List<Map<String, String>>> mockChildRecords = new HashMap<>();

    public RelatedRecordImpactService() {
        initMockData();
    }

    private void initMockData() {
        // Account 0018W000024fQoGQAU (Acme Corp)
        addChild("0018W000024fQoGQAU", "Contact", "0038W000010aBcDEAU", "John Doe (VP Engineering)", "AccountId");
        addChild("0018W000024fQoGQAU", "Contact", "0038W000010aBcDFAT", "Jane Smith (Procurement Director)", "AccountId");
        addChild("0018W000024fQoGQAU", "Opportunity", "0068W000010xYzDEAU", "Acme - 500 Enterprise Licenses", "AccountId");
        addChild("0018W000024fQoGQAU", "Task", "00T8W000010uVwDEAU", "Q3 Renewal Follow-up Call", "WhatId");

        // Account 0018W000024fQoHQAU (Acme Corporation duplicate)
        addChild("0018W000024fQoHQAU", "Contact", "0038W000010aBcGHAU", "Bob Johnson (Technical Lead)", "AccountId");
        addChild("0018W000024fQoHQAU", "Opportunity", "0068W000010xYzEEAU", "Acme Expansion Pilot", "AccountId");
        addChild("0018W000024fQoHQAU", "Case", "5008W000010mKlDEAU", "API Rate Limit Advisory", "AccountId");

        // Account 0018W000024fQoIQAU (United Oil & Gas Corp)
        addChild("0018W000024fQoIQAU", "Contact", "0038W000010aBcIJAU", "Arthur Song (VP Technology)", "AccountId");
        addChild("0018W000024fQoIQAU", "Opportunity", "0068W000010xYzFFAU", "United Oil - Global Deployment", "AccountId");

        // Account 0018W000024fQoJQAU (United Oil & Gas duplicate)
        addChild("0018W000024fQoJQAU", "Contact", "0038W000010aBcKKAU", "Avi Green (Operations Mgr)", "AccountId");
        addChild("0018W000024fQoJQAU", "Case", "5008W000010mKlEEAU", "Quarterly Platform Review", "AccountId");

        // Custom object a018W000000001 (Project_Milestone__c)
        addChild("a018W000000001", "Milestone_Deliverable__c", "a028W000000001", "Deliverable Phase 1 Specification", "Milestone__c");
        addChild("a018W000000002", "Milestone_Deliverable__c", "a028W000000002", "Deliverable Phase 1 Architecture Review", "Milestone__c");
    }

    private void addChild(String parentId, String childObj, String childId, String childName, String relField) {
        mockChildRecords.computeIfAbsent(parentId, k -> new ArrayList<>()).add(Map.of(
                "sObjectType", childObj,
                "Id", childId,
                "Name", childName,
                "relField", relField
        ));
    }

    /**
     * Analyzes related record impact for a merge proposal.
     *
     * @param sObjectType object being merged (e.g. Account, Contact, Lead, Project_Milestone__c)
     * @param masterRecordId the surviving master record
     * @param secondaryRecordIds secondary duplicate records whose children will be reparented
     * @return List of RelatedRecordImpact representing every impacted child record
     */
    public List<RelatedRecordImpact> analyzeImpact(String sObjectType, String masterRecordId, List<String> secondaryRecordIds) {
        List<RelatedRecordImpact> impacts = new ArrayList<>();
        if (secondaryRecordIds == null) return impacts;

        boolean isCustom = sObjectType != null && (sObjectType.endsWith("__c") || sObjectType.endsWith("__C"));
        String defaultStatus = isCustom ? "PRESERVED" : "REPARENTED";

        for (String secId : secondaryRecordIds) {
            List<Map<String, String>> children = mockChildRecords.get(secId);
            if (children != null) {
                for (Map<String, String> child : children) {
                    RelatedRecordImpact impact = new RelatedRecordImpact();
                    impact.setRelatedObjectApiName(child.get("sObjectType"));
                    impact.setChildRecordId(child.get("Id"));
                    impact.setChildRecordName(child.get("Name"));
                    impact.setOriginalParentId(secId);
                    impact.setNewParentId(isCustom ? secId : masterRecordId);
                    impact.setStatus(defaultStatus);
                    impacts.add(impact);
                }
            } else {
                // Synthesize representative child records for test scenarios if not in mock database
                if ("Account".equalsIgnoreCase(sObjectType)) {
                    impacts.add(new RelatedRecordImpact("Contact", "003_SYN_" + secId.substring(Math.max(0, secId.length() - 5)),
                            "Primary Contact (" + secId + ")", secId, masterRecordId, defaultStatus));
                    impacts.add(new RelatedRecordImpact("Opportunity", "006_SYN_" + secId.substring(Math.max(0, secId.length() - 5)),
                            "Existing Pipeline (" + secId + ")", secId, masterRecordId, defaultStatus));
                }
            }
        }

        return impacts;
    }

    /**
     * Generates a high-level summary of impacted related objects.
     */
    public List<RelatedObjectSummary> summarizeImpact(String sObjectType, List<RelatedRecordImpact> impacts) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (RelatedRecordImpact imp : impacts) {
            counts.put(imp.getRelatedObjectApiName(), counts.getOrDefault(imp.getRelatedObjectApiName(), 0) + 1);
        }

        boolean isCustom = sObjectType != null && (sObjectType.endsWith("__c") || sObjectType.endsWith("__C"));
        List<RelatedObjectSummary> summaries = new ArrayList<>();

        for (Map.Entry<String, Integer> entry : counts.entrySet()) {
            String obj = entry.getKey();
            int count = entry.getValue();
            String relField = obj.equals("Task") || obj.equals("Event") ? "WhatId" : (isCustom ? sObjectType : "AccountId");
            boolean supported = !isCustom;
            String desc = isCustom
                    ? "Custom object relationship: Child records remain associated with parent records; secondary records preserved."
                    : String.format("Native merge: All %d %s record(s) will be automatically re-parented to the surviving master record.", count, obj);

            summaries.add(new RelatedObjectSummary(obj, relField, count, supported, desc));
        }

        return summaries;
    }

    /**
     * Adds custom mock child records for testing specific scenarios.
     */
    public void registerMockChild(String parentId, String childObj, String childId, String childName, String relField) {
        addChild(parentId, childObj, childId, childName, relField);
    }
}
