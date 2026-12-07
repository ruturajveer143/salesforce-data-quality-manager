package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.EmailDomainAdvisor;
import com.salesforce.dataquality.algorithm.RegionalPhoneNormalizer;

import java.time.Instant;
import java.util.*;
import java.util.regex.Pattern;

/**
 * Phase 2L: Production Data Quality Intelligence Engine.
 *
 * Implements deterministic data quality scoring, issue categorization,
 * field-level breakdown, and actionable proposal generation across:
 * 1. Duplicate records
 * 2. Missing mandatory and business-critical fields
 * 3. Invalid email and phone formats
 * 4. Inconsistent country, state, and address values
 * 5. Invalid picklist values
 * 6. Data normalization opportunities (whitespace, casing, URL security)
 * 7. Suspicious or incomplete records
 *
 * Mandatory Constraints:
 * - 100% Local execution in JDK 17 (Zero customer data sent to external AI/LLMs).
 * - Strict Read-Only operation (Zero CRM mutations).
 * - Transparent scoring algorithms with defined validation rules.
 */
public class DataQualityIntelligenceService {

    // RFC 5322 Compliant Email Pattern
    private static final Pattern EMAIL_PATTERN = Pattern.compile("^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,}$");

    // Suspicious Test Artifact Pattern
    private static final Pattern TEST_ARTIFACT_PATTERN = Pattern.compile(
            "(?i)^(test\\b|sample\\b|dummy\\b|asdf|fake\\b|temp\\b|placeholder|none|n/a|postman\\b).*",
            Pattern.CASE_INSENSITIVE
    );

    // Dummy Phone Number Pattern (e.g., 9999999999, 1111111111, 9876543210)
    private static final Pattern DUMMY_PHONE_PATTERN = Pattern.compile(
            "^(\\+?[0-9]{1,3}[-.\\s]?)?(\\d)\\2{6,9}$|^(\\+?[0-9]{1,3}[-.\\s]?)?(1234567890|0123456789|9876543210)$"
    );

    private static final Set<String> US_STATE_CODES = Set.of(
            "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga",
            "hi", "id", "il", "in", "ia", "ks", "ky", "la", "me", "md",
            "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj",
            "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa", "ri", "sc",
            "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy", "dc"
    );

    // Standard Country Normalization Map (ISO / Common variants -> Canonical)
    private static final Map<String, String> COUNTRY_NORMALIZATION = Map.ofEntries(
            Map.entry("usa", "United States"),
            Map.entry("u.s.a.", "United States"),
            Map.entry("u.s.", "United States"),
            Map.entry("us", "United States"),
            Map.entry("united states of america", "United States"),
            Map.entry("uk", "United Kingdom"),
            Map.entry("u.k.", "United Kingdom"),
            Map.entry("great britain", "United Kingdom"),
            Map.entry("england", "United Kingdom"),
            Map.entry("uae", "United Arab Emirates"),
            Map.entry("u.a.e.", "United Arab Emirates"),
            Map.entry("de", "Germany"),
            Map.entry("fr", "France"),
            Map.entry("ca", "Canada"),
            Map.entry("in", "India"),
            Map.entry("sg", "Singapore"),
            Map.entry("singapore", "Singapore")
    );

    // Standard Picklist Fallbacks for Common Objects
    public static final Map<String, Map<String, Set<String>>> STANDARD_PICKLISTS = Map.of(
            "Account", Map.of(
                    "Industry", Set.of(
                            "Agriculture", "Apparel", "Banking", "Biotechnology", "Chemicals", "Communications",
                            "Construction", "Consulting", "Education", "Electronics", "Energy", "Engineering",
                            "Entertainment", "Environmental", "Finance", "Food & Beverage", "Government", "Healthcare",
                            "Hospitality", "Insurance", "Machinery", "Manufacturing", "Media", "Not For Profit",
                            "Recreation", "Retail", "Shipping", "Technology", "Telecommunications", "Transportation",
                            "Utilities", "Other"
                    ),
                    "Rating", Set.of("Hot", "Warm", "Cold"),
                    "Type", Set.of("Prospect", "Customer - Direct", "Customer - Channel", "Channel Partner / Reseller",
                            "Installation Partner", "Technology Partner", "Other")
            ),
            "Lead", Map.of(
                    "Status", Set.of("Open - Not Contacted", "Working - Contacted", "Closed - Converted", "Closed - Not Converted"),
                    "LeadSource", Set.of("Web", "Phone Inquiry", "Partner Referral", "Purchased List", "Other"),
                    "Rating", Set.of("Hot", "Warm", "Cold")
            ),
            "Contact", Map.of(
                    "LeadSource", Set.of("Web", "Phone Inquiry", "Partner Referral", "Purchased List", "Other")
            )
    );

    // Business-critical fields by Object
    public static final Map<String, List<String>> MANDATORY_SCHEMA_FIELDS = Map.of(
            "Account", List.of("Name"),
            "Contact", List.of("LastName"),
            "Lead", List.of("LastName", "Company", "Status"),
            "Project_Milestone__c", List.of("Name")
    );

    public static final Map<String, List<String>> CRITICAL_BUSINESS_FIELDS = Map.of(
            "Account", List.of("Phone", "Website", "Industry", "BillingCity", "BillingCountry"),
            "Contact", List.of("AccountId", "Email", "Phone", "Title"),
            "Lead", List.of("Email", "Phone", "LeadSource")
    );

