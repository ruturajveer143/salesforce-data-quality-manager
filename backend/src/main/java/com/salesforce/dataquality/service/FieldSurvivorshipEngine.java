package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.survivorship.FieldDiff;
import com.salesforce.dataquality.model.survivorship.SurvivorshipStrategy;

import java.time.Instant;
import java.util.*;

/**
 * Pure JDK 17 Enterprise Field Survivorship Engine.
 * Evaluates field-by-field differences across participating duplicate records,
 * applies configurable survivorship rules, enforces read-only system field protection,
 * and produces deterministic before/after diffs for preview and execution.
 */
public class FieldSurvivorshipEngine {

    /**
     * Standard Salesforce system fields that are strictly non-updateable.
     */
    public static final Set<String> SYSTEM_READ_ONLY_FIELDS = Collections.unmodifiableSet(new HashSet<>(Arrays.asList(
            "id",
            "createddate",
            "createdbyid",
            "lastmodifieddate",
            "lastmodifiedbyid",
            "systemmodstamp",
            "isdeleted"
    )));

    /**
     * Known common placeholder values that do not represent complete business information.
     */
    private static final Set<String> PLACEHOLDERS = Collections.unmodifiableSet(new HashSet<>(Arrays.asList(
            "n/a", "na", "null", "none", "unknown", "test", "temp", "tbd", "undefined", "-"
    )));

    /**
     * Checks if a field name is a Salesforce system read-only field.
     */
    public static boolean isSystemReadOnly(String fieldName) {
        if (fieldName == null) return false;
        String lower = fieldName.trim().toLowerCase();
        return SYSTEM_READ_ONLY_FIELDS.contains(lower);
    }

    /**
     * Evaluates field survivorship for a cluster of duplicate records.
     *
     * @param masterRecord the chosen surviving master record
     * @param secondaryRecords duplicate records to be merged
     * @param strategyByField optional map of fieldName -> SurvivorshipStrategy (falls back to defaultStrategy)
     * @param defaultStrategy fallback strategy (e.g. USE_NON_EMPTY_VALUE or KEEP_MASTER_VALUE)
     * @param userOverrides optional map of fieldName -> explicit override value or specific recordId
     * @return List of FieldDiff items sorted deterministically by field name
     */
    public List<FieldDiff> evaluateSurvivorship(
            Map<String, Object> masterRecord,
            List<Map<String, Object>> secondaryRecords,
            Map<String, SurvivorshipStrategy> strategyByField,
            SurvivorshipStrategy defaultStrategy,
            Map<String, Object> userOverrides) {

        if (masterRecord == null) {
            throw new IllegalArgumentException("Master record cannot be null");
        }
        if (secondaryRecords == null) {
            secondaryRecords = Collections.emptyList();
        }
        if (defaultStrategy == null) {
            defaultStrategy = SurvivorshipStrategy.KEEP_MASTER_VALUE;
        }

        String masterId = String.valueOf(masterRecord.getOrDefault("Id", ""));

        // Collect all distinct business fields present on any participating record
        Set<String> allFieldNames = new TreeSet<>(String.CASE_INSENSITIVE_ORDER);
        allFieldNames.addAll(masterRecord.keySet());
        for (Map<String, Object> sec : secondaryRecords) {
            if (sec != null) {
                allFieldNames.addAll(sec.keySet());
            }
        }

        List<FieldDiff> diffs = new ArrayList<>();

        for (String fieldName : allFieldNames) {
            // Filter internal engine flags
            if ("isMerged".equalsIgnoreCase(fieldName) || "mergedIntoId".equalsIgnoreCase(fieldName)
                    || "mergedAt".equalsIgnoreCase(fieldName)) {
                continue;
            }

            boolean readOnly = isSystemReadOnly(fieldName);
            Object masterVal = masterRecord.get(fieldName);
            FieldDiff diff = new FieldDiff(fieldName, getFieldLabel(fieldName), masterVal, readOnly);

            // Collect duplicate values
            for (Map<String, Object> sec : secondaryRecords) {
                if (sec != null) {
                    String secId = String.valueOf(sec.getOrDefault("Id", ""));
                    diff.addDuplicateValue(secId, sec.get(fieldName));
                }
            }

            // System read-only fields strictly retain master value and cannot be overridden
            if (readOnly) {
                diff.setSurvivingValue(masterVal);
                diff.setSourceRecordId(masterId);
                diff.setStrategy(SurvivorshipStrategy.KEEP_MASTER_VALUE);
                diff.setChanged(false);
                diff.setReason("Salesforce system read-only field (cannot be modified)");
                diffs.add(diff);
                continue;
            }

            // Check if user has explicit override for this field
            if (userOverrides != null && userOverrides.containsKey(fieldName)) {
                Object overrideVal = userOverrides.get(fieldName);
                // The override could be an explicit value or a recordId reference
                diff.setStrategy(SurvivorshipStrategy.USER_SELECTED_VALUE);
                diff.setReason("User explicitly selected surviving value");

                // Check if overrideVal matches a participating recordId
                if (overrideVal instanceof String && masterId.equals(overrideVal)) {
                    diff.setSurvivingValue(masterVal);
                    diff.setSourceRecordId(masterId);
                } else {
                    boolean foundRecord = false;
                    for (Map<String, Object> sec : secondaryRecords) {
                        String secId = String.valueOf(sec.getOrDefault("Id", ""));
                        if (secId.equals(overrideVal)) {
                            diff.setSurvivingValue(sec.get(fieldName));
                            diff.setSourceRecordId(secId);
                            foundRecord = true;
                            break;
                        }
                    }
                    if (!foundRecord) {
                        // Direct custom literal value override
                        diff.setSurvivingValue(overrideVal);
                        diff.setSourceRecordId("USER_OVERRIDE");
                    }
                }

                diff.setChanged(!areValuesEqual(masterVal, diff.getSurvivingValue()));
                diffs.add(diff);
                continue;
            }

            // Determine strategy for this field
            SurvivorshipStrategy strategy = (strategyByField != null && strategyByField.containsKey(fieldName))
                    ? strategyByField.get(fieldName)
                    : defaultStrategy;
            diff.setStrategy(strategy);

            applyStrategy(diff, masterId, masterRecord, secondaryRecords, strategy, fieldName);
            diffs.add(diff);
        }

        return diffs;
    }

