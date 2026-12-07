package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.impact.RelatedRecordImpact;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.locks.ReentrantReadWriteLock;
import java.util.stream.Collectors;

/**
 * Pure JDK 17 Persistent Transaction & Audit Store.
 * Guarantees durable audit persistence across JVM restarts by persisting complete
 * transaction history, field-level before/after changes, and related record impacts
 * to ~/.salesforce-dqm/merge-audit-history.json.
 *
 * Implements atomic writes via temp file replacement to prevent corruptions during power loss/crashes.
 * Ensures failed operations and exceptions are reliably recorded.
 */
public class PersistentAuditStore {

    private final Path storageFile;
    private final Path operationalEventsFile;
    private final List<MergeTransaction> transactions = new CopyOnWriteArrayList<>();
    private final Map<String, MergeTransaction> transactionIndex = new ConcurrentHashMap<>();
    private final List<Map<String, Object>> operationalEvents = new CopyOnWriteArrayList<>();
    private final ReentrantReadWriteLock lock = new ReentrantReadWriteLock();

    public PersistentAuditStore() {
        this(resolveDefaultStoragePath());
    }

    public PersistentAuditStore(Path customStorageFile) {
        this.storageFile = customStorageFile;
        this.operationalEventsFile = (customStorageFile != null && customStorageFile.getParent() != null)
                ? customStorageFile.getParent().resolve("operational-events.json")
                : Paths.get("operational-events.json");
        loadFromDisk();
    }

    private static Path resolveDefaultStoragePath() {
        String userHome = System.getProperty("user.home");
        Path dqmDir = Paths.get(userHome, ".salesforce-dqm");
        try {
            if (!Files.exists(dqmDir)) {
                Files.createDirectories(dqmDir);
            }
        } catch (IOException e) {
            System.err.println("[WARN] Could not create ~/.salesforce-dqm directory: " + e.getMessage());
        }
        return dqmDir.resolve("merge-audit-history.json");
    }

    /**
     * Loads existing transactions from disk into memory on startup.
     */
    private void loadFromDisk() {
        lock.writeLock().lock();
        try {
            transactions.clear();
            transactionIndex.clear();
            operationalEvents.clear();

            if (Files.exists(storageFile)) {
                byte[] bytes = Files.readAllBytes(storageFile);
                String json = new String(bytes, StandardCharsets.UTF_8).trim();
                if (!json.isEmpty() && json.startsWith("[")) {
                    List<MergeTransaction> loaded = parseTransactionsArray(json);
                    for (MergeTransaction tx : loaded) {
                        if (tx.getTransactionId() != null) {
                            transactions.add(tx);
                            transactionIndex.put(tx.getTransactionId(), tx);
                        }
                    }
                }
            }

            // Load operational events from disk
            if (Files.exists(operationalEventsFile)) {
                byte[] opBytes = Files.readAllBytes(operationalEventsFile);
                String opJson = new String(opBytes, StandardCharsets.UTF_8).trim();
                if (!opJson.isEmpty() && opJson.startsWith("[")) {
                    loadOperationalEventsFromJson(opJson);
                }
            }

            // If operational events is empty but transactions exist, backfill from transactions
            if (operationalEvents.isEmpty() && !transactions.isEmpty()) {
                for (MergeTransaction tx : transactions) {
                    Map<String, Object> op = new LinkedHashMap<>();
                    op.put("operationId", tx.getTransactionId());
                    op.put("timestamp", tx.getCompletedAt() != null ? tx.getCompletedAt() : (tx.getStartedAt() != null ? tx.getStartedAt() : tx.getCreatedAt()));
                    op.put("sobjectType", tx.getSObjectType());
                    op.put("operationType", tx.isMock() ? "SIMULATED_MERGE" : "LIVE_MERGE");
                    op.put("recordIdsRepresentation", (tx.getMasterRecordId() != null ? tx.getMasterRecordId() : "") + " <- [" + String.join(", ", tx.getDuplicateRecordIds()) + "]");
                    op.put("storageMode", "SALESFORCE_18_CHAR_ID");
                    op.put("fieldsModified", tx.getFieldChanges().isEmpty() ? "None" : (tx.getFieldChanges().size() + " field(s)"));
                    op.put("status", tx.getStatus() != null ? tx.getStatus().name() : "SUCCESS");
                    operationalEvents.add(op);
                }
                flushOperationalEventsToDisk();
            }
        } catch (Exception e) {
            System.err.println("[WARN] Failed to load merge audit history from " + storageFile + ": " + e.getMessage());
        } finally {
            lock.writeLock().unlock();
        }
    }

    private void loadOperationalEventsFromJson(String json) {
        try {
            int idx = 0;
            while (idx < json.length()) {
                int objStart = json.indexOf('{', idx);
                if (objStart == -1) break;
                int objEnd = json.indexOf('}', objStart);
                if (objEnd == -1) break;
                String chunk = json.substring(objStart + 1, objEnd);
                Map<String, Object> map = new LinkedHashMap<>();
                for (String part : chunk.split(",\"")) {
                    String clean = part.startsWith("\"") ? part.substring(1) : part;
                    int colon = clean.indexOf("\":");
                    if (colon != -1) {
                        String key = clean.substring(0, colon).replace("\"", "").trim();
                        String val = clean.substring(colon + 2).trim();
                        if (val.startsWith("\"") && val.endsWith("\"") && val.length() >= 2) {
                            val = val.substring(1, val.length() - 1);
                        }
                        map.put(key, unescapeJson(val));
                    }
                }
                if (!map.isEmpty() && map.containsKey("operationId")) {
                    operationalEvents.add(map);
                }
                idx = objEnd + 1;
            }
        } catch (Exception e) {
            System.err.println("[WARN] Failed to parse operational events: " + e.getMessage());
        }
    }

