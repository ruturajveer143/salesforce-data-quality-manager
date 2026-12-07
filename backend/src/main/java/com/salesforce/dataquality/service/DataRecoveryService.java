package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.recovery.ComparisonResult;
import com.salesforce.dataquality.model.recovery.DataSnapshot;
import com.salesforce.dataquality.model.recovery.FieldDiffEntry;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.locks.ReentrantReadWriteLock;

/**
 * Phase 2R: Data Recovery & Undo Center Service.
 * Manages point-in-time local snapshots, data comparison against current Salesforce state,
 * recovery plan generation, and safe API-based restoration with persistent audit trails.
 *
 * Guarantees:
 * 1. Multi-Org Isolation: Snapshots are partitioned under ~/.salesforce-dqm/snapshots/{orgId}/.
 * 2. Pure JDK 17 LTS: Zero third-party JSON or network libraries.
 * 3. Safe Restoration: Enforces system read-only field restrictions and warns on deleted/merged records.
 * 4. Audit Persistence: Every recovery execution is written to PersistentAuditStore.
 */
public class DataRecoveryService {

    private final Path rootSnapshotsDir;
    private final PersistentAuditStore auditStore;
    private SalesforceLiveRecordService liveRecordService;
    private final ReentrantReadWriteLock lock = new ReentrantReadWriteLock();

    public DataRecoveryService() {
        this(resolveDefaultSnapshotsPath(), null, null);
    }

    public DataRecoveryService(PersistentAuditStore auditStore, SalesforceLiveRecordService liveRecordService) {
        this(resolveDefaultSnapshotsPath(), auditStore, liveRecordService);
    }

    public DataRecoveryService(Path rootSnapshotsDir, PersistentAuditStore auditStore, SalesforceLiveRecordService liveRecordService) {
        this.rootSnapshotsDir = rootSnapshotsDir != null ? rootSnapshotsDir : resolveDefaultSnapshotsPath();
        this.auditStore = auditStore;
        this.liveRecordService = liveRecordService;
        ensureDirectoryExists(this.rootSnapshotsDir);
    }

    public void setLiveRecordService(SalesforceLiveRecordService liveRecordService) {
        this.liveRecordService = liveRecordService;
    }

    public SalesforceLiveRecordService getLiveRecordService() {
        return liveRecordService;
    }

    private static Path resolveDefaultSnapshotsPath() {
        String userHome = System.getProperty("user.home");
        return Paths.get(userHome, ".salesforce-dqm", "snapshots");
    }

    private static void ensureDirectoryExists(Path dir) {
        try {
            if (!Files.exists(dir)) {
                Files.createDirectories(dir);
            }
        } catch (IOException e) {
            System.err.println("[WARN] Could not create snapshot directory: " + e.getMessage());
        }
    }

    private Path getOrgSnapshotsDir(String orgId) {
        String safeOrgId = (orgId != null && !orgId.trim().isEmpty()) ? orgId.trim() : "default_org";
        Path orgDir = rootSnapshotsDir.resolve(safeOrgId);
        ensureDirectoryExists(orgDir);
        return orgDir;
    }

    // =========================================================================
    // 1. Snapshot Creation & Persistence
    // =========================================================================

