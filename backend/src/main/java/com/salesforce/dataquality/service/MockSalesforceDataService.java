package com.salesforce.dataquality.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.salesforce.dataquality.model.salesforce.SObjectMetadata;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Service;

import java.io.InputStream;
import java.util.*;

/**
 * Synthetic mock data service providing realistic Salesforce Account, Contact, and Lead records
 * for Phase 1 local development without connecting to any live Salesforce org.
 */
@Service
public class MockSalesforceDataService implements SalesforceClientService {

    private final ObjectMapper objectMapper;
    private final Map<String, SObjectMetadata> metadataRegistry = new HashMap<>();

    public MockSalesforceDataService(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
        initializeMetadata();
    }

    private void initializeMetadata() {
        metadataRegistry.put("ACCOUNT", new SObjectMetadata(
                "Account", "Account", false, true,
                List.of("Id", "Name", "Phone", "BillingStreet", "BillingCity", "BillingState", "Website", "AnnualRevenue")
        ));
        metadataRegistry.put("CONTACT", new SObjectMetadata(
                "Contact", "Contact", false, true,
                List.of("Id", "FirstName", "LastName", "Email", "Phone", "Title", "AccountId")
        ));
        metadataRegistry.put("LEAD", new SObjectMetadata(
                "Lead", "Lead", false, true,
                List.of("Id", "FirstName", "LastName", "Company", "Email", "Phone", "Status")
        ));
        metadataRegistry.put("PROJECT_MILESTONE__C", new SObjectMetadata(
                "Project_Milestone__c", "Project Milestone", true, false,
                List.of("Id", "Name", "Milestone_Date__c", "Status__c", "Budget__c")
        ));
    }

    @Override
    public List<SalesforceRecord> queryRecords(String sObjectType) {
        if (sObjectType == null) return Collections.emptyList();
        String normalized = sObjectType.trim().toUpperCase();

        String filename = switch (normalized) {
            case "ACCOUNT" -> "mock-data/synthetic-accounts.json";
            case "CONTACT" -> "mock-data/synthetic-contacts.json";
            case "LEAD" -> "mock-data/synthetic-leads.json";
            default -> null;
        };

        if (filename == null) {
            return generateMockCustomObjectRecords(sObjectType);
        }

        try {
            ClassPathResource resource = new ClassPathResource(filename);
            try (InputStream is = resource.getInputStream()) {
                List<Map<String, Object>> rawList = objectMapper.readValue(is, new TypeReference<>() {});
                List<SalesforceRecord> records = new ArrayList<>();
                for (Map<String, Object> map : rawList) {
                    SalesforceRecord rec = new SalesforceRecord();
                    rec.setId(String.valueOf(map.get("Id")));
                    rec.setName(map.containsKey("Name") ? String.valueOf(map.get("Name")) :
                            (map.getOrDefault("FirstName", "") + " " + map.getOrDefault("LastName", "")).trim());
                    rec.setSObjectType(sObjectType);
                    rec.setLastModifiedDate(map.containsKey("LastModifiedDate") ? String.valueOf(map.get("LastModifiedDate")) : "2026-10-01T12:00:00Z");
                    rec.setFields(map);
                    records.add(rec);
                }
                return records;
            }
        } catch (Exception e) {
            // Fallback generation if resource loading error occurs
            return generateFallbackRecords(normalized);
        }
    }

    private List<SalesforceRecord> generateMockCustomObjectRecords(String sObjectType) {
        List<SalesforceRecord> list = new ArrayList<>();
        SalesforceRecord r1 = new SalesforceRecord("a018W000000001", "Sprint 1 Delivery", sObjectType);
        r1.setField("Milestone_Date__c", "2026-11-15");
        r1.setField("Budget__c", 50000);
        r1.setLastModifiedDate("2026-10-20T10:00:00Z");

        SalesforceRecord r2 = new SalesforceRecord("a018W000000002", "Sprint 1 Delivery Phase 1", sObjectType);
        r2.setField("Milestone_Date__c", "2026-11-15");
        r2.setField("Budget__c", 50000);
        r2.setLastModifiedDate("2026-09-10T10:00:00Z");

        list.add(r1);
        list.add(r2);
        return list;
    }