    private void applyStrategy(FieldDiff diff, String masterId, Map<String, Object> masterRecord,
                               List<Map<String, Object>> secondaryRecords,
                               SurvivorshipStrategy strategy, String fieldName) {

        Object masterVal = masterRecord.get(fieldName);

        switch (strategy) {
            case KEEP_MASTER_VALUE:
                diff.setSurvivingValue(masterVal);
                diff.setSourceRecordId(masterId);
                diff.setChanged(false);
                diff.setReason("Retained master record value by default rule");
                break;

            case USE_NON_EMPTY_VALUE:
                if (isPopulated(masterVal)) {
                    diff.setSurvivingValue(masterVal);
                    diff.setSourceRecordId(masterId);
                    diff.setChanged(false);
                    diff.setReason("Master value is already populated");
                } else {
                    // Search secondary records for first/best non-empty value
                    Map<String, Object> bestSec = null;
                    for (Map<String, Object> sec : secondaryRecords) {
                        if (sec != null && isPopulated(sec.get(fieldName))) {
                            if (bestSec == null || compareCompleteness(sec.get(fieldName), bestSec.get(fieldName)) > 0) {
                                bestSec = sec;
                            }
                        }
                    }
                    if (bestSec != null) {
                        Object secVal = bestSec.get(fieldName);
                        String secId = String.valueOf(bestSec.getOrDefault("Id", ""));
                        diff.setSurvivingValue(secVal);
                        diff.setSourceRecordId(secId);
                        diff.setChanged(true);
                        diff.setReason("Adopted non-empty value from duplicate record " + secId);
                    } else {
                        diff.setSurvivingValue(masterVal);
                        diff.setSourceRecordId(masterId);
                        diff.setChanged(false);
                        diff.setReason("Field is empty across all participating records");
                    }
                }
                break;

            case MOST_COMPLETE_VALUE:
                Map<String, Object> bestRecord = masterRecord;
                Object bestVal = masterVal;
                String bestId = masterId;

                for (Map<String, Object> sec : secondaryRecords) {
                    if (sec != null) {
                        Object secVal = sec.get(fieldName);
                        if (compareCompleteness(secVal, bestVal) > 0) {
                            bestVal = secVal;
                            bestRecord = sec;
                            bestId = String.valueOf(sec.getOrDefault("Id", ""));
                        }
                    }
                }

                diff.setSurvivingValue(bestVal);
                diff.setSourceRecordId(bestId);
                diff.setChanged(!areValuesEqual(masterVal, bestVal));
                diff.setReason(bestId.equals(masterId)
                        ? "Master record provides most complete value"
                        : "Adopted most complete value from duplicate " + bestId);
                break;

            case NEWEST_VALUE:
                Map<String, Object> newestRec = masterRecord;
                Instant newestTs = extractTimestamp(masterRecord, true);

                for (Map<String, Object> sec : secondaryRecords) {
                    if (sec != null && isPopulated(sec.get(fieldName))) {
                        Instant secTs = extractTimestamp(sec, true);
                        if (secTs != null && (newestTs == null || secTs.isAfter(newestTs))) {
                            newestTs = secTs;
                            newestRec = sec;
                        }
                    }
                }

                Object newestVal = newestRec.get(fieldName);
                String newestId = String.valueOf(newestRec.getOrDefault("Id", ""));
                diff.setSurvivingValue(newestVal);
                diff.setSourceRecordId(newestId);
                diff.setChanged(!areValuesEqual(masterVal, newestVal));
                diff.setReason("Adopted value from most recently updated record (" + newestId + ")");
                break;

            case OLDEST_VALUE:
                Map<String, Object> oldestRec = masterRecord;
                Instant oldestTs = extractTimestamp(masterRecord, false);

                for (Map<String, Object> sec : secondaryRecords) {
                    if (sec != null && isPopulated(sec.get(fieldName))) {
                        Instant secTs = extractTimestamp(sec, false);
                        if (secTs != null && (oldestTs == null || secTs.isBefore(oldestTs))) {
                            oldestTs = secTs;
                            oldestRec = sec;
                        }
                    }
                }

                Object oldestVal = oldestRec.get(fieldName);
                String oldestId = String.valueOf(oldestRec.getOrDefault("Id", ""));
                diff.setSurvivingValue(oldestVal);
                diff.setSourceRecordId(oldestId);
                diff.setChanged(!areValuesEqual(masterVal, oldestVal));
                diff.setReason("Adopted value from earliest created record (" + oldestId + ")");
                break;

            case USER_SELECTED_VALUE:
            default:
                diff.setSurvivingValue(masterVal);
                diff.setSourceRecordId(masterId);
                diff.setChanged(false);
                diff.setReason("Retained master record value");
                break;
        }
    }

