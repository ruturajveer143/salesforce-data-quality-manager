package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.EmailDomainAdvisor;
import com.salesforce.dataquality.algorithm.RegionalPhoneNormalizer;
import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.dto.CleanupPreviewDTO;
import com.salesforce.dataquality.model.dto.QualityIssueDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

/**
 * Service for detecting data quality issues and generating before-and-after cleanup diff previews.
 * Adheres strictly to:
 * 1. Regional phone rules (No guessing missing country codes).
 * 2. Email domain typo suggestions (Advisory suggestions only - never silent replacement).
 * 3. User approval requirement for all cleanup operations.
 */
@Service
public class DataQualityService {

    private final LocalSecurityProperties properties;

    public DataQualityService(LocalSecurityProperties properties) {
        this.properties = properties;
    }

    public List<QualityIssueDTO> analyzeRecords(List<SalesforceRecord> records, String overrideRegion, Boolean overrideEnforceExplicit) {
        List<QualityIssueDTO> issues = new ArrayList<>();
        String region = overrideRegion != null ? overrideRegion : properties.getPhone().getDefaultRegion();
        boolean enforceExplicit = overrideEnforceExplicit != null ? overrideEnforceExplicit : properties.getPhone().isEnforceExplicitCountryCode();

        for (SalesforceRecord record : records) {
            String recordId = record.getId();
            String recordName = record.getName();

            // 1. Phone Quality & Normalization Analysis
            String phone = record.getStringField("Phone");
            if (phone != null && !phone.isEmpty()) {
                RegionalPhoneNormalizer.Result phoneResult = RegionalPhoneNormalizer.normalize(phone, region, enforceExplicit);
                if (phoneResult.getStatus() == RegionalPhoneNormalizer.Status.NORMALIZED) {
                    issues.add(new QualityIssueDTO(
                            recordId, recordName, "Phone",
                            QualityIssueDTO.IssueType.INVALID_PHONE_FORMAT,
                            phone, phoneResult.getNormalizedValue(),
                            phoneResult.getMessage(), true
                    ));
                } else if (phoneResult.getStatus() == RegionalPhoneNormalizer.Status.UNRESOLVED_COUNTRY_CODE) {
                    issues.add(new QualityIssueDTO(
                            recordId, recordName, "Phone",
                            QualityIssueDTO.IssueType.UNRESOLVED_COUNTRY_CODE,
                            phone, null,
                            phoneResult.getMessage() + " (User manual intervention required)", false
                    ));
                }
            }

            // 2. Email Typo Suggestion Analysis (Non-destructive)
            String email = record.getStringField("Email");
            if (email != null && !email.isEmpty()) {
                EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect(email);
                if (advice.isTypoDetected()) {
                    issues.add(new QualityIssueDTO(
                            recordId, recordName, "Email",
                            QualityIssueDTO.IssueType.EMAIL_DOMAIN_TYPO_SUGGESTION,
                            email, advice.getSuggestedEmail(),
                            advice.getAdvisoryNote(), true
                    ));
                }
            }

            // 3. Excessive Whitespace Analysis
            String name = record.getName();
            if (name != null) {
                String trimmed = name.trim().replaceAll("\\s+", " ");
                if (!name.equals(trimmed)) {
                    issues.add(new QualityIssueDTO(
                            recordId, recordName, "Name",
                            QualityIssueDTO.IssueType.EXCESSIVE_WHITESPACE,
                            name, trimmed,
                            "Contains leading, trailing, or multiple internal whitespaces", true
                    ));
                }
            }

            // 4. Inconsistent Casing (ALL CAPS detection for names longer than 4 chars)
            if (name != null && name.length() > 4 && name.equals(name.toUpperCase()) && name.matches(".*[A-Z].*")) {
                String titleCased = toTitleCase(name);
                issues.add(new QualityIssueDTO(
                        recordId, recordName, "Name",
                        QualityIssueDTO.IssueType.INCONSISTENT_CASING,
                        name, titleCased,
                        "Name is formatted in ALL CAPS. Proposed Title Case normalization.", true
                ));
            }
        }

        return issues;
    }

    public List<CleanupPreviewDTO> generateCleanupPreviews(List<SalesforceRecord> records, String overrideRegion, Boolean overrideEnforceExplicit) {
        List<QualityIssueDTO> issues = analyzeRecords(records, overrideRegion, overrideEnforceExplicit);
        List<CleanupPreviewDTO> previews = new ArrayList<>();

        for (QualityIssueDTO issue : issues) {
            if (issue.getSuggestedCorrection() != null && !issue.getSuggestedCorrection().equals(issue.getCurrentValue())) {
                previews.add(new CleanupPreviewDTO(
                        issue.getRecordId(),
                        issue.getRecordName(),
                        issue.getFieldName(),
                        issue.getCurrentValue(),
                        issue.getSuggestedCorrection(),
                        issue.getIssueType().name(),
                        issue.getIssueType() == QualityIssueDTO.IssueType.EMAIL_DOMAIN_TYPO_SUGGESTION ? "WARNING" : "INFO",
                        false // Must be explicitly approved by user
                ));
            }
        }

        return previews;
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
