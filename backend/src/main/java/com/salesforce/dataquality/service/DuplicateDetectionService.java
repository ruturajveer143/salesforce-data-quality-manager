package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.JaroWinklerMatcher;
import com.salesforce.dataquality.algorithm.LevenshteinMatcher;
import com.salesforce.dataquality.model.dto.DuplicateGroupDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.springframework.stereotype.Service;

import java.util.*;

/**
 * 100% Local In-Memory Duplicate Detection Engine.
 * Evaluates records using deterministic blocking and fuzzy scoring metrics (Jaro-Winkler, Levenshtein).
 * Zero external calls or AI processing.
 */
@Service
public class DuplicateDetectionService {

    public List<DuplicateGroupDTO> detectDuplicates(List<SalesforceRecord> records) {
        if (records == null || records.size() < 2) {
            return Collections.emptyList();
        }

        List<DuplicateGroupDTO> groups = new ArrayList<>();
        Set<String> processedIds = new HashSet<>();
        int clusterCounter = 1;

        for (int i = 0; i < records.size(); i++) {
            SalesforceRecord r1 = records.get(i);
            if (processedIds.contains(r1.getId())) continue;

            List<SalesforceRecord> cluster = new ArrayList<>();
            List<String> matchReasons = new ArrayList<>();
            double maxConfidence = 0.0;

            for (int j = i + 1; j < records.size(); j++) {
                SalesforceRecord r2 = records.get(j);
                if (processedIds.contains(r2.getId())) continue;

                MatchResult match = evaluatePair(r1, r2);
                if (match.isMatch()) {
                    if (cluster.isEmpty()) {
                        cluster.add(r1);
                    }
                    cluster.add(r2);
                    matchReasons.addAll(match.getReasons());
                    maxConfidence = Math.max(maxConfidence, match.getConfidence());
                    processedIds.add(r2.getId());
                }
            }

            if (!cluster.isEmpty()) {
                processedIds.add(r1.getId());
                SalesforceRecord master = selectMasterRecord(cluster);

                DuplicateGroupDTO group = new DuplicateGroupDTO(
                        "DUP-CLUSTER-" + String.format("%03d", clusterCounter++),
                        (int) Math.round(maxConfidence * 100),
                        matchReasons.stream().distinct().toList(),
                        cluster,
                        master.getId(),
                        "Recommended based on highest field completeness (" + countPopulatedFields(master) + " populated fields)"
                );
                groups.add(group);
            }
        }

        return groups;
    }

    private MatchResult evaluatePair(SalesforceRecord r1, SalesforceRecord r2) {
        List<String> reasons = new ArrayList<>();
        double score = 0.0;

        // 1. Phone match (exact cleaned digits)
        String phone1 = cleanPhone(r1.getStringField("Phone"));
        String phone2 = cleanPhone(r2.getStringField("Phone"));
        if (phone1 != null && phone2 != null && !phone1.isEmpty() && phone1.equals(phone2)) {
            score += 0.50;
            reasons.add("Exact cleaned phone match: " + phone1);
        }

        // 2. Email match
        String email1 = r1.getStringField("Email");
        String email2 = r2.getStringField("Email");
        if (email1 != null && email2 != null && email1.equalsIgnoreCase(email2)) {
            score += 0.60;
            reasons.add("Exact email match: " + email1);
        }

        // 3. Name fuzzy match (Jaro-Winkler)
        String name1 = r1.getName();
        String name2 = r2.getName();
        if (name1 != null && name2 != null) {
            double nameSim = JaroWinklerMatcher.similarity(name1, name2);
            if (nameSim >= 0.85) {
                score += nameSim * 0.45;
                reasons.add(String.format("Fuzzy name match (%.1f%% Jaro-Winkler): '%s' vs '%s'", nameSim * 100, name1, name2));
            }
        }

        // 4. Street address match
        String street1 = r1.getStringField("BillingStreet");
        String street2 = r2.getStringField("BillingStreet");
        if (street1 != null && street2 != null) {
            double streetSim = LevenshteinMatcher.normalizedSimilarity(street1, street2);
            if (streetSim >= 0.80) {
                score += streetSim * 0.20;
                reasons.add(String.format("Fuzzy street match (%.1f%% similarity)", streetSim * 100));
            }
        }

        double finalScore = Math.min(1.0, score);
        boolean isMatch = finalScore >= 0.70;
        return new MatchResult(isMatch, finalScore, reasons);
    }

    private String cleanPhone(String phone) {
        if (phone == null) return null;
        String digits = phone.replaceAll("[^0-9]", "");
        return digits.length() >= 7 ? digits : null;
    }

    private SalesforceRecord selectMasterRecord(List<SalesforceRecord> cluster) {
        // Pick record with the most populated fields; tiebreaker is most recent LastModifiedDate
        return cluster.stream()
                .max(Comparator.comparingInt(this::countPopulatedFields)
                        .thenComparing(r -> r.getLastModifiedDate() != null ? r.getLastModifiedDate() : ""))
                .orElse(cluster.get(0));
    }

    private int countPopulatedFields(SalesforceRecord record) {
        if (record.getFields() == null) return 0;
        int count = 0;
        for (Object v : record.getFields().values()) {
            if (v != null && !String.valueOf(v).trim().isEmpty()) {
                count++;
            }
        }
        return count;
    }

    private static class MatchResult {
        private final boolean match;
        private final double confidence;
        private final List<String> reasons;

        MatchResult(boolean match, double confidence, List<String> reasons) {
            this.match = match;
            this.confidence = confidence;
            this.reasons = reasons;
        }

        public boolean isMatch() { return match; }
        public double getConfidence() { return confidence; }
        public List<String> getReasons() { return reasons; }
    }
}