    /**
     * Checks if a value is non-null, non-empty, and non-placeholder.
     */
    public static boolean isPopulated(Object value) {
        if (value == null) return false;
        String str = String.valueOf(value).trim();
        if (str.isEmpty()) return false;
        return !PLACEHOLDERS.contains(str.toLowerCase());
    }

    /**
     * Compares two values for completeness (longer, more detailed non-placeholder value wins).
     */
    private int compareCompleteness(Object val1, Object val2) {
        boolean p1 = isPopulated(val1);
        boolean p2 = isPopulated(val2);
        if (p1 && !p2) return 1;
        if (!p1 && p2) return -1;
        if (!p1 && !p2) return 0;

        String s1 = String.valueOf(val1).trim();
        String s2 = String.valueOf(val2).trim();
        return Integer.compare(s1.length(), s2.length());
    }

    /**
     * Checks equality between two field values handling string representation and nulls.
     */
    public static boolean areValuesEqual(Object v1, Object v2) {
        if (v1 == null && v2 == null) return true;
        if (v1 == null || v2 == null) return false;
        return String.valueOf(v1).trim().equals(String.valueOf(v2).trim());
    }

    /**
     * Extracts an Instant timestamp from record (LastModifiedDate or CreatedDate).
     */
    private Instant extractTimestamp(Map<String, Object> rec, boolean preferModified) {
        if (rec == null) return null;
        String tsStr = null;
        if (preferModified) {
            tsStr = (String) rec.get("LastModifiedDate");
            if (tsStr == null) tsStr = (String) rec.get("CreatedDate");
        } else {
            tsStr = (String) rec.get("CreatedDate");
            if (tsStr == null) tsStr = (String) rec.get("LastModifiedDate");
        }
        if (tsStr == null || tsStr.trim().isEmpty()) return null;
        try {
            return Instant.parse(tsStr.trim());
        } catch (Exception e) {
            return null;
        }
    }

    public Map<String, Object> createSurvivingSnapshot(Map<String, Object> masterRecord, List<FieldDiff> diffs) {
        Map<String, Object> snapshot = new HashMap<>(masterRecord != null ? masterRecord : Collections.emptyMap());
        if (diffs != null) {
            for (FieldDiff d : diffs) {
                if (d.getSurvivingValue() != null) {
                    snapshot.put(d.getFieldName(), d.getSurvivingValue());
                }
            }
        }
        return snapshot;
    }

    private String getFieldLabel(String fieldName) {
        if (fieldName == null) return "";
        // Convert camelCase or PascalCase to human label
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < fieldName.length(); i++) {
            char c = fieldName.charAt(i);
            if (i > 0 && Character.isUpperCase(c) && !Character.isUpperCase(fieldName.charAt(i - 1))) {
                sb.append(" ");
            }
            sb.append(c);
        }
        return sb.toString();
    }
}