    private List<SalesforceRecord> generateFallbackRecords(String objectType) {
        List<SalesforceRecord> list = new ArrayList<>();
        if ("ACCOUNT".equalsIgnoreCase(objectType)) {
            SalesforceRecord r1 = new SalesforceRecord("0018W000024fQoGQAU", "Acme Global Solutions Inc", "Account");
            r1.setField("Phone", "+1 (555) 019-2834");
            r1.setField("BillingStreet", "100 Market St, Suite 400");
            r1.setField("BillingCity", "San Francisco");
            r1.setField("AnnualRevenue", 15000000);
            r1.setLastModifiedDate("2026-10-15T14:32:00Z");

            SalesforceRecord r2 = new SalesforceRecord("0018W000024fQoHQAU", "ACME Global Solutions", "Account");
            r2.setField("Phone", "5550192834");
            r2.setField("BillingStreet", "100 Market Street #400");
            r2.setField("BillingCity", "San Francisco");
            r2.setLastModifiedDate("2026-09-01T09:15:00Z");

            SalesforceRecord r3 = new SalesforceRecord("0018W000024fQoIQAU", "Apex Precision Logistics LLC", "Account");
            r3.setField("Phone", "+1-800-555-0144");
            r3.setField("BillingCity", "Springfield");
            r3.setLastModifiedDate("2026-11-01T11:20:00Z");

            SalesforceRecord r4 = new SalesforceRecord("0018W000024fQoJQAU", "Apex Precision Logistics", "Account");
            r4.setField("Phone", "8005550144");
            r4.setField("BillingCity", "Springfield");
            r4.setLastModifiedDate("2026-08-20T16:45:00Z");

            SalesforceRecord r5 = new SalesforceRecord("0018W000024fQoKQAU", "   cloudworks enterprise   ", "Account");
            r5.setField("Phone", "4155550199");
            r5.setField("BillingCity", "San Francisco");
            r5.setLastModifiedDate("2026-10-30T08:00:00Z");

            list.add(r1); list.add(r2); list.add(r3); list.add(r4); list.add(r5);
        } else if ("CONTACT".equalsIgnoreCase(objectType)) {
            SalesforceRecord c1 = new SalesforceRecord("0038W000010aBcDEAU", "Sarah Connor", "Contact");
            c1.setField("Email", "sarah.connor@acmeglobal.com");
            c1.setField("Phone", "+1-555-018-9922");
            c1.setLastModifiedDate("2026-10-18T10:00:00Z");

            SalesforceRecord c2 = new SalesforceRecord("0038W000010aBcDFAT", "Sara Connor", "Contact");
            c2.setField("Email", "sarah.connor@gmai.com");
            c2.setField("Phone", "5550189922");
            c2.setLastModifiedDate("2026-09-12T15:30:00Z");

            list.add(c1); list.add(c2);
        } else if ("LEAD".equalsIgnoreCase(objectType)) {
            SalesforceRecord l1 = new SalesforceRecord("00Q8W00000aBcDEAU", "David Miller", "Lead");
            l1.setField("Email", "david.miller@zenithcloud.io");
            l1.setField("Phone", "+1 (555) 012-3456");
            l1.setLastModifiedDate("2026-10-20T09:00:00Z");

            SalesforceRecord l2 = new SalesforceRecord("00Q8W00000aBcDFAT", "Dave Miller", "Lead");
            l2.setField("Email", "david.miller@hotmial.com");
            l2.setField("Phone", "5550123456");
            l2.setLastModifiedDate("2026-09-18T14:22:00Z");

            list.add(l1); list.add(l2);
        }
        return list;
    }

    @Override
    public SObjectMetadata getMetadata(String sObjectType) {
        if (sObjectType == null) return null;
        String key = sObjectType.trim().toUpperCase();
        return metadataRegistry.getOrDefault(key,
                new SObjectMetadata(sObjectType, sObjectType, sObjectType.endsWith("__c"), false, List.of("Id", "Name")));
    }

    @Override
    public List<String> getSupportedObjects() {
        return List.of("Account", "Contact", "Lead", "Project_Milestone__c");
    }
}