    /**
     * Data Transfer Object for an Actionable Intelligence Proposal.
     */
    public static class IntelligenceProposal {
        private String proposalId;
        private String recordId;
        private String recordName;
        private String sObjectType;
        private String fieldName;
        private String currentValue;
        private String proposedValue;
        private String ruleApplied;
        private String issueDescription;
        private String impactAssessment;
        private String category;
        private String severity; // INFO, WARNING, CRITICAL
        private String riskClassification; // LOW, MEDIUM, HIGH
        private boolean approved;
        private String source;

        public IntelligenceProposal() {}

        public IntelligenceProposal(String proposalId, String recordId, String recordName, String sObjectType,
                                    String fieldName, String currentValue, String proposedValue, String ruleApplied,
                                    String issueDescription, String impactAssessment, String category,
                                    String severity, String riskClassification, String source) {
            this.proposalId = proposalId;
            this.recordId = recordId;
            this.recordName = recordName != null ? recordName : "";
            this.sObjectType = sObjectType;
            this.fieldName = fieldName;
            this.currentValue = currentValue != null ? currentValue : "";
            this.proposedValue = proposedValue != null ? proposedValue : "";
            this.ruleApplied = ruleApplied;
            this.issueDescription = issueDescription;
            this.impactAssessment = impactAssessment;
            this.category = category;
            this.severity = severity;
            this.riskClassification = riskClassification;
            this.approved = false;
            this.source = source != null ? source : "SALESFORCE_LIVE";
        }

        public Map<String, Object> toMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("proposalId", proposalId);
            map.put("recordId", recordId);
            map.put("recordName", recordName);
            map.put("sObjectType", sObjectType);
            map.put("fieldName", fieldName);
            map.put("currentValue", currentValue);
            map.put("proposedValue", proposedValue);
            map.put("ruleApplied", ruleApplied);
            map.put("issueDescription", issueDescription);
            map.put("impactAssessment", impactAssessment);
            map.put("category", category);
            map.put("severity", severity);
            map.put("riskClassification", riskClassification);
            map.put("approved", approved);
            map.put("source", source);

            Map<String, Object> diff = new LinkedHashMap<>();
            diff.put("field", fieldName);
            diff.put("before", currentValue);
            diff.put("after", proposedValue);
            map.put("beforeAfterPreview", diff);
            return map;
        }