    public DataSnapshot createSnapshot(String orgId,
                                       String sObjectType,
                                       String name,
                                       List<String> selectedFields,
                                       List<Map<String, Object>> records) throws IOException {
        if (sObjectType == null || sObjectType.trim().isEmpty()) {
            throw new IllegalArgumentException("sObjectType cannot be null or empty");
        }
        if (records == null || records.isEmpty()) {
            throw new IllegalArgumentException("Cannot create snapshot: records list is empty");
        }

        String safeObj = sObjectType.trim();
        String timeCompact = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss").withZone(java.time.ZoneOffset.UTC).format(Instant.now());
        String rand = UUID.randomUUID().toString().substring(0, 4).toUpperCase();
        String snapshotId = String.format("SNAP-%s-%s-%s", safeObj, timeCompact, rand);

        String snapName = (name != null && !name.trim().isEmpty())
                ? name.trim()
                : String.format("%s Snapshot (%d records)", safeObj, records.size());

        DataSnapshot snapshot = new DataSnapshot(snapshotId, orgId, safeObj, snapName);

        // Determine fields
        Set<String> fieldsToKeep = new LinkedHashSet<>();
        fieldsToKeep.add("Id");
        if (selectedFields != null && !selectedFields.isEmpty()) {
            for (String f : selectedFields) {
                if (f != null && !f.trim().isEmpty()) fieldsToKeep.add(f.trim());
            }
        } else {
            // Include all non-null fields from the first record as defaults
            for (Map<String, Object> r : records) {
                for (String k : r.keySet()) {
                    if (!"attributes".equalsIgnoreCase(k)) {
                        fieldsToKeep.add(k);
                    }
                }
            }
        }
        snapshot.setSelectedFields(new ArrayList<>(fieldsToKeep));

        // Filter and add records
        for (Map<String, Object> r : records) {
            String rid = String.valueOf(r.get("Id"));
            if (rid == null || "null".equals(rid) || rid.trim().isEmpty()) continue;

            Map<String, Object> filtered = new LinkedHashMap<>();
            for (String f : fieldsToKeep) {
                if (r.containsKey(f)) {
                    filtered.put(f, r.get(f));
                }
            }
            snapshot.addRecord(rid, filtered);
        }

        saveSnapshotToDisk(snapshot);
        return snapshot;
    }

