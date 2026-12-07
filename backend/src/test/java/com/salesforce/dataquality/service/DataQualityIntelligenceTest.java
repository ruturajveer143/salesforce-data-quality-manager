package com.salesforce.dataquality.service;

import com.salesforce.dataquality.service.DataQualityIntelligenceService.IntelligenceProposal;
import com.salesforce.dataquality.service.DataQualityIntelligenceService.ObjectQualityIntelligence;
import com.salesforce.dataquality.service.DataQualityIntelligenceService.OrganizationIntelligence;
import org.junit.Before;
import org.junit.Test;

import java.util.*;

import static org.junit.Assert.*;

/**
 * Phase 2L Data Quality Intelligence Unit & Functional Tests.
 * Validates the 16 validation rules across 7 categories, 5-dimensional scoring,
 * hygiene classifications, and actionable proposal generation.
 */
public class DataQualityIntelligenceTest {

    private DataQualityIntelligenceService intelligenceService;

    @Before
    public void setUp() {
        intelligenceService = new DataQualityIntelligenceService();
    }

    @Test
    public void testCleanRecordScoresHigh() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> fields = new HashMap<>();
        fields.put("Id", "001000000000001");
        fields.put("Name", "Acme Corporation");
        fields.put("Phone", "+1 (512) 757-6000");
        fields.put("Website", "https://www.acme.com");
        fields.put("BillingCountry", "United States");
        fields.put("BillingState", "CA");
        fields.put("BillingCity", "San Francisco");
        fields.put("Industry", "Technology");
        records.add(fields);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, Collections.emptyList(), "MOCK");

        assertNotNull(result);
        assertEquals("Account", result.getSObjectType());
        assertEquals(1, result.getTotalRecords());
        for (IntelligenceProposal p : result.getProposals()) {
            System.out.println("Clean record proposal: " + p.getFieldName() + " -> " + p.getRuleApplied() + " (" + p.getIssueDescription() + ")");
        }
        assertEquals(0, result.getTotalIssuesCount());
        assertTrue("Clean record score should be high (>= 90)", result.getOverallScore() >= 90);
        assertEquals("EXCELLENT", result.getHygieneRating());
    }

    @Test
    public void testFormatValidationRules_PhoneAndEmailAndWebsite() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> fields = new HashMap<>();
        fields.put("Id", "001000000000002");
        fields.put("Name", "Edge Communications");
        fields.put("Phone", "(512) 757-6000"); // Non-standard phone format
        fields.put("Email", "support@gmial.com"); // Domain typo
        fields.put("Website", "http://edgecomm.com"); // Insecure HTTP
        fields.put("BillingCity", "Austin");
        fields.put("BillingCountry", "United States");
        fields.put("Industry", "Technology");
        records.add(fields);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, Collections.emptyList(), "MOCK");

        assertTrue("Should detect at least 3 format/normalization issues", result.getTotalIssuesCount() >= 3);
        assertTrue("Format validation issues must exist", result.getCategoryBreakdown().getOrDefault("FORMAT_VALIDATION", 0) >= 2);
        assertTrue("Normalization issues must exist", result.getCategoryBreakdown().getOrDefault("NORMALIZATION", 0) >= 1);

        // Check actionable proposals
        boolean phoneProposalFound = false;
        boolean emailProposalFound = false;
        boolean websiteProposalFound = false;

        for (IntelligenceProposal p : result.getProposals()) {
            if ("Phone".equals(p.getFieldName()) && "INVALID_PHONE_FORMAT".equals(p.getRuleApplied())) {
                phoneProposalFound = true;
                assertEquals("+1 (512) 757-6000", p.getProposedValue());
                assertEquals("LOW", p.getRiskClassification());
            }
            if ("Email".equals(p.getFieldName()) && "EMAIL_DOMAIN_TYPO_SUGGESTION".equals(p.getRuleApplied())) {
                emailProposalFound = true;
                assertTrue(p.getProposedValue().endsWith("@gmail.com"));
                assertEquals("LOW", p.getRiskClassification());
            }
            if ("Website".equals(p.getFieldName()) && "URL_SECURITY_UPGRADE".equals(p.getRuleApplied())) {
                websiteProposalFound = true;
                assertEquals("https://edgecomm.com", p.getProposedValue());
            }
        }

        assertTrue("Phone proposal must be generated", phoneProposalFound);
        assertTrue("Email domain typo proposal must be generated", emailProposalFound);
        assertTrue("Website HTTPS security proposal must be generated", websiteProposalFound);
    }

    @Test
    public void testAddressConsistencyRules() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> fields = new HashMap<>();
        fields.put("Id", "001000000000003");
        fields.put("Name", "Global Logistics");
        fields.put("BillingCountry", "USA"); // Inconsistent country abbreviation
        fields.put("BillingState", "UK");    // State country mismatch (UK state with USA)
        fields.put("BillingCity", "London");
        records.add(fields);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, Collections.emptyList(), "MOCK");

        assertTrue("Address consistency issues must be flagged", result.getCategoryBreakdown().getOrDefault("ADDRESS_CONSISTENCY", 0) >= 2);

        boolean countryProposalFound = false;
        for (IntelligenceProposal p : result.getProposals()) {
            if ("BillingCountry".equals(p.getFieldName()) && "INCONSISTENT_COUNTRY_NAME".equals(p.getRuleApplied())) {
                countryProposalFound = true;
                assertEquals("United States", p.getProposedValue());
            }
        }
        assertTrue("Country normalization proposal must exist", countryProposalFound);
    }

    @Test
    public void testSuspiciousRecordDetection() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> fields1 = new HashMap<>();
        fields1.put("Id", "001000000000004");
        fields1.put("Name", "Test SAP123 Integration");
        records.add(fields1);

        Map<String, Object> fields2 = new HashMap<>();
        fields2.put("Id", "001000000000005");
        fields2.put("Name", "Sample Account for Entitlements");
        records.add(fields2);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, Collections.emptyList(), "MOCK");

        assertEquals(2, result.getCategoryBreakdown().getOrDefault("SUSPICIOUS_RECORDS", 0).intValue());
        assertTrue(result.getAuthenticityScore() < 100);
    }

    @Test
    public void testDuplicateClusteringImpactOnUniqueness() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> f1 = new HashMap<>();
        f1.put("Id", "001000000000006");
        f1.put("Name", "Apex Corp");
        records.add(f1);

        Map<String, Object> f2 = new HashMap<>();
        f2.put("Id", "001000000000007");
        f2.put("Name", "Apex Corporation");
        records.add(f2);

        Map<String, Object> cluster = new HashMap<>();
        cluster.put("clusterId", "CLUST-001");
        cluster.put("masterRecordId", "001000000000006");
        cluster.put("duplicateRecordIds", Arrays.asList("001000000000007"));
        cluster.put("confidence", 0.95);
        List<Map<String, Object>> clusters = Collections.singletonList(cluster);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, clusters, "MOCK");

        assertEquals(1, result.getDuplicateClusterCount());
        assertEquals(2, result.getDuplicateRecordCount());
        assertEquals(2, result.getCategoryBreakdown().getOrDefault("DUPLICATE_RECORDS", 0).intValue());
        assertEquals(0, result.getUniquenessScore()); // 2 out of 2 records are in duplicate cluster
    }

    @Test
    public void testMissingMandatoryFieldRule() {
        List<Map<String, Object>> records = new ArrayList<>();
        Map<String, Object> fields = new HashMap<>();
        fields.put("Id", "001000000000008");
        fields.put("Name", ""); // Empty name
        records.add(fields);

        ObjectQualityIntelligence result = intelligenceService.analyzeObjectDataset("Account", records, Collections.emptyList(), "MOCK");

        assertTrue("Missing mandatory field must be reported", result.getCategoryBreakdown().getOrDefault("MISSING_FIELDS", 0) >= 1);
        boolean nameAlertFound = false;
        for (IntelligenceProposal p : result.getProposals()) {
            if ("Name".equals(p.getFieldName()) && "MISSING_MANDATORY_FIELD".equals(p.getRuleApplied())) {
                nameAlertFound = true;
                assertEquals("CRITICAL", p.getSeverity());
                assertEquals("MEDIUM", p.getRiskClassification());
            }
        }
        assertTrue("Missing Name alert proposal must exist", nameAlertFound);
    }

    @Test
    public void testOrganizationRollupIntelligence() {
        Map<String, ObjectQualityIntelligence> objectIntelligences = new LinkedHashMap<>();

        // Account
        List<Map<String, Object>> accRecords = new ArrayList<>();
        Map<String, Object> accFields = new HashMap<>();
        accFields.put("Id", "001000000000009");
        accFields.put("Name", "Acme Account");
        accFields.put("Phone", "(512) 757-6000");
        accRecords.add(accFields);
        objectIntelligences.put("Account", intelligenceService.analyzeObjectDataset("Account", accRecords, Collections.emptyList(), "SALESFORCE_LIVE"));

        // Contact
        List<Map<String, Object>> conRecords = new ArrayList<>();
        Map<String, Object> conFields = new HashMap<>();
        conFields.put("Id", "003000000000001");
        conFields.put("Name", "John Doe");
        conFields.put("Email", "john@example.com");
        conRecords.add(conFields);
        objectIntelligences.put("Contact", intelligenceService.analyzeObjectDataset("Contact", conRecords, Collections.emptyList(), "SALESFORCE_LIVE"));

        OrganizationIntelligence orgIntel = intelligenceService.aggregateOrganizationIntelligence(
                "00Dak000018GKPAEA4", "Test Org", objectIntelligences, "SALESFORCE_LIVE"
        );

        assertNotNull(orgIntel);
        assertEquals("00Dak000018GKPAEA4", orgIntel.getOrganizationId());
        assertEquals(2, orgIntel.getTotalRecords());
        assertTrue(orgIntel.getOverallScore() > 0);
        assertNotNull(orgIntel.getHygieneRating());
        assertEquals(2, orgIntel.getObjectScores().size());
        assertTrue(orgIntel.getGlobalCategoryBreakdown().containsKey("FORMAT_VALIDATION"));
        assertTrue(orgIntel.getGlobalFieldBreakdown().containsKey("Phone"));
    }

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  RUNNING DATA QUALITY INTELLIGENCE TESTS");
        System.out.println("==========================================================================");
        org.junit.runner.Result result = org.junit.runner.JUnitCore.runClasses(DataQualityIntelligenceTest.class);
        System.out.printf("DataQualityIntelligenceTest: Ran %d tests, %d failed in %d ms%n",
                result.getRunCount(), result.getFailureCount(), result.getRunTime());
        for (org.junit.runner.notification.Failure f : result.getFailures()) {
            System.err.println("  [FAIL] " + f.getTestHeader() + ": " + f.getMessage());
            if (f.getException() != null) f.getException().printStackTrace();
        }
        System.out.println("==========================================================================");
        if (result.wasSuccessful()) {
            System.out.println("  ALL DATA QUALITY INTELLIGENCE TESTS PASSED");
            System.exit(0);
        } else {
            System.err.println("  SOME DATA QUALITY INTELLIGENCE TESTS FAILED");
            System.exit(1);
        }
    }
}