        public String getProposalId() { return proposalId; }
        public String getRecordId() { return recordId; }
        public String getRecordName() { return recordName; }
        public String getSObjectType() { return sObjectType; }
        public String getFieldName() { return fieldName; }
        public String getCurrentValue() { return currentValue; }
        public String getProposedValue() { return proposedValue; }
        public String getRuleApplied() { return ruleApplied; }
        public String getIssueDescription() { return issueDescription; }
        public String getImpactAssessment() { return impactAssessment; }
        public String getCategory() { return category; }
        public String getSeverity() { return severity; }
        public String getRiskClassification() { return riskClassification; }
        public boolean isApproved() { return approved; }
        public void setApproved(boolean approved) { this.approved = approved; }
        public String getSource() { return source; }
    }

    /**
     * DTO containing object-level intelligence and score breakdown.
     */
    public static class ObjectQualityIntelligence {
        private String sObjectType;
        private int totalRecords;
        private int overallScore; // 0-100
        private String hygieneRating; // EXCELLENT, GOOD, ACTION_REQUIRED
        private int completenessScore;
        private int validityScore;
        private int consistencyScore;
        private int uniquenessScore;
        private int authenticityScore;

        private int duplicateClusterCount;
        private int duplicateRecordCount;
        private int totalIssuesCount;

        private Map<String, Integer> categoryBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> fieldBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> severityBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> riskBreakdown = new LinkedHashMap<>();
        private List<IntelligenceProposal> proposals = new ArrayList<>();
        private String source;

        public ObjectQualityIntelligence(String sObjectType, String source) {
            this.sObjectType = sObjectType;
            this.source = source != null ? source : "SALESFORCE_LIVE";
        }

        public Map<String, Object> toMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("sObjectType", sObjectType);
            map.put("totalRecords", totalRecords);
            map.put("overallScore", overallScore);
            map.put("hygieneRating", hygieneRating);
            map.put("completenessScore", completenessScore);
            map.put("validityScore", validityScore);
            map.put("consistencyScore", consistencyScore);
            map.put("uniquenessScore", uniquenessScore);
            map.put("authenticityScore", authenticityScore);
            map.put("duplicateClusterCount", duplicateClusterCount);
            map.put("duplicateRecordCount", duplicateRecordCount);
            map.put("totalIssuesCount", totalIssuesCount);
            map.put("categoryBreakdown", categoryBreakdown);
            map.put("fieldBreakdown", fieldBreakdown);
            map.put("severityBreakdown", severityBreakdown);
            map.put("riskBreakdown", riskBreakdown);
            map.put("source", source);

            List<Map<String, Object>> propMaps = new ArrayList<>();
            for (IntelligenceProposal p : proposals) {
                propMaps.add(p.toMap());
            }
            map.put("proposals", propMaps);
            return map;
        }

        public String getSObjectType() { return sObjectType; }
        public int getTotalRecords() { return totalRecords; }
        public int getOverallScore() { return overallScore; }
        public String getHygieneRating() { return hygieneRating; }
        public int getCompletenessScore() { return completenessScore; }
        public int getValidityScore() { return validityScore; }
        public int getConsistencyScore() { return consistencyScore; }
        public int getUniquenessScore() { return uniquenessScore; }
        public int getAuthenticityScore() { return authenticityScore; }
        public int getDuplicateClusterCount() { return duplicateClusterCount; }
        public int getDuplicateRecordCount() { return duplicateRecordCount; }
        public int getTotalIssuesCount() { return totalIssuesCount; }
        public Map<String, Integer> getCategoryBreakdown() { return categoryBreakdown; }
        public Map<String, Integer> getFieldBreakdown() { return fieldBreakdown; }
        public Map<String, Integer> getSeverityBreakdown() { return severityBreakdown; }
        public Map<String, Integer> getRiskBreakdown() { return riskBreakdown; }
        public List<IntelligenceProposal> getProposals() { return proposals; }
        public String getSource() { return source; }
    }

    /**
     * DTO containing organization-level multi-object intelligence.
     */
    public static class OrganizationIntelligence {
        private String organizationId;
        private String organizationName;
        private int totalRecords;
        private int overallScore;
        private String hygieneRating;
        private int totalDuplicates;
        private int totalQualityIssues;
        private Map<String, ObjectQualityIntelligence> objectScores = new LinkedHashMap<>();
        private Map<String, Integer> globalCategoryBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> globalFieldBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> globalSeverityBreakdown = new LinkedHashMap<>();
        private Map<String, Integer> globalRiskBreakdown = new LinkedHashMap<>();
        private String timestamp;
        private String source;

        public OrganizationIntelligence(String organizationId, String organizationName, String source) {
            this.organizationId = organizationId;
            this.organizationName = organizationName;
            this.source = source != null ? source : "SALESFORCE_LIVE";
            this.timestamp = Instant.now().toString();
        }

        public Map<String, Object> toMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("organizationId", organizationId);
            map.put("organizationName", organizationName);
            map.put("totalRecords", totalRecords);
            map.put("overallScore", overallScore);
            map.put("hygieneRating", hygieneRating);
            map.put("totalDuplicates", totalDuplicates);
            map.put("totalQualityIssues", totalQualityIssues);
            map.put("timestamp", timestamp);
            map.put("source", source);
            map.put("globalCategoryBreakdown", globalCategoryBreakdown);
            map.put("globalFieldBreakdown", globalFieldBreakdown);
            map.put("globalSeverityBreakdown", globalSeverityBreakdown);
            map.put("globalRiskBreakdown", globalRiskBreakdown);

            Map<String, Object> objMaps = new LinkedHashMap<>();
            for (Map.Entry<String, ObjectQualityIntelligence> entry : objectScores.entrySet()) {
                objMaps.put(entry.getKey(), entry.getValue().toMap());
            }
            map.put("objectScores", objMaps);
            return map;
        }

        public String getOrganizationId() { return organizationId; }
        public String getOrganizationName() { return organizationName; }
        public int getTotalRecords() { return totalRecords; }
        public int getOverallScore() { return overallScore; }
        public String getHygieneRating() { return hygieneRating; }
        public int getTotalDuplicates() { return totalDuplicates; }
        public int getTotalQualityIssues() { return totalQualityIssues; }
        public Map<String, ObjectQualityIntelligence> getObjectScores() { return objectScores; }
        public Map<String, Integer> getGlobalCategoryBreakdown() { return globalCategoryBreakdown; }
        public Map<String, Integer> getGlobalFieldBreakdown() { return globalFieldBreakdown; }
        public Map<String, Integer> getGlobalSeverityBreakdown() { return globalSeverityBreakdown; }
        public Map<String, Integer> getGlobalRiskBreakdown() { return globalRiskBreakdown; }
        public String getTimestamp() { return timestamp; }
        public String getSource() { return source; }
    }

    /**
     * Convenience overload for analyzing an object dataset without explicit describe metadata.
     */
    public ObjectQualityIntelligence analyzeObjectDataset(
            String sObjectType,
            List<Map<String, Object>> records,
            List<Map<String, Object>> duplicateClusters,
            String source) {
        return analyzeObjectDataset(sObjectType, records, duplicateClusters, Collections.emptyMap(), "US", false, source);
    }

    /**
     * Executes deep data quality intelligence analysis across an object dataset.
     *
     * @param sObjectType SObject API Name (Account, Contact, Lead, etc.)
     * @param records List of raw record maps
     * @param duplicateClusters Clusters generated by duplicate detection
     * @param describe Object describe metadata (if available)
     * @param defaultRegion Default phone numbering plan region (e.g. US)
     * @param enforceExplicit Whether explicit country code is required
     * @param source Data source (SALESFORCE_LIVE or MOCK)
     * @return ObjectQualityIntelligence analysis result
     */
    public ObjectQualityIntelligence analyzeObjectDataset(
            String sObjectType,
            List<Map<String, Object>> records,
            List<Map<String, Object>> duplicateClusters,
            Map<String, Object> describe,
            String defaultRegion,
            boolean enforceExplicit,
            String source) {

        ObjectQualityIntelligence result = new ObjectQualityIntelligence(sObjectType, source);
        if (records == null || records.isEmpty()) {
            result.totalRecords = 0;
            result.overallScore = 100;
            result.hygieneRating = "EXCELLENT";
            return result;
        }

        result.totalRecords = records.size();
        String reg = (defaultRegion != null && !defaultRegion.trim().isEmpty()) ? defaultRegion.trim().toUpperCase() : "US";

        // Extract Describe Metadata (Types & Active Picklists)
        Map<String, String> fieldTypes = new HashMap<>();
        Map<String, Set<String>> activePicklists = new HashMap<>();

        if (describe != null && describe.get("fields") instanceof List) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> fields = (List<Map<String, Object>>) describe.get("fields");
            for (Map<String, Object> f : fields) {
                String fName = String.valueOf(f.get("name"));
                String fType = String.valueOf(f.get("type")).toLowerCase();
                fieldTypes.put(fName, fType);

                if ("picklist".equals(fType) && f.get("picklistValues") instanceof List) {
                    @SuppressWarnings("unchecked")
                    List<Map<String, Object>> pvList = (List<Map<String, Object>>) f.get("picklistValues");
                    Set<String> activeVals = new HashSet<>();
                    for (Map<String, Object> pv : pvList) {
                        if (Boolean.TRUE.equals(pv.get("active")) || pv.get("active") == null) {
                            activeVals.add(String.valueOf(pv.get("value")).trim().toLowerCase());
                        }
                    }
                    if (!activeVals.isEmpty()) {
                        activePicklists.put(fName, activeVals);
                    }
                }
            }
        }

        // Merge standard picklist definitions if not provided by Describe
        Map<String, Set<String>> fallbackPicklists = STANDARD_PICKLISTS.get(sObjectType);
        if (fallbackPicklists != null) {
            for (Map.Entry<String, Set<String>> entry : fallbackPicklists.entrySet()) {
                if (!activePicklists.containsKey(entry.getKey())) {
                    Set<String> lowerSet = new HashSet<>();
                    for (String val : entry.getValue()) lowerSet.add(val.toLowerCase());
                    activePicklists.put(entry.getKey(), lowerSet);
                }
            }
        }

        // Track duplicate record IDs
        Set<String> duplicateRecordIds = new HashSet<>();
        if (duplicateClusters != null) {
            result.duplicateClusterCount = duplicateClusters.size();
            for (Map<String, Object> cluster : duplicateClusters) {
                if (cluster.get("records") instanceof List) {
                    @SuppressWarnings("unchecked")
                    List<Map<String, Object>> members = (List<Map<String, Object>>) cluster.get("records");
                    for (Map<String, Object> m : members) {
                        duplicateRecordIds.add(String.valueOf(m.get("Id")));
                    }
                }
                if (cluster.get("masterRecordId") != null) {
                    duplicateRecordIds.add(String.valueOf(cluster.get("masterRecordId")));
                }
                if (cluster.get("duplicateRecordIds") instanceof List) {
                    @SuppressWarnings("unchecked")
                    List<Object> dupList = (List<Object>) cluster.get("duplicateRecordIds");
                    for (Object d : dupList) {
                        duplicateRecordIds.add(String.valueOf(d));
                    }
                }
            }
            result.duplicateRecordCount = duplicateRecordIds.size();
        }

        List<IntelligenceProposal> proposals = new ArrayList<>();
        int propSeq = 1;

        // Individual dimension accumulators across all records
        double sumCompleteness = 0.0;
        double sumValidity = 0.0;
        double sumConsistency = 0.0;
        double sumAuthenticity = 0.0;

        List<String> mandatoryFields = MANDATORY_SCHEMA_FIELDS.getOrDefault(sObjectType, List.of("Name"));
        List<String> criticalFields = CRITICAL_BUSINESS_FIELDS.getOrDefault(sObjectType, List.of("Phone", "Email"));

        // Analyze Record by Record
        for (Map<String, Object> rec : records) {
            String recordId = String.valueOf(rec.get("Id"));
            String recordName = getRecordDisplayName(rec);

            // Dimension 1: Completeness
            int fieldsEvaluated = mandatoryFields.size() + criticalFields.size();
            int fieldsPopulated = 0;

            for (String mf : mandatoryFields) {
                String val = getFieldValue(rec, mf);
                if (val.isEmpty()) {
                    IntelligenceProposal p = new IntelligenceProposal(
                            String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                            recordId, recordName, sObjectType, mf, "",
                            "[Requires Value]", "MISSING_MANDATORY_FIELD",
                            "Mandatory schema field '" + mf + "' is missing or empty.",
                            "Record fails standard CRM validation and cannot be properly routed or referenced.",
                            "MISSING_FIELDS", "CRITICAL", "MEDIUM", source
                    );
                    proposals.add(p);
                } else {
                    fieldsPopulated++;
                }
            }

            for (String cf : criticalFields) {
                String val = getFieldValue(rec, cf);
                if (val.isEmpty()) {
                    // Check compound contactability (e.g. Account has neither Phone nor Website)
                    if ("Account".equals(sObjectType) && ("Phone".equals(cf) || "Website".equals(cf))) {
                        String ph = getFieldValue(rec, "Phone");
                        String web = getFieldValue(rec, "Website");
                        if (ph.isEmpty() && web.isEmpty() && "Phone".equals(cf)) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, "Phone", "",
                                    "[Provide Phone/Website]", "MISSING_BUSINESS_CRITICAL_FIELD",
                                    "Account has no active reachability channel (both Phone and Website are empty).",
                                    "Limits B2B outbound outreach, account tiering, and digital qualification.",
                                    "MISSING_FIELDS", "WARNING", "LOW", source
                            );
                            proposals.add(p);
                        }
                    } else if ("Contact".equals(sObjectType) && ("Phone".equals(cf) || "Email".equals(cf))) {
                        String ph = getFieldValue(rec, "Phone");
                        String em = getFieldValue(rec, "Email");
                        if (ph.isEmpty() && em.isEmpty() && "Email".equals(cf)) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, "Email", "",
                                    "[Provide Email/Phone]", "MISSING_BUSINESS_CRITICAL_FIELD",
                                    "Contact has no reachability channel (both Email and Phone are empty).",
                                    "Contact cannot be engaged via email campaigns or telephony integrations.",
                                    "MISSING_FIELDS", "WARNING", "LOW", source
                            );
                            proposals.add(p);
                        }
                    }
                } else {
                    fieldsPopulated++;
                }
            }
            double recordCompleteness = fieldsEvaluated > 0 ? (double) fieldsPopulated / fieldsEvaluated : 1.0;
            sumCompleteness += recordCompleteness;

            // Dimension 2: Validity & Conformity (Phone, Email, Website, Picklists)
            int validityChecks = 0;
            int validityPassed = 0;

            // A. Phone Validation & Normalization
            for (Map.Entry<String, Object> entry : rec.entrySet()) {
                String fName = entry.getKey();
                String type = fieldTypes.getOrDefault(fName, "");
                if (type.equals("phone") || fName.toLowerCase().contains("phone")) {
                    String phoneVal = String.valueOf(entry.getValue() != null ? entry.getValue() : "").trim();
                    if (!phoneVal.isEmpty()) {
                        validityChecks++;
                        // Dummy / Repeated sequence check
                        if (DUMMY_PHONE_PATTERN.matcher(phoneVal).matches()) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, phoneVal,
                                    "[Verify Genuine Number]", "SUSPICIOUS_PHONE_NUMBER",
                                    "Phone number contains a repetitive dummy pattern ('" + phoneVal + "').",
                                    "Causes CTI dialing failures, automated SMS drops, and incorrect lead scoring.",
                                    "FORMAT_VALIDATION", "WARNING", "MEDIUM", source
                            );
                            proposals.add(p);
                        } else {
                            RegionalPhoneNormalizer.Result r = RegionalPhoneNormalizer.normalize(phoneVal, reg, enforceExplicit);
                            if (r.getStatus() == RegionalPhoneNormalizer.Status.NORMALIZED && !phoneVal.equals(r.getNormalizedValue())) {
                                IntelligenceProposal p = new IntelligenceProposal(
                                        String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                        recordId, recordName, sObjectType, fName, phoneVal,
                                        r.getNormalizedValue(), "INVALID_PHONE_FORMAT",
                                        "Phone number format is non-standardized. Normalization to " + r.getNormalizedValue() + " recommended.",
                                        "Ensures consistent telephony integration, international dialability, and exact duplicate index matching.",
                                        "FORMAT_VALIDATION", "INFO", "LOW", source
                                );
                                proposals.add(p);
                                validityPassed++;
                            } else if (r.getStatus() == RegionalPhoneNormalizer.Status.INVALID_FORMAT) {
                                IntelligenceProposal p = new IntelligenceProposal(
                                        String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                        recordId, recordName, sObjectType, fName, phoneVal,
                                        "[Manual Correction Needed]", "INVALID_PHONE_FORMAT",
                                        "Phone number '" + phoneVal + "' does not match valid numbering length or structure.",
                                        "Outbound calling and SMS verification cannot function with this invalid format.",
                                        "FORMAT_VALIDATION", "WARNING", "MEDIUM", source
                                );
                                proposals.add(p);
                            } else {
                                validityPassed++;
                            }
                        }
                    }
                }

                // B. Email Validation
                if (type.equals("email") || fName.toLowerCase().contains("email")) {
                    String emailVal = String.valueOf(entry.getValue() != null ? entry.getValue() : "").trim();
                    if (!emailVal.isEmpty()) {
                        validityChecks++;
                        if (!EMAIL_PATTERN.matcher(emailVal).matches()) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, emailVal,
                                    "[Correct Email Structure]", "INVALID_EMAIL_FORMAT",
                                    "Email '" + emailVal + "' does not comply with standard RFC 5322 email formatting.",
                                    "Leads to guaranteed SMTP bounce-backs and marketing automation pipeline blocks.",
                                    "FORMAT_VALIDATION", "CRITICAL", "MEDIUM", source
                            );
                            proposals.add(p);
                        } else {
                            EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect(emailVal);
                            if (advice.isTypoDetected()) {
                                IntelligenceProposal p = new IntelligenceProposal(
                                        String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                        recordId, recordName, sObjectType, fName, advice.getOriginalEmail(),
                                        advice.getSuggestedEmail(), "EMAIL_DOMAIN_TYPO_SUGGESTION",
                                        "Common domain typo detected ('" + advice.getOriginalDomain() + "' -> '" + advice.getSuggestedDomain() + "').",
                                        "Prevents critical invoice, receipt, and notification emails from bouncing.",
                                        "FORMAT_VALIDATION", "WARNING", "LOW", source
                                );
                                proposals.add(p);
                            }
                            validityPassed++;
                        }
                    }
                }

                // C. Website Protocol & Format Validation
                if (type.equals("url") || fName.equalsIgnoreCase("Website")) {
                    String webVal = String.valueOf(entry.getValue() != null ? entry.getValue() : "").trim();
                    if (!webVal.isEmpty()) {
                        validityChecks++;
                        if (webVal.startsWith("http://")) {
                            String secureUrl = "https://" + webVal.substring("http://".length());
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, webVal,
                                    secureUrl, "URL_SECURITY_UPGRADE",
                                    "Website uses insecure HTTP protocol ('" + webVal + "'). Upgrade to HTTPS proposed.",
                                    "Improves web navigation security and avoids browser mixed-content warnings.",
                                    "NORMALIZATION", "INFO", "LOW", source
                            );
                            proposals.add(p);
                            validityPassed++;
                        } else if (!webVal.startsWith("https://") && webVal.contains(".")) {
                            String secureUrl = "https://" + webVal;
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, webVal,
                                    secureUrl, "INVALID_WEBSITE_FORMAT",
                                    "Website missing protocol prefix ('" + webVal + "'). Normalization to '" + secureUrl + "' proposed.",
                                    "Enables one-click URL launching from Salesforce UI and external portals.",
                                    "NORMALIZATION", "INFO", "LOW", source
                            );
                            proposals.add(p);
                            validityPassed++;
                        } else {
                            validityPassed++;
                        }
                    }
                }

                // D. Picklist Value Validation
                if (activePicklists.containsKey(fName)) {
                    String pickVal = String.valueOf(entry.getValue() != null ? entry.getValue() : "").trim();
                    if (!pickVal.isEmpty()) {
                        validityChecks++;
                        Set<String> validOptions = activePicklists.get(fName);
                        if (!validOptions.contains(pickVal.toLowerCase())) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, pickVal,
                                    "[Select Valid Option]", "INVALID_PICKLIST_VALUE",
                                    "Value '" + pickVal + "' is not a valid active picklist option for field '" + fName + "'.",
                                    "Skews analytical reporting, dashboard grouping, and automated business workflows.",
                                    "PICKLIST_CONFORMITY", "WARNING", "MEDIUM", source
                            );
                            proposals.add(p);
                        } else {
                            validityPassed++;
                        }
                    }
                }
            }
            double recordValidity = validityChecks > 0 ? (double) validityPassed / validityChecks : 1.0;
            sumValidity += recordValidity;

            // Dimension 3: Consistency (Address, Country, State, Casing, Whitespace)
            int consistencyChecks = 0;
            int consistencyPassed = 0;

            String actualCountryField = "BillingCountry";
            String billingCountry = getFieldValue(rec, "BillingCountry");
            if (billingCountry.isEmpty()) {
                if (rec.containsKey("Country") || "Lead".equalsIgnoreCase(sObjectType)) {
                    billingCountry = getFieldValue(rec, "Country");
                    actualCountryField = "Country";
                } else if (rec.containsKey("MailingCountry") || "Contact".equalsIgnoreCase(sObjectType)) {
                    billingCountry = getFieldValue(rec, "MailingCountry");
                    actualCountryField = "MailingCountry";
                }
            }

            String actualStateField = "BillingState";
            String billingState = getFieldValue(rec, "BillingState");
            if (billingState.isEmpty()) {
                if (rec.containsKey("State") || "Lead".equalsIgnoreCase(sObjectType)) {
                    billingState = getFieldValue(rec, "State");
                    actualStateField = "State";
                } else if (rec.containsKey("MailingState") || "Contact".equalsIgnoreCase(sObjectType)) {
                    billingState = getFieldValue(rec, "MailingState");
                    actualStateField = "MailingState";
                }
            }

            String actualCityField = "BillingCity";
            String billingCity = getFieldValue(rec, "BillingCity");
            if (billingCity.isEmpty()) {
                if (rec.containsKey("City") || "Lead".equalsIgnoreCase(sObjectType)) {
                    billingCity = getFieldValue(rec, "City");
                    actualCityField = "City";
                } else if (rec.containsKey("MailingCity") || "Contact".equalsIgnoreCase(sObjectType)) {
                    billingCity = getFieldValue(rec, "MailingCity");
                    actualCityField = "MailingCity";
                }
            }

            // A. Country Normalization Check
            if (!billingCountry.isEmpty()) {
                consistencyChecks++;
                String lowerCountry = billingCountry.toLowerCase();
                if (COUNTRY_NORMALIZATION.containsKey(lowerCountry)) {
                    String canonical = COUNTRY_NORMALIZATION.get(lowerCountry);
                    if (!canonical.equalsIgnoreCase(billingCountry)) {
                        IntelligenceProposal p = new IntelligenceProposal(
                                String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                recordId, recordName, sObjectType, actualCountryField, billingCountry,
                                canonical, "INCONSISTENT_COUNTRY_NAME",
                                "Country value '" + billingCountry + "' is non-standardized. Normalization to '" + canonical + "' proposed.",
                                "Ensures territory assignments, tax compliance rules, and global rollups match.",
                                "ADDRESS_CONSISTENCY", "WARNING", "LOW", source
                        );
                        proposals.add(p);
                    } else {
                        consistencyPassed++;
                    }
                } else {
                    consistencyPassed++;
                }
            }

            // B. State / Country Mismatch Check
            if (!billingState.isEmpty()) {
                consistencyChecks++;
                String lowerState = billingState.toLowerCase();
                // Check if country code was accidentally entered in State field (e.g. State: "UK")
                boolean isUsStateInUs = (billingCountry.equalsIgnoreCase("United States") || billingCountry.equalsIgnoreCase("USA") || billingCountry.equalsIgnoreCase("US")) && US_STATE_CODES.contains(lowerState);
                if (!isUsStateInUs && COUNTRY_NORMALIZATION.containsKey(lowerState) && (billingCountry.isEmpty() || !billingCountry.equalsIgnoreCase(COUNTRY_NORMALIZATION.get(lowerState)))) {
                    String canonicalCountry = COUNTRY_NORMALIZATION.get(lowerState);
                    IntelligenceProposal p = new IntelligenceProposal(
                            String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                            recordId, recordName, sObjectType, actualStateField, billingState,
                            "[Move to Country: " + canonicalCountry + "]", "STATE_COUNTRY_MISMATCH",
                            "State field contains country code '" + billingState + "'. Value belongs in Country field.",
                            "Corrupts geographic filtering and regional sales rep assignment.",
                            "ADDRESS_CONSISTENCY", "WARNING", "MEDIUM", source
                    );
                    proposals.add(p);
                } else if (!billingCity.isEmpty() && billingCity.equalsIgnoreCase(billingState) && !"Singapore".equalsIgnoreCase(billingCity)) {
                    IntelligenceProposal p = new IntelligenceProposal(
                            String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                            recordId, recordName, sObjectType, actualStateField, billingState,
                            "[Verify State]", "STATE_COUNTRY_MISMATCH",
                            "State field '" + billingState + "' is identical to City. Probable copy-paste placeholder.",
                            "Inaccurate mailing addresses lead to returned mail and shipping carrier surcharges.",
                            "ADDRESS_CONSISTENCY", "WARNING", "LOW", source
                    );
                    proposals.add(p);
                } else {
                    consistencyPassed++;
                }
            }

            // C. Inconsistent Casing & Whitespace Normalization
            for (Map.Entry<String, Object> entry : rec.entrySet()) {
                String fName = entry.getKey();
                if (fName.equalsIgnoreCase("Name") || fName.equalsIgnoreCase("Company") ||
                    fName.equalsIgnoreCase("FirstName") || fName.equalsIgnoreCase("LastName") ||
                    fName.equalsIgnoreCase("Title") || fName.equalsIgnoreCase("BillingStreet")) {

                    String rawVal = String.valueOf(entry.getValue() != null ? entry.getValue() : "");
                    if (!rawVal.isEmpty()) {
                        consistencyChecks++;

                        // Whitespace Check
                        String trimmed = rawVal.trim().replaceAll("\\s+", " ");
                        if (!rawVal.equals(trimmed)) {
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, rawVal,
                                    trimmed, "EXCESSIVE_WHITESPACE",
                                    "Field contains leading, trailing, or multiple consecutive spaces.",
                                    "Prevents exact-match SOQL searches and causes messy UI display.",
                                    "NORMALIZATION", "INFO", "LOW", source
                            );
                            proposals.add(p);
                        } else if (rawVal.length() > 4 && rawVal.equals(rawVal.toUpperCase()) && rawVal.matches(".*[A-Z].*")) {
                            // ALL CAPS check
                            String titleCased = toTitleCase(rawVal);
                            IntelligenceProposal p = new IntelligenceProposal(
                                    String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                                    recordId, recordName, sObjectType, fName, rawVal,
                                    titleCased, "INCONSISTENT_CASING",
                                    "Field is formatted in ALL CAPS. Title Case normalization proposed.",
                                    "Improves customer communication presentation and branding professionalism.",
                                    "NORMALIZATION", "INFO", "LOW", source
                            );
                            proposals.add(p);
                        } else {
                            consistencyPassed++;
                        }
                    }
                }
            }
            double recordConsistency = consistencyChecks > 0 ? (double) consistencyPassed / consistencyChecks : 1.0;
            sumConsistency += recordConsistency;

            // Dimension 5: Authenticity & Integrity (Test Artifacts & Dummy Records)
            boolean isTestArtifact = TEST_ARTIFACT_PATTERN.matcher(recordName).matches();
            if (isTestArtifact) {
                IntelligenceProposal p = new IntelligenceProposal(
                        String.format("PROP-%s-%03d", sObjectType.toUpperCase(), propSeq++),
                        recordId, recordName, sObjectType, "Name", recordName,
                        "[Archive/Clean Artifact]", "SUSPICIOUS_TEST_RECORD",
                        "Record appears to be a test artifact or synthetic placeholder ('" + recordName + "').",
                        "Pollutes production reporting, inflates customer counts, and risks accidental marketing email sends.",
                        "SUSPICIOUS_RECORDS", "WARNING", "HIGH", source
                );
                proposals.add(p);
                sumAuthenticity += 0.20;
            } else {
                sumAuthenticity += 1.0;
            }
        }

        // Aggregate Scores Across Records
        int n = records.size();
        double avgCompleteness = (sumCompleteness / n) * 100.0;
        double avgValidity = (sumValidity / n) * 100.0;
        double avgConsistency = (sumConsistency / n) * 100.0;
        double avgAuthenticity = (sumAuthenticity / n) * 100.0;
        double uniqueness = Math.max(0.0, ((double) (n - result.duplicateRecordCount) / n) * 100.0);

        result.completenessScore = (int) Math.round(avgCompleteness);
        result.validityScore = (int) Math.round(avgValidity);
        result.consistencyScore = (int) Math.round(avgConsistency);
        result.uniquenessScore = (int) Math.round(uniqueness);
        result.authenticityScore = (int) Math.round(avgAuthenticity);

        // Weighted Composite Score Formula:
        // 25% Completeness + 25% Validity + 20% Consistency + 20% Uniqueness + 10% Authenticity
        double composite = (0.25 * result.completenessScore) +
                           (0.25 * result.validityScore) +
                           (0.20 * result.consistencyScore) +
                           (0.20 * result.uniquenessScore) +
                           (0.10 * result.authenticityScore);

        result.overallScore = (int) Math.round(composite);
        if (result.overallScore >= 85) {
            result.hygieneRating = "EXCELLENT";
        } else if (result.overallScore >= 65) {
            result.hygieneRating = "GOOD";
        } else {
            result.hygieneRating = "ACTION_REQUIRED";
        }

        result.proposals = proposals;
        result.totalIssuesCount = proposals.size() + result.duplicateRecordCount;

        // Categorize Breakdowns
        for (IntelligenceProposal p : proposals) {
            result.categoryBreakdown.put(p.getCategory(), result.categoryBreakdown.getOrDefault(p.getCategory(), 0) + 1);
            result.fieldBreakdown.put(p.getFieldName(), result.fieldBreakdown.getOrDefault(p.getFieldName(), 0) + 1);
            result.severityBreakdown.put(p.getSeverity(), result.severityBreakdown.getOrDefault(p.getSeverity(), 0) + 1);
            result.riskBreakdown.put(p.getRiskClassification(), result.riskBreakdown.getOrDefault(p.getRiskClassification(), 0) + 1);
        }

        if (result.duplicateRecordCount > 0) {
            result.categoryBreakdown.put("DUPLICATE_RECORDS", result.duplicateRecordCount);
            result.severityBreakdown.put("CRITICAL", result.severityBreakdown.getOrDefault("CRITICAL", 0) + result.duplicateRecordCount);
            result.riskBreakdown.put("HIGH", result.riskBreakdown.getOrDefault("HIGH", 0) + result.duplicateRecordCount);
        }

        return result;
    }

    /**
     * Aggregates multiple object intelligence analyses into an Organization-level report.
     */
    public OrganizationIntelligence aggregateOrganizationIntelligence(
            String orgId,
            String orgName,
            Map<String, ObjectQualityIntelligence> objectAnalyses,
            String source) {

        OrganizationIntelligence org = new OrganizationIntelligence(orgId, orgName, source);
        if (objectAnalyses == null || objectAnalyses.isEmpty()) {
            org.totalRecords = 0;
            org.overallScore = 100;
            org.hygieneRating = "EXCELLENT";
            return org;
        }

        int totalRecords = 0;
        int totalDups = 0;
        int totalIssues = 0;
        double weightedScoreSum = 0.0;

        for (Map.Entry<String, ObjectQualityIntelligence> entry : objectAnalyses.entrySet()) {
            ObjectQualityIntelligence oqi = entry.getValue();
            org.getObjectScores().put(entry.getKey(), oqi);

            totalRecords += oqi.getTotalRecords();
            totalDups += oqi.getDuplicateRecordCount();
            totalIssues += oqi.getTotalIssuesCount();
            weightedScoreSum += (oqi.getOverallScore() * oqi.getTotalRecords());

            // Merge Global Breakdowns
            mergeCountMap(org.getGlobalCategoryBreakdown(), oqi.getCategoryBreakdown());
            mergeCountMap(org.getGlobalFieldBreakdown(), oqi.getFieldBreakdown());
            mergeCountMap(org.getGlobalSeverityBreakdown(), oqi.getSeverityBreakdown());
            mergeCountMap(org.getGlobalRiskBreakdown(), oqi.getRiskBreakdown());
        }

        org.totalRecords = totalRecords;
        org.totalDuplicates = totalDups;
        org.totalQualityIssues = totalIssues;

        if (totalRecords > 0) {
            org.overallScore = (int) Math.round(weightedScoreSum / totalRecords);
        } else {
            org.overallScore = 100;
        }

        if (org.overallScore >= 85) {
            org.hygieneRating = "EXCELLENT";
        } else if (org.overallScore >= 65) {
            org.hygieneRating = "GOOD";
        } else {
            org.hygieneRating = "ACTION_REQUIRED";
        }

        return org;
    }

    private void mergeCountMap(Map<String, Integer> target, Map<String, Integer> source) {
        if (source == null) return;
        for (Map.Entry<String, Integer> entry : source.entrySet()) {
            target.put(entry.getKey(), target.getOrDefault(entry.getKey(), 0) + entry.getValue());
        }
    }

    private String getFieldValue(Map<String, Object> rec, String fieldName) {
        if (rec == null || fieldName == null) return "";
        Object val = rec.get(fieldName);
        if (val == null) {
            // Case-insensitive lookup
            for (Map.Entry<String, Object> e : rec.entrySet()) {
                if (e.getKey().equalsIgnoreCase(fieldName)) {
                    val = e.getValue();
                    break;
                }
            }
        }
        return val != null ? String.valueOf(val).trim() : "";
    }

    private String getRecordDisplayName(Map<String, Object> rec) {
        if (rec == null) return "";
        String name = getFieldValue(rec, "Name");
        if (!name.isEmpty()) return name;

        String fn = getFieldValue(rec, "FirstName");
        String ln = getFieldValue(rec, "LastName");
        if (!fn.isEmpty() || !ln.isEmpty()) {
            return (fn + " " + ln).trim();
        }

        String company = getFieldValue(rec, "Company");
        if (!company.isEmpty()) return company;

        return String.valueOf(rec.getOrDefault("Id", ""));
    }

    private String toTitleCase(String input) {
        if (input == null || input.isEmpty()) return input;
        String[] words = input.toLowerCase().split("\\s+");
        StringBuilder sb = new StringBuilder();
        for (String word : words) {
            if (!word.isEmpty()) {
                sb.append(Character.toUpperCase(word.charAt(0)));
                if (word.length() > 1) {
                    sb.append(word.substring(1));
                }
                sb.append(" ");
            }
        }
        return sb.toString().trim();
    }
}