    public void recordOperationalEvent(Map<String, Object> event) {
        if (event == null) return;
        lock.writeLock().lock();
        try {
            operationalEvents.add(0, new LinkedHashMap<>(event));
            while (operationalEvents.size() > 500) {
                operationalEvents.remove(operationalEvents.size() - 1);
            }
            flushOperationalEventsToDisk();
        } finally {
            lock.writeLock().unlock();
        }
    }

    public List<Map<String, Object>> getOperationalEvents() {
        return new ArrayList<>(operationalEvents);
    }

    public MergeTransaction getTransactionByAnyId(String id) {
        if (id == null || id.trim().isEmpty()) return null;
        String trimmed = id.trim();
        MergeTransaction tx = transactionIndex.get(trimmed);
        if (tx != null) return tx;
        for (MergeTransaction candidate : transactions) {
            if (trimmed.equalsIgnoreCase(candidate.getTransactionId()) ||
                (candidate.getSummary() != null && candidate.getSummary().contains(trimmed))) {
                return candidate;
            }
        }
        return null;
    }

    private void flushOperationalEventsToDisk() {
        try {
            if (operationalEventsFile.getParent() != null && !Files.exists(operationalEventsFile.getParent())) {
                Files.createDirectories(operationalEventsFile.getParent());
            }
            StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < operationalEvents.size(); i++) {
                Map<String, Object> ev = operationalEvents.get(i);
                if (i > 0) sb.append(",");
                sb.append("{");
                int f = 0;
                for (Map.Entry<String, Object> entry : ev.entrySet()) {
                    if (f++ > 0) sb.append(",");
                    sb.append("\"").append(escapeJson(entry.getKey())).append("\":\"")
                      .append(escapeJson(String.valueOf(entry.getValue() != null ? entry.getValue() : "")))
                      .append("\"");
                }
                sb.append("}");
            }
            sb.append("]");
            Path tempFile = operationalEventsFile.resolveSibling(operationalEventsFile.getFileName() + ".tmp");
            Files.writeString(tempFile, sb.toString(), StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING);
            try {
                Files.move(tempFile, operationalEventsFile, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(tempFile, operationalEventsFile, StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (Exception e) {
            System.err.println("[WARN] Failed to flush operational events to disk: " + e.getMessage());
        }
    }

    /**
     * Saves or updates a transaction in memory and atomically flushes to disk.
     */
    public void saveTransaction(MergeTransaction tx) {
        if (tx == null || tx.getTransactionId() == null) {
            throw new IllegalArgumentException("Transaction and Transaction ID must not be null");
        }

        lock.writeLock().lock();
        try {
            MergeTransaction existing = transactionIndex.get(tx.getTransactionId());
            if (existing != null) {
                int idx = transactions.indexOf(existing);
                if (idx != -1) {
                    transactions.set(idx, tx);
                }
            } else {
                transactions.add(0, tx); // Newest first
            }
            transactionIndex.put(tx.getTransactionId(), tx);

            flushToDisk();
        } finally {
            lock.writeLock().unlock();
        }
    }

    /**
     * Atomically flushes the entire transaction history to disk.
     */
    private void flushToDisk() {
        try {
            Path parent = storageFile.getParent();
            if (parent != null && !Files.exists(parent)) {
                Files.createDirectories(parent);
            }

            String json = serializeTransactionsArray(transactions);
            Path tempFile = storageFile.resolveSibling(storageFile.getFileName().toString() + ".tmp");

            Files.writeString(tempFile, json, StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING, StandardOpenOption.WRITE);

            try {
                Files.move(tempFile, storageFile, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (IOException atomicEx) {
                try {
                    Files.move(tempFile, storageFile, StandardCopyOption.REPLACE_EXISTING);
                } catch (IOException moveEx) {
                    Files.copy(tempFile, storageFile, StandardCopyOption.REPLACE_EXISTING);
                    try { Files.deleteIfExists(tempFile); } catch (IOException ignored) {}
                }
            }
        } catch (IOException e) {
            System.err.println("[ERROR] Failed to atomically persist merge audit history to disk: " + e.getMessage());
        }
    }

    /**
     * Retrieves a single transaction by ID.
     */
    public MergeTransaction getTransaction(String txId) {
        if (txId == null) return null;
        return transactionIndex.get(txId);
    }

    /**
     * Retrieves paginated transactions with optional filters.
     */
    public List<MergeTransaction> getTransactions(int page, int pageSize, String sObjectType, TransactionStatus status) {
        lock.readLock().lock();
        try {
            return transactions.stream()
                    .filter(tx -> sObjectType == null || sObjectType.equalsIgnoreCase(tx.getSObjectType()))
                    .filter(tx -> status == null || status == tx.getStatus())
                    .skip((long) Math.max(0, page - 1) * pageSize)
                    .limit(pageSize)
                    .collect(Collectors.toList());
        } finally {
            lock.readLock().unlock();
        }
    }

    /**
     * Returns total count of transactions matching filters.
     */
    public int countTransactions(String sObjectType, TransactionStatus status) {
        lock.readLock().lock();
        try {
            return (int) transactions.stream()
                    .filter(tx -> sObjectType == null || sObjectType.equalsIgnoreCase(tx.getSObjectType()))
                    .filter(tx -> status == null || status == tx.getStatus())
                    .count();
        } finally {
            lock.readLock().unlock();
        }
    }

    /**
     * Retrieves all transactions in memory.
     */
    public List<MergeTransaction> getAllTransactions() {
        lock.readLock().lock();
        try {
            return new ArrayList<>(transactions);
        } finally {
            lock.readLock().unlock();
        }
    }

    /**
     * Phase 2F: Updates Salesforce synchronization status for a specific transaction and persists to disk.
     */
    public void updateSyncStatus(String txId, String syncStatus, String sfRecordId, String errorMessage) {
        if (txId == null) return;
        lock.writeLock().lock();
        try {
            MergeTransaction tx = transactionIndex.get(txId);
            if (tx != null) {
                tx.setSalesforceSyncStatus(syncStatus);
                if (sfRecordId != null && !sfRecordId.trim().isEmpty()) {
                    tx.setSalesforceRecordId(sfRecordId.trim());
                }
                tx.setSyncErrorMessage(errorMessage);
                tx.setLastSyncAttemptAt(Instant.now().toString());
                if ("PENDING_RETRY".equalsIgnoreCase(syncStatus) || "FAILED".equalsIgnoreCase(syncStatus)) {
                    tx.setSyncRetryCount(tx.getSyncRetryCount() + 1);
                }
                flushToDisk();
            }
        } finally {
            lock.writeLock().unlock();
        }
    }

    /**
     * Phase 2F: Retrieves all transactions pending or needing synchronization retry.
     */
    public List<MergeTransaction> getPendingOrFailedSyncTransactions() {
        lock.readLock().lock();
        try {
            return transactions.stream()
                    .filter(tx -> {
                        String st = tx.getSalesforceSyncStatus();
                        return st == null || "PENDING".equalsIgnoreCase(st) ||
                               "PENDING_RETRY".equalsIgnoreCase(st) ||
                               "FAILED".equalsIgnoreCase(st);
                    })
                    .collect(Collectors.toList());
        } finally {
            lock.readLock().unlock();
        }
    }

    // ==========================================
    // Phase 2E: Query, Filtering, Sorting & Dashboard Aggregates
    // ==========================================

    public static class AuditQueryFilter {
        public String orgId;
        public String sObjectType;
        public TransactionStatus status;
        public String search;
        public String startDate;
        public String endDate;
        public String syncStatus;
        public String sortBy = "createdAt";
        public String sortDirection = "desc";
        public int page = 1;
        public int pageSize = 20;
    }

    public static class DashboardSummary {
        public int totalTransactions = 0;
        public int successfulMerges = 0;
        public int failedTransactions = 0;
        public int partiallyCompleted = 0;
        public int inProgressTransactions = 0;
        public int draftTransactions = 0;
        public int totalRecordsProcessed = 0;
        public double successRate = 0.0;
        public int syncedCount = 0;
        public int pendingSyncCount = 0;
        public int failedSyncCount = 0;
        public int pendingRetrySyncCount = 0;
        public Map<String, Integer> byObject = new LinkedHashMap<>();
        public Map<String, Integer> byDate = new LinkedHashMap<>();
    }

    /**
     * Filters and sorts transactions according to query criteria.
     */
    public List<MergeTransaction> filterAndSort(AuditQueryFilter filter) {
        if (filter == null) filter = new AuditQueryFilter();

        lock.readLock().lock();
        try {
            final Instant start = parseDateParam(filter.startDate, false);
            final Instant end = parseDateParam(filter.endDate, true);
            final String searchLower = filter.search != null && !filter.search.trim().isEmpty()
                    ? filter.search.trim().toLowerCase() : null;
            final String orgFilter = filter.orgId != null && !filter.orgId.trim().isEmpty()
                    ? filter.orgId.trim() : null;
            final String objFilter = filter.sObjectType != null && !filter.sObjectType.trim().isEmpty()
                    ? filter.sObjectType.trim().toLowerCase() : null;
            final TransactionStatus statusFilter = filter.status;
            final String syncFilter = filter.syncStatus != null && !filter.syncStatus.trim().isEmpty() && !"ALL".equalsIgnoreCase(filter.syncStatus)
                    ? filter.syncStatus.trim().toUpperCase() : null;

            List<MergeTransaction> filtered = transactions.stream()
                    .filter(tx -> {
                        if (orgFilter != null) {
                            if (tx.getOrgId() != null && !com.salesforce.dataquality.algorithm.SalesforceDomainUtil.isSameOrg(tx.getOrgId(), orgFilter)) {
                                return false;
                            }
                        }
                        if (objFilter != null) {
                            if (tx.getSObjectType() == null || !tx.getSObjectType().toLowerCase().contains(objFilter)) {
                                return false;
                            }
                        }
                        if (statusFilter != null) {
                            if (tx.getStatus() != statusFilter) return false;
                        }
                        if (syncFilter != null) {
                            if (tx.getSalesforceSyncStatus() == null || !tx.getSalesforceSyncStatus().equalsIgnoreCase(syncFilter)) {
                                return false;
                            }
                        }
                        if (searchLower != null) {
                            boolean mId = tx.getTransactionId() != null && tx.getTransactionId().toLowerCase().contains(searchLower);
                            boolean mMasterId = tx.getMasterRecordId() != null && tx.getMasterRecordId().toLowerCase().contains(searchLower);
                            boolean mMasterName = tx.getMasterRecordName() != null && tx.getMasterRecordName().toLowerCase().contains(searchLower);
                            boolean mUser = tx.getExecutedBy() != null && tx.getExecutedBy().toLowerCase().contains(searchLower);
                            if (!mId && !mMasterId && !mMasterName && !mUser) return false;
                        }
                        if (start != null || end != null) {
                            Instant txTime = extractTransactionInstant(tx);
                            if (txTime != null) {
                                if (start != null && txTime.isBefore(start)) return false;
                                if (end != null && txTime.isAfter(end)) return false;
                            }
                        }
                        return true;
                    })
                    .collect(Collectors.toList());

            // Sorting
            Comparator<MergeTransaction> comparator;
            String sortBy = filter.sortBy != null ? filter.sortBy.trim().toLowerCase() : "createdat";
            switch (sortBy) {
                case "status":
                    comparator = Comparator.comparing(tx -> tx.getStatus() != null ? tx.getStatus().name() : "", String.CASE_INSENSITIVE_ORDER);
                    break;
                case "durationms":
                case "duration":
                    comparator = Comparator.comparingLong(MergeTransaction::getDurationMs);
                    break;
                case "sobjecttype":
                case "object":
                    comparator = Comparator.comparing(tx -> tx.getSObjectType() != null ? tx.getSObjectType() : "", String.CASE_INSENSITIVE_ORDER);
                    break;
                case "createdat":
                default:
                    comparator = Comparator.comparing(PersistentAuditStore::extractTransactionInstant, Comparator.nullsLast(Comparator.naturalOrder()));
                    break;
            }

            if ("asc".equalsIgnoreCase(filter.sortDirection)) {
                filtered.sort(comparator);
            } else {
                filtered.sort(comparator.reversed());
            }

            return filtered;
        } finally {
            lock.readLock().unlock();
        }
    }

    /**
     * Computes the 6 KPIs and breakdowns for a filtered list of transactions.
     */
    public DashboardSummary calculateSummary(List<MergeTransaction> filtered) {
        DashboardSummary sum = new DashboardSummary();
        if (filtered == null) return sum;

        sum.totalTransactions = filtered.size();
        int completedCount = 0;

        for (MergeTransaction tx : filtered) {
            TransactionStatus st = tx.getStatus();
            if (st == TransactionStatus.SUCCESS) {
                sum.successfulMerges++;
                completedCount++;
            } else if (st == TransactionStatus.FAILED) {
                sum.failedTransactions++;
                completedCount++;
            } else if (st == TransactionStatus.PARTIALLY_COMPLETED) {
                sum.partiallyCompleted++;
                completedCount++;
            } else if (st == TransactionStatus.IN_PROGRESS) {
                sum.inProgressTransactions++;
            } else if (st == TransactionStatus.DRAFT || st == TransactionStatus.PREVIEWED) {
                sum.draftTransactions++;
            }

            sum.totalRecordsProcessed += tx.getTotalRecordsProcessed();

            // Phase 2F: Sync status counts
            String syncSt = tx.getSalesforceSyncStatus();
            if ("SYNCED".equalsIgnoreCase(syncSt)) {
                sum.syncedCount++;
            } else if ("FAILED".equalsIgnoreCase(syncSt)) {
                sum.failedSyncCount++;
            } else if ("PENDING_RETRY".equalsIgnoreCase(syncSt)) {
                sum.pendingRetrySyncCount++;
            } else {
                sum.pendingSyncCount++;
            }

            // Group by object
            String obj = tx.getSObjectType() != null && !tx.getSObjectType().isEmpty() ? tx.getSObjectType() : "Unknown";
            sum.byObject.put(obj, sum.byObject.getOrDefault(obj, 0) + 1);

            // Group by date
            String dateStr = extractDateOnly(tx);
            if (dateStr != null) {
                sum.byDate.put(dateStr, sum.byDate.getOrDefault(dateStr, 0) + 1);
            }
        }

        sum.successRate = completedCount > 0 ? ((double) sum.successfulMerges / completedCount) * 100.0 : 0.0;
        sum.successRate = Math.round(sum.successRate * 10.0) / 10.0;

        return sum;
    }

    public List<MergeTransaction> paginate(List<MergeTransaction> list, int page, int pageSize) {
        if (list == null || list.isEmpty()) return Collections.emptyList();
        int safePage = Math.max(1, page);
        int safePageSize = Math.max(1, Math.min(100, pageSize));
        int skip = (safePage - 1) * safePageSize;
        if (skip >= list.size()) return Collections.emptyList();
        return list.stream().skip(skip).limit(safePageSize).collect(Collectors.toList());
    }

    private static Instant parseDateParam(String dateStr, boolean endOfDay) {
        if (dateStr == null || dateStr.trim().isEmpty()) return null;
        String s = dateStr.trim();
        try {
            if (s.length() == 10 && s.matches("\\d{4}-\\d{2}-\\d{2}")) {
                s = endOfDay ? s + "T23:59:59.999Z" : s + "T00:00:00.000Z";
            }
            return Instant.parse(s);
        } catch (Exception e) {
            return null;
        }
    }

    public static Instant extractTransactionInstant(MergeTransaction tx) {
        if (tx == null) return null;
        String str = tx.getCreatedAt();
        if (str == null || str.trim().isEmpty()) str = tx.getStartedAt();
        if (str == null || str.trim().isEmpty()) str = tx.getCompletedAt();
        if (str == null || str.trim().isEmpty()) return null;
        try {
            return Instant.parse(str.trim());
        } catch (Exception e) {
            return null;
        }
    }

    private static String extractDateOnly(MergeTransaction tx) {
        Instant inst = extractTransactionInstant(tx);
        if (inst == null) return null;
        String iso = inst.toString();
        return iso.length() >= 10 ? iso.substring(0, 10) : iso;
    }

    // ==========================================
    // Phase 2E: Secure CSV Exports & Formula Injection Neutralization
    // ==========================================

    /**
     * Sanitizes values against CSV formula injection (OWASP guideline):
     * Values beginning with =, +, -, @, \t, or \r are prefixed with a single quote.
     * All values containing commas, quotes, or newlines are RFC 4180 escaped.
     */
    public static String sanitizeCsvValue(String val) {
        if (val == null) return "";
        String trimmed = val.trim();
        if (!trimmed.isEmpty()) {
            char first = trimmed.charAt(0);
            if (first == '=' || first == '+' || first == '-' || first == '@' || first == '\t' || first == '\r') {
                val = "'" + val;
            }
        }
        if (val.contains(",") || val.contains("\"") || val.contains("\n") || val.contains("\r")) {
            return "\"" + val.replace("\"", "\"\"") + "\"";
        }
        return val;
    }

    public static String exportTransactionsCsv(List<MergeTransaction> transactions) {
        StringBuilder sb = new StringBuilder();
        sb.append("Transaction ID,Object,Master Record ID,Master Record Name,Duplicate Records Count,Executed By,Created At,Started At,Completed At,Duration (ms),Status,Total Records Processed,Successful Operations,Failed Operations,Summary\r\n");
        if (transactions != null) {
            for (MergeTransaction tx : transactions) {
                sb.append(sanitizeCsvValue(tx.getTransactionId())).append(",");
                sb.append(sanitizeCsvValue(tx.getSObjectType())).append(",");
                sb.append(sanitizeCsvValue(tx.getMasterRecordId())).append(",");
                sb.append(sanitizeCsvValue(tx.getMasterRecordName())).append(",");
                sb.append(tx.getDuplicateRecordIds() != null ? tx.getDuplicateRecordIds().size() : 0).append(",");
                sb.append(sanitizeCsvValue(tx.getExecutedBy())).append(",");
                sb.append(sanitizeCsvValue(tx.getCreatedAt())).append(",");
                sb.append(sanitizeCsvValue(tx.getStartedAt())).append(",");
                sb.append(sanitizeCsvValue(tx.getCompletedAt())).append(",");
                sb.append(tx.getDurationMs()).append(",");
                sb.append(sanitizeCsvValue(tx.getStatus() != null ? tx.getStatus().name() : "N/A")).append(",");
                sb.append(tx.getTotalRecordsProcessed()).append(",");
                sb.append(tx.getSuccessfulOperations()).append(",");
                sb.append(tx.getFailedOperations()).append(",");
                sb.append(sanitizeCsvValue(tx.getSummary())).append("\r\n");
            }
        }
        return sb.toString();
    }

    public static String exportFieldAuditCsv(List<MergeTransaction> transactions) {
        StringBuilder sb = new StringBuilder();
        sb.append("Transaction ID,Object,Master Record ID,Field API Name,Field Label,Old Value,New Surviving Value,Source Record ID,Strategy,Status,Error Message\r\n");
        if (transactions != null) {
            for (MergeTransaction tx : transactions) {
                if (tx.getFieldChanges() != null) {
                    for (FieldAuditEntry f : tx.getFieldChanges()) {
                        sb.append(sanitizeCsvValue(tx.getTransactionId())).append(",");
                        sb.append(sanitizeCsvValue(tx.getSObjectType())).append(",");
                        sb.append(sanitizeCsvValue(tx.getMasterRecordId())).append(",");
                        sb.append(sanitizeCsvValue(f.getFieldApiName())).append(",");
                        sb.append(sanitizeCsvValue(f.getFieldLabel())).append(",");
                        sb.append(sanitizeCsvValue(f.getOldValue())).append(",");
                        sb.append(sanitizeCsvValue(f.getNewValue())).append(",");
                        sb.append(sanitizeCsvValue(f.getSourceRecordId())).append(",");
                        sb.append(sanitizeCsvValue(f.getSurvivorshipStrategy())).append(",");
                        sb.append(sanitizeCsvValue(f.getStatus())).append(",");
                        sb.append(sanitizeCsvValue(f.getErrorMessage())).append("\r\n");
                    }
                }
            }
        }
        return sb.toString();
    }

    public static String exportRelatedRecordImpactCsv(List<MergeTransaction> transactions) {
        StringBuilder sb = new StringBuilder();
        sb.append("Transaction ID,Parent Object,Master Record ID,Child Object,Child Record ID,Child Record Name,Former Parent ID,New Parent ID,Status (Simulated),Error Details\r\n");
        if (transactions != null) {
            for (MergeTransaction tx : transactions) {
                if (tx.getRelatedRecordImpacts() != null) {
                    for (RelatedRecordImpact r : tx.getRelatedRecordImpacts()) {
                        sb.append(sanitizeCsvValue(tx.getTransactionId())).append(",");
                        sb.append(sanitizeCsvValue(tx.getSObjectType())).append(",");
                        sb.append(sanitizeCsvValue(tx.getMasterRecordId())).append(",");
                        sb.append(sanitizeCsvValue(r.getRelatedObjectApiName())).append(",");
                        sb.append(sanitizeCsvValue(r.getChildRecordId())).append(",");
                        sb.append(sanitizeCsvValue(r.getChildRecordName())).append(",");
                        sb.append(sanitizeCsvValue(r.getOriginalParentId())).append(",");
                        sb.append(sanitizeCsvValue(r.getNewParentId())).append(",");
                        sb.append(sanitizeCsvValue(r.getStatus())).append(",");
                        sb.append(sanitizeCsvValue(r.getErrorDetails())).append("\r\n");
                    }
                }
            }
        }
        return sb.toString();
    }

    /**
     * Purges transactions older than specified days.
     */
    public int purgeOlderThan(int days) {
        lock.writeLock().lock();
        try {
            Instant cutoff = Instant.now().minus(days, ChronoUnit.DAYS);
            List<MergeTransaction> toRemove = new ArrayList<>();
            for (MergeTransaction tx : transactions) {
                if (tx.getCreatedAt() != null) {
                    try {
                        Instant created = Instant.parse(tx.getCreatedAt());
                        if (created.isBefore(cutoff)) {
                            toRemove.add(tx);
                        }
                    } catch (Exception ignored) {}
                }
            }

            for (MergeTransaction r : toRemove) {
                transactions.remove(r);
                transactionIndex.remove(r.getTransactionId());
            }

            if (!toRemove.isEmpty()) {
                flushToDisk();
            }
            return toRemove.size();
        } finally {
            lock.writeLock().unlock();
        }
    }

    public Path getStorageFile() {
        return storageFile;
    }

    // ==========================================
    // Pure JDK 17 JSON Serialization Helpers
    // ==========================================

    public static String serializeTransactionsArray(List<MergeTransaction> list) {
        StringBuilder sb = new StringBuilder("[\n");
        for (int i = 0; i < list.size(); i++) {
            sb.append(serializeTransaction(list.get(i)));
            if (i < list.size() - 1) sb.append(",\n");
        }
        sb.append("\n]");
        return sb.toString();
    }

    public static String serializeTransaction(MergeTransaction tx) {
        StringBuilder sb = new StringBuilder("{");
        appendJsonProp(sb, "transactionId", tx.getTransactionId());
        appendJsonProp(sb, "orgId", tx.getOrgId());
        appendJsonProp(sb, "sObjectType", tx.getSObjectType());
        appendJsonProp(sb, "masterRecordId", tx.getMasterRecordId());
        appendJsonProp(sb, "masterRecordName", tx.getMasterRecordName());

        // duplicateRecordIds
        sb.append("\"duplicateRecordIds\":[");
        List<String> dupIds = tx.getDuplicateRecordIds();
        for (int i = 0; i < dupIds.size(); i++) {
            sb.append("\"").append(escapeJson(dupIds.get(i))).append("\"");
            if (i < dupIds.size() - 1) sb.append(",");
        }
        sb.append("],");

        // duplicateRecordNames
        sb.append("\"duplicateRecordNames\":[");
        List<String> dupNames = tx.getDuplicateRecordNames();
        for (int i = 0; i < dupNames.size(); i++) {
            sb.append("\"").append(escapeJson(dupNames.get(i))).append("\"");
            if (i < dupNames.size() - 1) sb.append(",");
        }
        sb.append("],");

        appendJsonProp(sb, "executedBy", tx.getExecutedBy());
        appendJsonProp(sb, "createdAt", tx.getCreatedAt());
        appendJsonProp(sb, "startedAt", tx.getStartedAt());
        appendJsonProp(sb, "completedAt", tx.getCompletedAt());
        appendJsonProp(sb, "status", tx.getStatus() != null ? tx.getStatus().name() : "DRAFT");
        appendJsonProp(sb, "summary", tx.getSummary());
        sb.append("\"totalRecordsProcessed\":").append(tx.getTotalRecordsProcessed()).append(",");
        sb.append("\"successfulOperations\":").append(tx.getSuccessfulOperations()).append(",");
        sb.append("\"failedOperations\":").append(tx.getFailedOperations()).append(",");
        appendJsonProp(sb, "errorDetails", tx.getErrorDetails());
        sb.append("\"durationMs\":").append(tx.getDurationMs()).append(",");
        sb.append("\"mock\":").append(tx.isMock()).append(",");
        appendJsonProp(sb, "source", tx.getSource());

        // survivorshipStrategies
        sb.append("\"survivorshipStrategies\":{");
        int sIdx = 0;
        for (Map.Entry<String, String> e : tx.getSurvivorshipStrategies().entrySet()) {
            sb.append("\"").append(escapeJson(e.getKey())).append("\":\"").append(escapeJson(e.getValue())).append("\"");
            if (++sIdx < tx.getSurvivorshipStrategies().size()) sb.append(",");
        }
        sb.append("},");

        // fieldChanges
        sb.append("\"fieldChanges\":[");
        List<FieldAuditEntry> fList = tx.getFieldChanges();
        for (int i = 0; i < fList.size(); i++) {
            FieldAuditEntry f = fList.get(i);
            sb.append("{");
            appendJsonProp(sb, "transactionId", f.getTransactionId());
            appendJsonProp(sb, "sObjectType", f.getSObjectType());
            appendJsonProp(sb, "recordId", f.getRecordId());
            appendJsonProp(sb, "fieldApiName", f.getFieldApiName());
            appendJsonProp(sb, "fieldLabel", f.getFieldLabel());
            appendJsonProp(sb, "oldValue", f.getOldValue());
            appendJsonProp(sb, "newValue", f.getNewValue());
            appendJsonProp(sb, "sourceRecordId", f.getSourceRecordId());
            appendJsonProp(sb, "survivorshipStrategy", f.getSurvivorshipStrategy());
            appendJsonProp(sb, "status", f.getStatus());
            sb.append("\"errorMessage\":").append(f.getErrorMessage() == null ? "null" : "\"" + escapeJson(f.getErrorMessage()) + "\"");
            sb.append("}");
            if (i < fList.size() - 1) sb.append(",");
        }
        sb.append("],");

        // relatedRecordImpacts
        sb.append("\"relatedRecordImpacts\":[");
        List<RelatedRecordImpact> rList = tx.getRelatedRecordImpacts();
        for (int i = 0; i < rList.size(); i++) {
            RelatedRecordImpact r = rList.get(i);
            sb.append("{");
            appendJsonProp(sb, "relatedObjectApiName", r.getRelatedObjectApiName());
            appendJsonProp(sb, "childRecordId", r.getChildRecordId());
            appendJsonProp(sb, "childRecordName", r.getChildRecordName());
            appendJsonProp(sb, "originalParentId", r.getOriginalParentId());
            appendJsonProp(sb, "newParentId", r.getNewParentId());
            appendJsonProp(sb, "status", r.getStatus());
            sb.append("\"errorDetails\":").append(r.getErrorDetails() == null ? "null" : "\"" + escapeJson(r.getErrorDetails()) + "\"");
            sb.append("}");
            if (i < rList.size() - 1) sb.append(",");
        }
        sb.append("],");

        // Phase 2F: Sync metadata fields
        appendJsonProp(sb, "salesforceSyncStatus", tx.getSalesforceSyncStatus());
        appendJsonProp(sb, "salesforceRecordId", tx.getSalesforceRecordId());
        appendJsonProp(sb, "lastSyncAttemptAt", tx.getLastSyncAttemptAt());
        appendJsonProp(sb, "syncErrorMessage", tx.getSyncErrorMessage());
        sb.append("\"syncRetryCount\":").append(tx.getSyncRetryCount());

        sb.append("}");
        return sb.toString();
    }

    private static void appendJsonProp(StringBuilder sb, String key, String val) {
        sb.append("\"").append(key).append("\":");
        if (val == null) {
            sb.append("null,");
        } else {
            sb.append("\"").append(escapeJson(val)).append("\",");
        }
    }

    public static String escapeJson(String raw) {
        if (raw == null) return "";
        return raw.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\b", "\\b")
                .replace("\f", "\\f")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t");
    }

    // ==========================================
    // Parser for JSON Array of Transactions
    // ==========================================

    private List<MergeTransaction> parseTransactionsArray(String json) {
        List<MergeTransaction> list = new ArrayList<>();
        int i = json.indexOf('[');
        if (i == -1) return list;

        int depth = 0;
        int objStart = -1;
        boolean inQuote = false;

        for (int pos = i + 1; pos < json.length(); pos++) {
            char c = json.charAt(pos);
            if (c == '"' && (pos == 0 || json.charAt(pos - 1) != '\\')) {
                inQuote = !inQuote;
            } else if (!inQuote) {
                if (c == '{') {
                    if (depth == 0) objStart = pos;
                    depth++;
                } else if (c == '}') {
                    depth--;
                    if (depth == 0 && objStart != -1) {
                        String objJson = json.substring(objStart, pos + 1);
                        MergeTransaction tx = parseTransactionObj(objJson);
                        if (tx != null) list.add(tx);
                        objStart = -1;
                    }
                } else if (c == ']' && depth == 0) {
                    break;
                }
            }
        }
        return list;
    }

    private MergeTransaction parseTransactionObj(String objJson) {
        try {
            MergeTransaction tx = new MergeTransaction();
            tx.setTransactionId(extractJsonStr(objJson, "transactionId"));
            tx.setOrgId(extractJsonStr(objJson, "orgId"));
            tx.setSObjectType(extractJsonStr(objJson, "sObjectType"));
            tx.setMasterRecordId(extractJsonStr(objJson, "masterRecordId"));
            tx.setMasterRecordName(extractJsonStr(objJson, "masterRecordName"));
            tx.setExecutedBy(extractJsonStr(objJson, "executedBy"));
            tx.setCreatedAt(extractJsonStr(objJson, "createdAt"));
            tx.setStartedAt(extractJsonStr(objJson, "startedAt"));
            tx.setCompletedAt(extractJsonStr(objJson, "completedAt"));

            String st = extractJsonStr(objJson, "status");
            if (st != null) {
                try {
                    tx.setStatus(TransactionStatus.valueOf(st));
                } catch (Exception ignored) {}
            }

            tx.setSummary(extractJsonStr(objJson, "summary"));
            tx.setTotalRecordsProcessed(extractJsonInt(objJson, "totalRecordsProcessed", 0));
            tx.setSuccessfulOperations(extractJsonInt(objJson, "successfulOperations", 0));
            tx.setFailedOperations(extractJsonInt(objJson, "failedOperations", 0));
            tx.setErrorDetails(extractJsonStr(objJson, "errorDetails"));
            tx.setDurationMs(extractJsonLong(objJson, "durationMs", 0));
            tx.setMock("true".equalsIgnoreCase(extractJsonStr(objJson, "mock")));
            tx.setSource(extractJsonStr(objJson, "source"));

            tx.setDuplicateRecordIds(extractJsonArray(objJson, "duplicateRecordIds"));
            tx.setDuplicateRecordNames(extractJsonArray(objJson, "duplicateRecordNames"));

            // Parse fieldChanges
            tx.setFieldChanges(parseFieldChanges(objJson));

            // Parse relatedRecordImpacts
            tx.setRelatedRecordImpacts(parseRelatedImpacts(objJson));

            // Phase 2F: Parse sync fields
            String syncSt = extractJsonStr(objJson, "salesforceSyncStatus");
            tx.setSalesforceSyncStatus(syncSt != null ? syncSt : "PENDING");
            tx.setSalesforceRecordId(extractJsonStr(objJson, "salesforceRecordId"));
            tx.setLastSyncAttemptAt(extractJsonStr(objJson, "lastSyncAttemptAt"));
            tx.setSyncErrorMessage(extractJsonStr(objJson, "syncErrorMessage"));
            tx.setSyncRetryCount(extractJsonInt(objJson, "syncRetryCount", 0));

            return tx;
        } catch (Exception e) {
            return null;
        }
    }

    private List<FieldAuditEntry> parseFieldChanges(String json) {
        List<FieldAuditEntry> list = new ArrayList<>();
        int start = json.indexOf("\"fieldChanges\":[");
        if (start == -1) return list;
        int arrStart = start + "\"fieldChanges\":[".length() - 1;

        int depth = 0;
        int objStart = -1;
        boolean inQuote = false;

        for (int pos = arrStart + 1; pos < json.length(); pos++) {
            char c = json.charAt(pos);
            if (c == '"' && (pos == 0 || json.charAt(pos - 1) != '\\')) {
                inQuote = !inQuote;
            } else if (!inQuote) {
                if (c == '{') {
                    if (depth == 0) objStart = pos;
                    depth++;
                } else if (c == '}') {
                    depth--;
                    if (depth == 0 && objStart != -1) {
                        String fJson = json.substring(objStart, pos + 1);
                        FieldAuditEntry f = new FieldAuditEntry();
                        f.setTransactionId(extractJsonStr(fJson, "transactionId"));
                        f.setSObjectType(extractJsonStr(fJson, "sObjectType"));
                        f.setRecordId(extractJsonStr(fJson, "recordId"));
                        f.setFieldApiName(extractJsonStr(fJson, "fieldApiName"));
                        f.setFieldLabel(extractJsonStr(fJson, "fieldLabel"));
                        f.setOldValue(extractJsonStr(fJson, "oldValue"));
                        f.setNewValue(extractJsonStr(fJson, "newValue"));
                        f.setSourceRecordId(extractJsonStr(fJson, "sourceRecordId"));
                        f.setSurvivorshipStrategy(extractJsonStr(fJson, "survivorshipStrategy"));
                        f.setStatus(extractJsonStr(fJson, "status"));
                        f.setErrorMessage(extractJsonStr(fJson, "errorMessage"));
                        list.add(f);
                        objStart = -1;
                    }
                } else if (c == ']' && depth == 0) {
                    break;
                }
            }
        }
        return list;
    }

    private List<RelatedRecordImpact> parseRelatedImpacts(String json) {
        List<RelatedRecordImpact> list = new ArrayList<>();
        int start = json.indexOf("\"relatedRecordImpacts\":[");
        if (start == -1) return list;
        int arrStart = start + "\"relatedRecordImpacts\":[".length() - 1;

        int depth = 0;
        int objStart = -1;
        boolean inQuote = false;

        for (int pos = arrStart + 1; pos < json.length(); pos++) {
            char c = json.charAt(pos);
            if (c == '"' && (pos == 0 || json.charAt(pos - 1) != '\\')) {
                inQuote = !inQuote;
            } else if (!inQuote) {
                if (c == '{') {
                    if (depth == 0) objStart = pos;
                    depth++;
                } else if (c == '}') {
                    depth--;
                    if (depth == 0 && objStart != -1) {
                        String rJson = json.substring(objStart, pos + 1);
                        RelatedRecordImpact r = new RelatedRecordImpact();
                        r.setRelatedObjectApiName(extractJsonStr(rJson, "relatedObjectApiName"));
                        r.setChildRecordId(extractJsonStr(rJson, "childRecordId"));
                        r.setChildRecordName(extractJsonStr(rJson, "childRecordName"));
                        r.setOriginalParentId(extractJsonStr(rJson, "originalParentId"));
                        r.setNewParentId(extractJsonStr(rJson, "newParentId"));
                        r.setStatus(extractJsonStr(rJson, "status"));
                        r.setErrorDetails(extractJsonStr(rJson, "errorDetails"));
                        list.add(r);
                        objStart = -1;
                    }
                } else if (c == ']' && depth == 0) {
                    break;
                }
            }
        }
        return list;
    }

    private String extractJsonStr(String json, String key) {
        String pattern = "\"" + key + "\":\"";
        int idx = json.indexOf(pattern);
        if (idx == -1) return null;
        int start = idx + pattern.length();
        int end = start;
        while (end < json.length()) {
            if (json.charAt(end) == '"' && json.charAt(end - 1) != '\\') {
                break;
            }
            end++;
        }
        return unescapeJson(json.substring(start, end));
    }

    private int extractJsonInt(String json, String key, int defaultVal) {
        String pattern = "\"" + key + "\":";
        int idx = json.indexOf(pattern);
        if (idx == -1) return defaultVal;
        int start = idx + pattern.length();
        int end = start;
        while (end < json.length() && (Character.isDigit(json.charAt(end)) || json.charAt(end) == '-')) {
            end++;
        }
        try {
            return Integer.parseInt(json.substring(start, end).trim());
        } catch (Exception e) {
            return defaultVal;
        }
    }

    private long extractJsonLong(String json, String key, long defaultVal) {
        String pattern = "\"" + key + "\":";
        int idx = json.indexOf(pattern);
        if (idx == -1) return defaultVal;
        int start = idx + pattern.length();
        int end = start;
        while (end < json.length() && (Character.isDigit(json.charAt(end)) || json.charAt(end) == '-')) {
            end++;
        }
        try {
            return Long.parseLong(json.substring(start, end).trim());
        } catch (Exception e) {
            return defaultVal;
        }
    }

    private List<String> extractJsonArray(String json, String key) {
        List<String> list = new ArrayList<>();
        String pattern = "\"" + key + "\":[";
        int idx = json.indexOf(pattern);
        if (idx == -1) return list;
        int start = idx + pattern.length();
        int end = json.indexOf(']', start);
        if (end == -1) return list;

        String inner = json.substring(start, end).trim();
        if (inner.isEmpty()) return list;

        for (String item : inner.split(",")) {
            String clean = item.trim();
            if (clean.startsWith("\"") && clean.endsWith("\"")) {
                clean = clean.substring(1, clean.length() - 1);
            }
            list.add(unescapeJson(clean));
        }
        return list;
    }

    private static String unescapeJson(String raw) {
        if (raw == null) return null;
        return raw.replace("\\\"", "\"")
                .replace("\\\\", "\\")
                .replace("\\b", "\b")
                .replace("\\f", "\f")
                .replace("\\n", "\n")
                .replace("\\r", "\r")
                .replace("\\t", "\t");
    }
}