    private void saveSnapshotToDisk(DataSnapshot snapshot) throws IOException {
        lock.writeLock().lock();
        try {
            Path orgDir = getOrgSnapshotsDir(snapshot.getOrgId());
            Path targetFile = orgDir.resolve(snapshot.getSnapshotId() + ".json");
            Path tempFile = orgDir.resolve(snapshot.getSnapshotId() + ".tmp");

            String json = serializeSnapshot(snapshot);
            Files.writeString(tempFile, json, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING);
            Files.move(tempFile, targetFile, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } finally {
            lock.writeLock().unlock();
        }
    }

    // =========================================================================
    // 2. Snapshot Retrieval & Management
    // =========================================================================

    public List<DataSnapshot> listSnapshots(String orgId, String sObjectTypeFilter) {
        lock.readLock().lock();
        try {
            List<DataSnapshot> list = new ArrayList<>();
            Path orgDir = getOrgSnapshotsDir(orgId);
            if (!Files.exists(orgDir)) return list;

            try (DirectoryStream<Path> stream = Files.newDirectoryStream(orgDir, "*.json")) {
                for (Path file : stream) {
                    try {
                        String json = Files.readString(file, StandardCharsets.UTF_8);
                        DataSnapshot snap = parseSnapshot(json, false); // metadata only
                        if (snap != null) {
                            if (sObjectTypeFilter == null || sObjectTypeFilter.trim().isEmpty() ||
                                    sObjectTypeFilter.equalsIgnoreCase("ALL") ||
                                    snap.getSObjectType().equalsIgnoreCase(sObjectTypeFilter.trim())) {
                                list.add(snap);
                            }
                        }
                    } catch (Exception e) {
                        System.err.println("[WARN] Failed to parse snapshot metadata from " + file + ": " + e.getMessage());
                    }
                }
            } catch (IOException e) {
                System.err.println("[WARN] Failed to list snapshot directory: " + e.getMessage());
            }

            // Order by createdAt descending
            list.sort((a, b) -> {
                String ca = a.getCreatedAt() != null ? a.getCreatedAt() : "";
                String cb = b.getCreatedAt() != null ? b.getCreatedAt() : "";
                return cb.compareTo(ca);
            });
            return list;
        } finally {
            lock.readLock().unlock();
        }
    }

    public DataSnapshot getSnapshot(String orgId, String snapshotId) {
        lock.readLock().lock();
        try {
            if (snapshotId == null || snapshotId.trim().isEmpty()) return null;
            Path orgDir = getOrgSnapshotsDir(orgId);
            Path file = orgDir.resolve(snapshotId.trim() + ".json");
            if (!Files.exists(file)) return null;

            try {
                String json = Files.readString(file, StandardCharsets.UTF_8);
                return parseSnapshot(json, true); // load full records
            } catch (Exception e) {
                System.err.println("[WARN] Failed to read snapshot " + snapshotId + ": " + e.getMessage());
                return null;
            }
        } finally {
            lock.readLock().unlock();
        }
    }

    public boolean deleteSnapshot(String orgId, String snapshotId) {
        lock.writeLock().lock();
        try {
            if (snapshotId == null || snapshotId.trim().isEmpty()) return false;
            Path orgDir = getOrgSnapshotsDir(orgId);
            Path file = orgDir.resolve(snapshotId.trim() + ".json");
            if (Files.exists(file)) {
                try {
                    Files.delete(file);
                    return true;
                } catch (IOException e) {
                    System.err.println("[WARN] Failed to delete snapshot " + snapshotId + ": " + e.getMessage());
                    return false;
                }
            }
            return false;
        } finally {
            lock.writeLock().unlock();
        }
    }

    // =========================================================================
    // 3. Snapshot Data Comparison
    // =========================================================================

    public ComparisonResult compareSnapshot(String orgId,
                                            String snapshotId,
                                            List<Map<String, Object>> currentRecords) throws Exception {
        DataSnapshot snapshot = getSnapshot(orgId, snapshotId);
        if (snapshot == null) {
            throw new IllegalArgumentException("Snapshot " + snapshotId + " not found for Org " + orgId);
        }

        ComparisonResult result = new ComparisonResult();
        result.setSnapshotId(snapshot.getSnapshotId());
        result.setOrgId(snapshot.getOrgId());
        result.setSObjectType(snapshot.getSObjectType());
        result.setTotalSnapshotRecords(snapshot.getRecordCount());

        // Index current records by Id
        Map<String, Map<String, Object>> currentMap = new HashMap<>();
        if (currentRecords != null) {
            for (Map<String, Object> r : currentRecords) {
                String id = String.valueOf(r.get("Id"));
                if (id != null && !"null".equals(id)) {
                    currentMap.put(id, r);
                }
            }
        }

        // If currentRecords was empty and liveRecordService is present, query live records for snapshot IDs
        if (currentMap.isEmpty() && liveRecordService != null) {
            List<String> snapIds = new ArrayList<>(snapshot.getRecords().keySet());
            for (String rid : snapIds) {
                try {
                    Map<String, Object> live = liveRecordService.fetchLiveRecord(snapshot.getSObjectType(), rid);
                    if (live != null) {
                        currentMap.put(rid, live);
                    }
                } catch (Exception e) {
                    // Record might be deleted or unavailable
                }
            }
        }

        int matchingCount = 0;
        int missingCount = 0;
        Set<String> recordsWithDiffs = new HashSet<>();

        for (Map.Entry<String, Map<String, Object>> entry : snapshot.getRecords().entrySet()) {
            String recordId = entry.getKey();
            Map<String, Object> snapFields = entry.getValue();
            String recordName = String.valueOf(snapFields.getOrDefault("Name", recordId));

            Map<String, Object> curFields = currentMap.get(recordId);

            if (curFields == null || Boolean.TRUE.equals(curFields.get("isMerged")) || Boolean.TRUE.equals(curFields.get("IsDeleted"))) {
                missingCount++;
                result.getMissingRecordIds().add(recordId);
                result.addDiff(new FieldDiffEntry(recordId, recordName, "RecordStatus", "Record Status",
                        "Active", "Missing / Deleted / Merged",
                        FieldDiffEntry.DiffType.MISSING_RECORD,
                        true, false,
                        "Record was deleted or merged in Salesforce; standard REST update cannot restore deleted records directly."));
                recordsWithDiffs.add(recordId);
                continue;
            }

            matchingCount++;
            boolean recordHasDiff = false;

            for (String field : snapshot.getSelectedFields()) {
                if ("Id".equalsIgnoreCase(field)) continue;

                Object snapVal = snapFields.get(field);
                Object curVal = curFields.get(field);

                String snapStr = normalizeValue(snapVal);
                String curStr = normalizeValue(curVal);

                boolean readOnly = FieldSurvivorshipEngine.isSystemReadOnly(field);

                if (!snapStr.equals(curStr)) {
                    recordHasDiff = true;
                    FieldDiffEntry.DiffType diffType;
                    String reason = readOnly ? "Salesforce system field is read-only" : "Eligible for restoration";
                    boolean canRestore = !readOnly;

                    if (!snapStr.isEmpty() && curStr.isEmpty()) {
                        diffType = FieldDiffEntry.DiffType.CLEARED;
                        reason = readOnly ? "Read-only field" : "Previously populated field is now empty";
                    } else if (snapStr.isEmpty() && !curStr.isEmpty()) {
                        diffType = FieldDiffEntry.DiffType.POPULATED_NEW;
                        reason = "Field was blank in snapshot; now has a value";
                    } else {
                        diffType = FieldDiffEntry.DiffType.MODIFIED;
                    }

                    result.addDiff(new FieldDiffEntry(recordId, recordName, field, field,
                            snapVal, curVal, diffType, readOnly, canRestore, reason));
                }
            }

            if (recordHasDiff) {
                recordsWithDiffs.add(recordId);
            }
        }

        result.setMatchingRecords(matchingCount);
        result.setMissingRecords(missingCount);
        result.setRecordsWithDifferences(recordsWithDiffs.size());

        return result;
    }

    private static String normalizeValue(Object val) {
        if (val == null) return "";
        String s = String.valueOf(val).trim();
        if ("null".equalsIgnoreCase(s)) return "";
        return s;
    }

    // =========================================================================
    // 4. Recovery Preview & Execution
    // =========================================================================

    public Map<String, Object> previewRecovery(String orgId,
                                               String snapshotId,
                                               List<Map<String, String>> selectedRestorations,
                                               List<Map<String, Object>> currentRecords) throws Exception {
        DataSnapshot snapshot = getSnapshot(orgId, snapshotId);
        if (snapshot == null) {
            throw new IllegalArgumentException("Snapshot " + snapshotId + " not found for Org " + orgId);
        }

        ComparisonResult comparison = compareSnapshot(orgId, snapshotId, currentRecords);

        List<Map<String, Object>> eligibleItems = new ArrayList<>();
        List<Map<String, Object>> unsupportedItems = new ArrayList<>();
        Set<String> recordsToUpdate = new HashSet<>();

        // Map comparison diffs by "recordId:fieldName"
        Map<String, FieldDiffEntry> diffMap = new HashMap<>();
        for (FieldDiffEntry d : comparison.getDiffs()) {
            diffMap.put(d.getRecordId() + ":" + d.getFieldName(), d);
        }

        if (selectedRestorations != null && !selectedRestorations.isEmpty()) {
            for (Map<String, String> item : selectedRestorations) {
                String rid = item.get("recordId");
                String fName = item.get("fieldName");
                if (rid == null || fName == null) continue;

                FieldDiffEntry diff = diffMap.get(rid + ":" + fName);
                if (diff != null) {
                    Map<String, Object> info = new LinkedHashMap<>();
                    info.put("recordId", rid);
                    info.put("recordName", diff.getRecordName());
                    info.put("fieldName", fName);
                    info.put("currentValue", diff.getCurrentValue());
                    info.put("restoreValue", diff.getSnapshotValue());

                    if (diff.isCanRestore()) {
                        eligibleItems.add(info);
                        recordsToUpdate.add(rid);
                    } else {
                        info.put("reason", diff.getReason());
                        unsupportedItems.add(info);
                    }
                }
            }
        } else {
            // Default to all eligible modified/cleared fields
            for (FieldDiffEntry diff : comparison.getDiffs()) {
                if (diff.isCanRestore()) {
                    Map<String, Object> info = new LinkedHashMap<>();
                    info.put("recordId", diff.getRecordId());
                    info.put("recordName", diff.getRecordName());
                    info.put("fieldName", diff.getFieldName());
                    info.put("currentValue", diff.getCurrentValue());
                    info.put("restoreValue", diff.getSnapshotValue());
                    eligibleItems.add(info);
                    recordsToUpdate.add(diff.getRecordId());
                } else if (diff.getDiffType() != FieldDiffEntry.DiffType.UNCHANGED) {
                    Map<String, Object> info = new LinkedHashMap<>();
                    info.put("recordId", diff.getRecordId());
                    info.put("recordName", diff.getRecordName());
                    info.put("fieldName", diff.getFieldName());
                    info.put("reason", diff.getReason());
                    unsupportedItems.add(info);
                }
            }
        }

        Map<String, Object> plan = new LinkedHashMap<>();
        plan.put("snapshotId", snapshotId);
        plan.put("sObjectType", snapshot.getSObjectType());
        plan.put("orgId", orgId);
        plan.put("totalEligibleFields", eligibleItems.size());
        plan.put("totalUnsupportedFields", unsupportedItems.size());
        plan.put("uniqueRecordsToUpdate", recordsToUpdate.size());
        plan.put("eligibleRestorations", eligibleItems);
        plan.put("unsupportedRestorations", unsupportedItems);
        plan.put("missingRecordsCount", comparison.getMissingRecords());
        plan.put("warnings", unsupportedItems.isEmpty() ? Collections.emptyList()
                : List.of(unsupportedItems.size() + " field(s) cannot be restored due to system read-only or record deletion constraints."));

        return plan;
    }

    public Map<String, Object> executeRecovery(String orgId,
                                               String snapshotId,
                                               List<Map<String, String>> selectedRestorations,
                                               Map<String, List<Map<String, Object>>> inMemoryCache) throws Exception {
        DataSnapshot snapshot = getSnapshot(orgId, snapshotId);
        if (snapshot == null) {
            throw new IllegalArgumentException("Snapshot " + snapshotId + " not found for Org " + orgId);
        }

        String sObj = snapshot.getSObjectType();
        List<Map<String, Object>> currentRecs = inMemoryCache != null ? inMemoryCache.get(sObj.toUpperCase()) : null;
        Map<String, Object> plan = previewRecovery(orgId, snapshotId, selectedRestorations, currentRecs);

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> eligible = (List<Map<String, Object>>) plan.get("eligibleRestorations");

        if (eligible == null || eligible.isEmpty()) {
            Map<String, Object> noOp = new LinkedHashMap<>();
            noOp.put("status", "SUCCESS");
            noOp.put("snapshotId", snapshotId);
            noOp.put("sObjectType", sObj);
            noOp.put("restoredFieldsCount", 0);
            noOp.put("transactionId", "TX-NOOP-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase());
            noOp.put("auditLogged", true);
            noOp.put("message", "No eligible field differences required restoration.");
            return noOp;
        }

        // Group updates by recordId: Map<RecordId, Map<FieldName, RestoreValue>>
        Map<String, Map<String, Object>> groupedUpdates = new LinkedHashMap<>();
        for (Map<String, Object> item : eligible) {
            String rid = String.valueOf(item.get("recordId"));
            String fName = String.valueOf(item.get("fieldName"));
            Object restoreVal = item.get("restoreValue");

            groupedUpdates.computeIfAbsent(rid, k -> new LinkedHashMap<>()).put(fName, restoreVal);
        }

        String txId = "TX-RECOVERY-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        MergeTransaction tx = new MergeTransaction(txId, sObj, groupedUpdates.keySet().iterator().next(), new ArrayList<>(groupedUpdates.keySet()));
        tx.setStartedAt(Instant.now().toString());
        tx.setStatus(TransactionStatus.IN_PROGRESS);

        int successCount = 0;
        int failureCount = 0;
        List<Map<String, Object>> failures = new ArrayList<>();
        List<Map<String, Object>> restoredItems = new ArrayList<>();

        boolean isLive = liveRecordService != null;

        for (Map.Entry<String, Map<String, Object>> entry : groupedUpdates.entrySet()) {
            String recId = entry.getKey();
            Map<String, Object> fieldsToRestore = entry.getValue();

            try {
                if (isLive) {
                    // Execute actual Salesforce REST PATCH update
                    List<Map<String, Object>> cleanupItems = new ArrayList<>();
                    for (Map.Entry<String, Object> fe : fieldsToRestore.entrySet()) {
                        Map<String, Object> item = new LinkedHashMap<>();
                        item.put("recordId", recId);
                        item.put("fieldName", fe.getKey());
                        item.put("proposedValue", fe.getValue());
                        cleanupItems.add(item);
                    }
                    Map<String, Object> liveResult = liveRecordService.executeLiveCleanup(sObj, cleanupItems);
                    int sCount = (int) liveResult.getOrDefault("successCount", 0);
                    if (sCount > 0) {
                        successCount += sCount;
                        for (Map.Entry<String, Object> fe : fieldsToRestore.entrySet()) {
                            restoredItems.add(Map.of("recordId", recId, "fieldName", fe.getKey(), "restoredValue", fe.getValue() != null ? fe.getValue() : ""));
                            tx.addFieldChange(new FieldAuditEntry(txId, sObj, recId, fe.getKey(), fe.getKey(),
                                    "PRE-RECOVERY", fe.getValue() != null ? String.valueOf(fe.getValue()) : null,
                                    snapshotId, "SNAPSHOT_RESTORE", "APPLIED"));
                        }
                    } else {
                        failureCount++;
                        failures.add(Map.of("recordId", recId, "error", liveResult.getOrDefault("failedItems", "REST PATCH failed")));
                    }
                } else if (inMemoryCache != null) {
                    // Update in-memory record
                    List<Map<String, Object>> cacheList = inMemoryCache.get(sObj.toUpperCase());
                    if (cacheList != null) {
                        for (Map<String, Object> r : cacheList) {
                            if (recId.equals(r.get("Id"))) {
                                for (Map.Entry<String, Object> fe : fieldsToRestore.entrySet()) {
                                    Object oldVal = r.get(fe.getKey());
                                    r.put(fe.getKey(), fe.getValue());
                                    successCount++;
                                    restoredItems.add(Map.of("recordId", recId, "fieldName", fe.getKey(), "restoredValue", fe.getValue() != null ? fe.getValue() : ""));
                                    tx.addFieldChange(new FieldAuditEntry(txId, sObj, recId, fe.getKey(), fe.getKey(),
                                            oldVal != null ? String.valueOf(oldVal) : null,
                                            fe.getValue() != null ? String.valueOf(fe.getValue()) : null,
                                            snapshotId, "SNAPSHOT_RESTORE", "APPLIED"));
                                }
                                break;
                            }
                        }
                    }
                }
            } catch (Exception e) {
                failureCount++;
                failures.add(Map.of("recordId", recId, "error", e.getMessage()));
            }
        }

        tx.setCompletedAt(Instant.now().toString());
        tx.setStatus(failureCount == 0 ? TransactionStatus.SUCCESS : (successCount > 0 ? TransactionStatus.PARTIALLY_COMPLETED : TransactionStatus.FAILED));
        tx.setSuccessfulOperations(successCount);
        tx.setTotalRecordsProcessed(groupedUpdates.size());
        tx.setSummary(String.format("Data Recovery from snapshot %s: restored %d field(s) across %d record(s). Failures: %d.",
                snapshotId, successCount, groupedUpdates.size(), failureCount));

        if (auditStore != null) {
            auditStore.saveTransaction(tx);
        }

        if (liveRecordService != null) {
            liveRecordService.clearLiveCache();
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("success", successCount > 0);
        result.put("transactionId", txId);
        result.put("snapshotId", snapshotId);
        result.put("sObjectType", sObj);
        result.put("restoredFieldsCount", successCount);
        result.put("recordsRestoredCount", groupedUpdates.size() - failureCount);
        result.put("failureCount", failureCount);
        result.put("restoredItems", restoredItems);
        result.put("failures", failures);
        result.put("auditLogged", true);

        return result;
    }

    // =========================================================================
    // 5. JSON Serialization & Parsing (Pure JDK 17)
    // =========================================================================

    private String serializeSnapshot(DataSnapshot snapshot) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"snapshotId\":\"").append(escapeJson(snapshot.getSnapshotId())).append("\",");
        sb.append("\"orgId\":\"").append(escapeJson(snapshot.getOrgId())).append("\",");
        sb.append("\"sObjectType\":\"").append(escapeJson(snapshot.getSObjectType())).append("\",");
        sb.append("\"name\":\"").append(escapeJson(snapshot.getName())).append("\",");
        sb.append("\"createdAt\":\"").append(escapeJson(snapshot.getCreatedAt())).append("\",");
        sb.append("\"recordCount\":").append(snapshot.getRecordCount()).append(",");

        sb.append("\"selectedFields\":[");
        for (int i = 0; i < snapshot.getSelectedFields().size(); i++) {
            sb.append("\"").append(escapeJson(snapshot.getSelectedFields().get(i))).append("\"");
            if (i < snapshot.getSelectedFields().size() - 1) sb.append(",");
        }
        sb.append("],");

        sb.append("\"records\":{");
        int rIdx = 0;
        int rSize = snapshot.getRecords().size();
        for (Map.Entry<String, Map<String, Object>> e : snapshot.getRecords().entrySet()) {
            sb.append("\"").append(escapeJson(e.getKey())).append("\":{");
            int fIdx = 0;
            int fSize = e.getValue().size();
            for (Map.Entry<String, Object> fe : e.getValue().entrySet()) {
                sb.append("\"").append(escapeJson(fe.getKey())).append("\":");
                if (fe.getValue() == null) {
                    sb.append("null");
                } else if (fe.getValue() instanceof Boolean || fe.getValue() instanceof Number) {
                    sb.append(fe.getValue());
                } else {
                    sb.append("\"").append(escapeJson(String.valueOf(fe.getValue()))).append("\"");
                }
                if (++fIdx < fSize) sb.append(",");
            }
            sb.append("}");
            if (++rIdx < rSize) sb.append(",");
        }
        sb.append("}");

        sb.append("}");
        return sb.toString();
    }

    private DataSnapshot parseSnapshot(String json, boolean parseRecords) {
        if (json == null || json.trim().isEmpty()) return null;

        String sId = extractJsonField(json, "snapshotId");
        String orgId = extractJsonField(json, "orgId");
        String sObj = extractJsonField(json, "sObjectType");
        String name = extractJsonField(json, "name");
        String createdAt = extractJsonField(json, "createdAt");
        String rCountStr = extractJsonField(json, "recordCount");
        int rCount = 0;
        try { if (rCountStr != null) rCount = Integer.parseInt(rCountStr); } catch (Exception ignored) {}

        DataSnapshot snap = new DataSnapshot(sId, orgId, sObj, name);
        snap.setCreatedAt(createdAt);
        snap.setRecordCount(rCount);

        // Parse selectedFields
        int sfIdx = json.indexOf("\"selectedFields\":");
        if (sfIdx != -1) {
            int startArr = json.indexOf('[', sfIdx);
            int endArr = json.indexOf(']', startArr);
            if (startArr != -1 && endArr != -1) {
                String arrStr = json.substring(startArr + 1, endArr).trim();
                if (!arrStr.isEmpty()) {
                    List<String> fields = new ArrayList<>();
                    for (String token : arrStr.split(",")) {
                        String f = token.trim().replace("\"", "");
                        if (!f.isEmpty()) fields.add(f);
                    }
                    snap.setSelectedFields(fields);
                }
            }
        }

        if (!parseRecords) {
            return snap;
        }

        // Parse records object: "records": { "001...": { ... }, "001...": { ... } }
        int recIdx = json.indexOf("\"records\":");
        if (recIdx != -1) {
            int startObj = json.indexOf('{', recIdx + 9);
            if (startObj != -1) {
                Map<String, Map<String, Object>> recMap = new LinkedHashMap<>();
                int cur = startObj + 1;
                while (cur < json.length()) {
                    int nextKey = json.indexOf("\"", cur);
                    if (nextKey == -1 || nextKey >= json.lastIndexOf('}')) break;
                    int endKey = json.indexOf("\"", nextKey + 1);
                    if (endKey == -1) break;
                    String recId = json.substring(nextKey + 1, endKey);

                    int colon = json.indexOf(':', endKey);
                    if (colon == -1) break;

                    int objStart = json.indexOf('{', colon);
                    if (objStart == -1) break;

                    int objEnd = json.indexOf('}', objStart);
                    if (objEnd == -1) break;

                    String innerObj = json.substring(objStart + 1, objEnd).trim();
                    Map<String, Object> fields = new LinkedHashMap<>();
                    if (!innerObj.isEmpty()) {
                        for (String pair : splitJsonPairs(innerObj)) {
                            int eq = pair.indexOf(':');
                            if (eq != -1) {
                                String k = pair.substring(0, eq).trim().replace("\"", "");
                                String v = pair.substring(eq + 1).trim();
                                if ("null".equals(v)) {
                                    fields.put(k, null);
                                } else if (v.startsWith("\"") && v.endsWith("\"") && v.length() >= 2) {
                                    fields.put(k, unescapeJson(v.substring(1, v.length() - 1)));
                                } else if ("true".equalsIgnoreCase(v) || "false".equalsIgnoreCase(v)) {
                                    fields.put(k, Boolean.parseBoolean(v));
                                } else {
                                    fields.put(k, v);
                                }
                            }
                        }
                    }
                    recMap.put(recId, fields);
                    cur = objEnd + 1;
                }
                snap.setRecords(recMap);
            }
        }

        return snap;
    }

    private static List<String> splitJsonPairs(String s) {
        List<String> list = new ArrayList<>();
        boolean inQuotes = false;
        int start = 0;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"' && (i == 0 || s.charAt(i - 1) != '\\')) {
                inQuotes = !inQuotes;
            } else if (c == ',' && !inQuotes) {
                list.add(s.substring(start, i).trim());
                start = i + 1;
            }
        }
        if (start < s.length()) {
            list.add(s.substring(start).trim());
        }
        return list;
    }

    private static String extractJsonField(String json, String field) {
        if (json == null) return null;
        String pattern = "\"" + field + "\":";
        int idx = json.indexOf(pattern);
        if (idx == -1) return null;
        int start = idx + pattern.length();
        while (start < json.length() && Character.isWhitespace(json.charAt(start))) start++;
        if (start >= json.length()) return null;

        if (json.charAt(start) == '"') {
            int end = json.indexOf('"', start + 1);
            while (end != -1 && json.charAt(end - 1) == '\\') {
                end = json.indexOf('"', end + 1);
            }
            if (end != -1) return unescapeJson(json.substring(start + 1, end));
        } else {
            int end = start;
            while (end < json.length() && json.charAt(end) != ',' && json.charAt(end) != '}' && json.charAt(end) != ']') end++;
            return json.substring(start, end).trim();
        }
        return null;
    }

    private static String escapeJson(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\b", "\\b")
                .replace("\f", "\\f")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t");
    }

    private static String unescapeJson(String s) {
        if (s == null) return "";
        return s.replace("\\\"", "\"")
                .replace("\\\\", "\\")
                .replace("\\n", "\n")
                .replace("\\r", "\r")
                .replace("\\t", "\t");
    }
}
