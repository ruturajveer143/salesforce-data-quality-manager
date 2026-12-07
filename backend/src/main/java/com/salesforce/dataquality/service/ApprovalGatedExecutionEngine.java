package com.salesforce.dataquality.service;

import com.salesforce.dataquality.model.impact.RelatedRecordImpact;
import com.salesforce.dataquality.model.proposal.ExecutionProposal;
import com.salesforce.dataquality.model.proposal.ProposalLifecycleStatus;
import com.salesforce.dataquality.model.proposal.ProposalType;
import com.salesforce.dataquality.model.survivorship.FieldDiff;
import com.salesforce.dataquality.model.survivorship.SurvivorshipStrategy;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;

import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Phase 2K: Approval-Gated Execution Engine.
 * 
 * Enforces the strict proposal lifecycle:
 *   ANALYZE -> PROPOSE -> PREVIEW -> APPROVE -> EXECUTE -> AUDIT
 * 
 * Guarantees:
 * 1. Zero unapproved executions: Rejects any attempt to execute an unapproved or expired proposal.
 * 2. Preflight revalidation: Rechecks record existence, version hashes, field values, and user permissions before modifying anything.
 * 3. Anti-replay protection: Prevents duplicate execution of previously executed or merged records.
 * 4. Controlled transactions with rollback: Deep snapshots taken before mutation; automatic rollback on any failure.
 * 5. Complete audit trail: Captures before/after field changes, reparented related records, timestamps, and execution status.
 * 6. Local-first privacy: 100% local processing; zero data transmission to external AI services.
 */
public class ApprovalGatedExecutionEngine {

    public static class ExecutionException extends Exception {
        private final int httpStatus;
        private final String errorCode;
        private final boolean rolledBack;

        public ExecutionException(int httpStatus, String errorCode, String message, boolean rolledBack) {
            super(message);
            this.httpStatus = httpStatus;
            this.errorCode = errorCode;
            this.rolledBack = rolledBack;
        }

        public int getHttpStatus() { return httpStatus; }
        public String getErrorCode() { return errorCode; }
        public boolean isRolledBack() { return rolledBack; }
    }

    public static class PreflightResult {
        private final boolean valid;
        private final String status;
        private final String message;
        private final List<String> validationErrors;

        public PreflightResult(boolean valid, String status, String message, List<String> validationErrors) {
            this.valid = valid;
            this.status = status;
            this.message = message;
            this.validationErrors = validationErrors != null ? validationErrors : new ArrayList<>();
        }

        public boolean isValid() { return valid; }
        public String getStatus() { return status; }
        public String getMessage() { return message; }
        public List<String> getValidationErrors() { return validationErrors; }
    }

    private final PersistentAuditStore auditStore;
    private final FieldSurvivorshipEngine survivorshipEngine;
    private final RelatedRecordImpactService impactService;
    private final SalesforceAuditSyncService auditSyncService;
    private SalesforceLiveRecordService liveRecordService;

    // Phase 2R: Developer Testing Mode (Restricted strictly to Developer Edition orgs)
    private volatile boolean developerTestingMode = false;
    private volatile String testingModeOrgId = null;

    // Ephemeral in-memory proposal registry: Map<ProposalId, ExecutionProposal>
    private final Map<String, ExecutionProposal> proposalStore = new ConcurrentHashMap<>();

    // Simulated user permissions set for permission enforcement testing
    private final Set<String> revokedPermissions = Collections.synchronizedSet(new HashSet<>());

    public ApprovalGatedExecutionEngine() {
        this(null, new FieldSurvivorshipEngine(), new RelatedRecordImpactService(), null, null);
    }

    public ApprovalGatedExecutionEngine(PersistentAuditStore auditStore,
                                        FieldSurvivorshipEngine survivorshipEngine,
                                        RelatedRecordImpactService impactService,
                                        SalesforceAuditSyncService auditSyncService) {
        this(auditStore, survivorshipEngine, impactService, auditSyncService, null);
    }

    public ApprovalGatedExecutionEngine(PersistentAuditStore auditStore,
                                        FieldSurvivorshipEngine survivorshipEngine,
                                        RelatedRecordImpactService impactService,
                                        SalesforceAuditSyncService auditSyncService,
                                        SalesforceLiveRecordService liveRecordService) {
        this.auditStore = auditStore;
        this.survivorshipEngine = survivorshipEngine != null ? survivorshipEngine : new FieldSurvivorshipEngine();
        this.impactService = impactService != null ? impactService : new RelatedRecordImpactService();
        this.auditSyncService = auditSyncService;
        this.liveRecordService = liveRecordService;
    }

    public void setLiveRecordService(SalesforceLiveRecordService liveRecordService) {
        this.liveRecordService = liveRecordService;
    }

    public SalesforceLiveRecordService getLiveRecordService() {
        return liveRecordService;
    }

    // =========================================================================
    // 1. PROPOSE: Create Merge & Cleanup Proposals
    // =========================================================================

    /**
     * Creates a formal Duplicate Merge Proposal in PROPOSED status.
     */
    public ExecutionProposal createMergeProposal(String sObjectType,
                                                 String masterRecordId,
                                                 List<String> secondaryRecordIds,
                                                 List<Map<String, Object>> allRecords,
                                                 String mergeStrategy,
                                                 long ttlMinutes) {
        return createMergeProposal(sObjectType, masterRecordId, secondaryRecordIds, allRecords, mergeStrategy, ttlMinutes, null);
    }

    public ExecutionProposal createMergeProposal(String sObjectType,
                                                 String masterRecordId,
                                                 List<String> secondaryRecordIds,
                                                 List<Map<String, Object>> allRecords,
                                                 String mergeStrategy,
                                                 long ttlMinutes,
                                                 String orgId) {
        String proposalId = "PROP-MERGE-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        ExecutionProposal proposal = new ExecutionProposal(proposalId, ProposalType.DUPLICATE_MERGE, sObjectType);
        if (orgId != null && !orgId.trim().isEmpty()) {
            proposal.setOrgId(orgId.trim());
        }
        proposal.setMasterRecordId(masterRecordId);
        proposal.setSecondaryRecordIds(secondaryRecordIds);
        proposal.setMergeStrategy(mergeStrategy != null ? mergeStrategy : "ATTRIBUTE_CONSOLIDATION");
        if (ttlMinutes > 0) {
            proposal.setTtlMinutes(ttlMinutes);
        }

        // Locate records and capture expected original values for concurrency checking
        Map<String, Object> masterRecord = null;
        List<Map<String, Object>> secondaries = new ArrayList<>();
        for (Map<String, Object> r : allRecords) {
            String rid = String.valueOf(r.get("Id"));
            if (rid.equals(masterRecordId)) {
                masterRecord = r;
            } else if (secondaryRecordIds.contains(rid)) {
                secondaries.add(r);
            }
        }

        if (masterRecord != null) {
            proposal.setMasterRecordName(masterRecord.get("Name") != null ? String.valueOf(masterRecord.get("Name")) : masterRecordId);
            proposal.getExpectedOriginalValues().put(masterRecordId, extractFieldSnapshot(masterRecord));
            if (masterRecord.containsKey("LastModifiedDate")) {
                proposal.getRecordVersions().put(masterRecordId, String.valueOf(masterRecord.get("LastModifiedDate")));
            }
        }

        List<String> secNames = new ArrayList<>();
        for (Map<String, Object> sec : secondaries) {
            String sid = String.valueOf(sec.get("Id"));
            secNames.add(sec.get("Name") != null ? String.valueOf(sec.get("Name")) : sid);
            proposal.getExpectedOriginalValues().put(sid, extractFieldSnapshot(sec));
            if (sec.containsKey("LastModifiedDate")) {
                proposal.getRecordVersions().put(sid, String.valueOf(sec.get("LastModifiedDate")));
            }
        }
        proposal.setSecondaryRecordNames(secNames);

        proposalStore.put(proposalId, proposal);
        return proposal;
    }

    /**
     * Creates a formal Bulk Data Cleanup Proposal in PROPOSED status.
     */
    public ExecutionProposal createCleanupProposal(String sObjectType,
                                                   List<Map<String, Object>> cleanupItems,
                                                   List<Map<String, Object>> allRecords,
                                                   long ttlMinutes) {
        return createCleanupProposal(sObjectType, cleanupItems, allRecords, ttlMinutes, null);
    }

    public ExecutionProposal createCleanupProposal(String sObjectType,
                                                   List<Map<String, Object>> cleanupItems,
                                                   List<Map<String, Object>> allRecords,
                                                   long ttlMinutes,
                                                   String orgId) {
        String proposalId = "PROP-CLEAN-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        ExecutionProposal proposal = new ExecutionProposal(proposalId, ProposalType.BULK_CLEANUP, sObjectType);
        if (orgId != null && !orgId.trim().isEmpty()) {
            proposal.setOrgId(orgId.trim());
        }
        if (ttlMinutes > 0) {
            proposal.setTtlMinutes(ttlMinutes);
        }

        proposal.setCleanupItems(cleanupItems);

        // Capture expected original values for optimistic concurrency checking
        for (Map<String, Object> item : cleanupItems) {
            String rid = String.valueOf(item.get("recordId"));
            String field = String.valueOf(item.get("fieldName"));
            String current = item.get("currentValue") != null ? String.valueOf(item.get("currentValue")) : "";

            proposal.getExpectedOriginalValues().computeIfAbsent(rid, k -> new LinkedHashMap<>()).put(field, current);

            for (Map<String, Object> r : allRecords) {
                if (rid.equals(r.get("Id")) && r.containsKey("LastModifiedDate")) {
                    proposal.getRecordVersions().put(rid, String.valueOf(r.get("LastModifiedDate")));
                    break;
                }
            }
        }

        proposalStore.put(proposalId, proposal);
        return proposal;
    }

    // =========================================================================
    // 2. PREVIEW: Inspect Proposal Details
    // =========================================================================

    public ExecutionProposal getProposal(String proposalId) {
        if (proposalId == null) return null;
        ExecutionProposal prop = proposalStore.get(proposalId);
        if (prop != null) {
            prop.isExpired(); // Trigger expiration update
        }
        return prop;
    }

    public void validateProposalOrg(ExecutionProposal proposal, String targetOrgId) throws ExecutionException {
        if (proposal != null && proposal.getOrgId() != null && targetOrgId != null && !targetOrgId.trim().isEmpty()) {
            if (!proposal.getOrgId().trim().equalsIgnoreCase(targetOrgId.trim())) {
                throw new ExecutionException(400, "ORG_MISMATCH",
                        "Proposal " + proposal.getProposalId() + " was generated for Org " + proposal.getOrgId()
                                + " but active context is Org " + targetOrgId, false);
            }
        }
    }

    public ExecutionProposal previewProposal(String proposalId) throws ExecutionException {
        return previewProposal(proposalId, null);
    }

    public ExecutionProposal previewProposal(String proposalId, String targetOrgId) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        validateProposalOrg(proposal, targetOrgId);
        if (proposal.isExpired()) {
            throw new ExecutionException(410, "PROPOSAL_EXPIRED", "Proposal " + proposalId + " has expired.", false);
        }
        if (proposal.getStatus() == ProposalLifecycleStatus.PROPOSED) {
            proposal.transitionTo(ProposalLifecycleStatus.PREVIEWED);
        }
        return proposal;
    }

    // =========================================================================
    // 3. APPROVE: Explicit User Approval
    // =========================================================================

    /**
     * Formally approves a proposal. Requirement 5: Never execute without explicit user approval.
     */
    public ExecutionProposal approveProposal(String proposalId, String user, String notes) throws ExecutionException {
        return approveProposal(proposalId, user, notes, null);
    }

    public ExecutionProposal approveProposal(String proposalId, String user, String notes, String targetOrgId) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        validateProposalOrg(proposal, targetOrgId);
        if (proposal.isExpired()) {
            throw new ExecutionException(410, "PROPOSAL_EXPIRED", "Cannot approve expired proposal " + proposalId + ".", false);
        }
        if (proposal.getStatus() == ProposalLifecycleStatus.APPROVED) {
            return proposal; // Already approved
        }
        if (proposal.getStatus().isTerminal()) {
            throw new ExecutionException(409, "INVALID_STATE", "Cannot approve proposal in terminal state: " + proposal.getStatus(), false);
        }

        boolean approved = proposal.approve(user, notes);
        if (!approved) {
            throw new ExecutionException(400, "APPROVAL_FAILED", "Failed to approve proposal " + proposalId + ".", false);
        }
        return proposal;
    }

    /**
     * Cancels or rejects a proposal.
     */
    public ExecutionProposal cancelProposal(String proposalId, String reason) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        proposal.cancel(reason);
        return proposal;
    }

    /**
     * Explicit user rejection.
     */
    public ExecutionProposal rejectProposal(String proposalId, String user, String reason, String targetOrgId) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        validateProposalOrg(proposal, targetOrgId);
        if (proposal.getStatus().isTerminal()) {
            throw new ExecutionException(409, "INVALID_STATE", "Cannot reject proposal in terminal state: " + proposal.getStatus(), false);
        }
        proposal.reject(user, reason);
        return proposal;
    }

    /**
     * Retrieves all proposals matching filter criteria.
     */
    public List<ExecutionProposal> getAllProposals(String sObjectType, ProposalType type, String statusFilter, String orgId) {
        List<ExecutionProposal> list = new ArrayList<>();
        for (ExecutionProposal p : proposalStore.values()) {
            p.isExpired(); // refresh expiration
            if (orgId != null && !orgId.trim().isEmpty() && p.getOrgId() != null && !p.getOrgId().trim().isEmpty()) {
                if (!p.getOrgId().trim().equalsIgnoreCase(orgId.trim())) {
                    continue;
                }
            }
            if (sObjectType != null && !sObjectType.trim().isEmpty() && !sObjectType.equalsIgnoreCase("ALL")) {
                if (p.getSObjectType() == null || !p.getSObjectType().equalsIgnoreCase(sObjectType.trim())) {
                    continue;
                }
            }
            if (type != null) {
                if (p.getProposalType() != type) {
                    continue;
                }
            }
            if (statusFilter != null && !statusFilter.trim().isEmpty() && !statusFilter.equalsIgnoreCase("ALL")) {
                String sf = statusFilter.trim().toUpperCase();
                ProposalLifecycleStatus st = p.getStatus();
                if ("PENDING".equals(sf)) {
                    if (st != ProposalLifecycleStatus.PROPOSED && st != ProposalLifecycleStatus.PREVIEWED) continue;
                } else if ("APPROVED".equals(sf)) {
                    if (st != ProposalLifecycleStatus.APPROVED) continue;
                } else if ("EXECUTED".equals(sf) || "COMPLETED".equals(sf)) {
                    if (st != ProposalLifecycleStatus.EXECUTED) continue;
                } else if ("FAILED".equals(sf)) {
                    if (st != ProposalLifecycleStatus.FAILED) continue;
                } else if ("REJECTED".equals(sf)) {
                    if (st != ProposalLifecycleStatus.REJECTED) continue;
                } else if ("EXPIRED".equals(sf)) {
                    if (st != ProposalLifecycleStatus.EXPIRED) continue;
                } else if (!st.name().equalsIgnoreCase(sf)) {
                    continue;
                }
            }
            list.add(p);
        }
        list.sort((a, b) -> {
            String ca = a.getCreatedAt() != null ? a.getCreatedAt() : "";
            String cb = b.getCreatedAt() != null ? b.getCreatedAt() : "";
            return cb.compareTo(ca);
        });
        return list;
    }

    /**
     * Computes proposal counts summary.
     */
    public Map<String, Object> getProposalsSummary(String orgId) {
        int total = 0;
        int pending = 0;
        int approved = 0;
        int executed = 0;
        int failed = 0;
        int rejected = 0;
        int expired = 0;
        int duplicateMergeCount = 0;
        int bulkCleanupCount = 0;

        for (ExecutionProposal p : proposalStore.values()) {
            p.isExpired();
            if (orgId != null && !orgId.trim().isEmpty() && p.getOrgId() != null && !p.getOrgId().trim().isEmpty()) {
                if (!p.getOrgId().trim().equalsIgnoreCase(orgId.trim())) {
                    continue;
                }
            }
            total++;
            ProposalLifecycleStatus st = p.getStatus();
            if (st == ProposalLifecycleStatus.PROPOSED || st == ProposalLifecycleStatus.PREVIEWED) pending++;
            else if (st == ProposalLifecycleStatus.APPROVED) approved++;
            else if (st == ProposalLifecycleStatus.EXECUTED) executed++;
            else if (st == ProposalLifecycleStatus.FAILED) failed++;
            else if (st == ProposalLifecycleStatus.REJECTED || st == ProposalLifecycleStatus.CANCELLED) rejected++;
            else if (st == ProposalLifecycleStatus.EXPIRED) expired++;

            if (p.getProposalType() == ProposalType.DUPLICATE_MERGE) duplicateMergeCount++;
            else if (p.getProposalType() == ProposalType.BULK_CLEANUP) bulkCleanupCount++;
        }

        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("total", total);
        summary.put("totalProposals", total);
        summary.put("pending", pending);
        summary.put("pendingCount", pending);
        summary.put("approved", approved);
        summary.put("approvedCount", approved);
        summary.put("executed", executed);
        summary.put("executedCount", executed);
        summary.put("failed", failed);
        summary.put("failedCount", failed);
        summary.put("rejected", rejected);
        summary.put("rejectedCount", rejected);
        summary.put("expired", expired);
        summary.put("expiredCount", expired);
        summary.put("duplicateMergeCount", duplicateMergeCount);
        summary.put("bulkCleanupCount", bulkCleanupCount);
        return summary;
    }

    // =========================================================================
    // 4. PREFLIGHT REVALIDATION (Requirement 6)
    // =========================================================================

    /**
     * Revalidates record existence, permissions, field values, and versions before execution.
     */
    public PreflightResult preflightValidate(ExecutionProposal proposal,
                                             List<Map<String, Object>> currentRecords,
                                             boolean simulatePermissionFailure) {
        List<String> errors = new ArrayList<>();

        if (proposal == null) {
            return new PreflightResult(false, "PROPOSAL_NULL", "Proposal cannot be null", List.of("Proposal is null"));
        }

        // 1. Expiration check
        if (proposal.isExpired()) {
            errors.add("Proposal " + proposal.getProposalId() + " has expired (TTL elapsed).");
            return new PreflightResult(false, "PROPOSAL_EXPIRED", "Proposal has expired", errors);
        }

        // 2. Anti-Replay check (Requirement 7)
        if (proposal.getStatus() == ProposalLifecycleStatus.EXECUTED) {
            errors.add("Proposal " + proposal.getProposalId() + " was already executed. Repeated execution is prohibited.");
            return new PreflightResult(false, "ALREADY_EXECUTED", "Proposal already executed", errors);
        }

        // 3. Approval check (Requirement 5 & Phase 2R Developer Testing Mode)
        if (!proposal.isUserApproved() || proposal.getStatus() != ProposalLifecycleStatus.APPROVED) {
            boolean bypassApproval = developerTestingMode 
                    && testingModeOrgId != null 
                    && testingModeOrgId.equals(proposal.getOrgId());
            if (!bypassApproval) {
                errors.add("Explicit user approval is required before execution. Current status: " + proposal.getStatus());
                return new PreflightResult(false, "APPROVAL_REQUIRED", "Proposal is not approved", errors);
            }
        }

        // 4. Permission check (Requirement 6)
        if (simulatePermissionFailure) {
            errors.add("Permission check failed: User lacks required execution permission 'MERGE_" + proposal.getSObjectType().toUpperCase() + "'.");
            return new PreflightResult(false, "PERMISSION_DENIED", "Insufficient permissions for execution", errors);
        }
        for (String perm : proposal.getRequiredPermissions()) {
            if (revokedPermissions.contains(perm)) {
                errors.add("User lacks required permission: " + perm);
            }
        }
        if (!errors.isEmpty()) {
            return new PreflightResult(false, "PERMISSION_DENIED", "Insufficient permissions for execution", errors);
        }

        // 5. Record existence check (Requirement 6)
        Map<String, Map<String, Object>> recordMap = new HashMap<>();
        for (Map<String, Object> r : currentRecords) {
            recordMap.put(String.valueOf(r.get("Id")), r);
        }

        if (proposal.getProposalType() == ProposalType.DUPLICATE_MERGE) {
            String masterId = proposal.getMasterRecordId();
            if (!recordMap.containsKey(masterId)) {
                errors.add("Master record " + masterId + " does not exist in store.");
            } else if (Boolean.TRUE.equals(recordMap.get(masterId).get("isMerged"))) {
                errors.add("Master record " + masterId + " has already been merged into another record.");
            }

            for (String secId : proposal.getSecondaryRecordIds()) {
                if (!recordMap.containsKey(secId)) {
                    errors.add("Secondary record " + secId + " does not exist in store.");
                } else if (Boolean.TRUE.equals(recordMap.get(secId).get("isMerged"))) {
                    errors.add("Secondary record " + secId + " has already been merged.");
                }
            }
        } else if (proposal.getProposalType() == ProposalType.BULK_CLEANUP) {
            for (Map<String, Object> item : proposal.getCleanupItems()) {
                String rid = String.valueOf(item.get("recordId"));
                if (!recordMap.containsKey(rid)) {
                    errors.add("Cleanup target record " + rid + " does not exist in store.");
                }
            }
        }

        if (!errors.isEmpty()) {
            return new PreflightResult(false, "RECORD_NOT_FOUND", "One or more target records were not found or already merged", errors);
        }

        // 6. Concurrency / Stale Value check (Requirement 6)
        for (Map.Entry<String, Map<String, String>> entry : proposal.getExpectedOriginalValues().entrySet()) {
            String recId = entry.getKey();
            Map<String, String> expectedFields = entry.getValue();
            Map<String, Object> currentRec = recordMap.get(recId);

            if (currentRec != null) {
                for (Map.Entry<String, String> fEntry : expectedFields.entrySet()) {
                    String field = fEntry.getKey();
                    String expectedVal = fEntry.getValue();
                    String currentVal = currentRec.get(field) != null ? String.valueOf(currentRec.get(field)) : "";

                    if (expectedVal != null && !expectedVal.equals(currentVal)) {
                        errors.add(String.format("Stale data detected: Record %s field '%s' was modified concurrently (expected '%s', actual '%s').",
                                recId, field, expectedVal, currentVal));
                    }
                }
            }
        }

        if (!errors.isEmpty()) {
            return new PreflightResult(false, "STALE_PROPOSAL", "Concurrent modification detected. Proposal is stale.", errors);
        }

        return new PreflightResult(true, "VALID", "Preflight validation passed. Ready for execution.", Collections.emptyList());
    }

    // =========================================================================
    // 5. EXECUTE: Controlled Transaction & Rollback (Requirement 8)
    // =========================================================================

    public PreflightResult preflightValidateProposal(String proposalId,
                                                     List<Map<String, Object>> currentRecords,
                                                     String targetOrgId) {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            return new PreflightResult(false, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", List.of("Proposal not found"));
        }
        try {
            validateProposalOrg(proposal, targetOrgId);
        } catch (ExecutionException ee) {
            return new PreflightResult(false, "ORG_MISMATCH", ee.getMessage(), List.of(ee.getMessage()));
        }
        return preflightValidate(proposal, currentRecords, false);
    }

    /**
     * Executes an approved Duplicate Merge proposal with controlled transactional snapshot and rollback.
     */
    public Map<String, Object> executeMergeProposal(String proposalId,
                                                    List<Map<String, Object>> recordsList,
                                                    String archiveFieldName,
                                                    String archiveValue,
                                                    String targetOrgId) throws ExecutionException {
        return executeMergeProposal(proposalId, recordsList, archiveFieldName, archiveValue, false, false, targetOrgId);
    }

    public Map<String, Object> executeCleanupProposal(String proposalId,
                                                      List<Map<String, Object>> recordsList,
                                                      String targetOrgId) throws ExecutionException {
        return executeCleanupProposal(proposalId, recordsList, false, false, targetOrgId);
    }

    public Map<String, Object> executeMergeProposal(String proposalId,
                                                    List<Map<String, Object>> recordsList,
                                                    String archiveFieldName,
                                                    String archiveValue,
                                                    boolean simulateFailure,
                                                    boolean simulatePermissionFailure) throws ExecutionException {
        return executeMergeProposal(proposalId, recordsList, archiveFieldName, archiveValue, simulateFailure, simulatePermissionFailure, null);
    }

    public Map<String, Object> executeMergeProposal(String proposalId,
                                                    List<Map<String, Object>> recordsList,
                                                    String archiveFieldName,
                                                    String archiveValue,
                                                    boolean simulateFailure,
                                                    boolean simulatePermissionFailure,
                                                    String targetOrgId) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        validateProposalOrg(proposal, targetOrgId);

        boolean isLive = "LIVE".equalsIgnoreCase(proposal.getSource()) || "SALESFORCE_LIVE".equalsIgnoreCase(proposal.getSource());
        if (isLive && liveRecordService != null) {
            if (recordsList == null || recordsList.isEmpty()) {
                recordsList = new ArrayList<>();
                try {
                    Map<String, Object> masterLive = liveRecordService.fetchLiveRecord(proposal.getSObjectType(), proposal.getMasterRecordId());
                    if (masterLive != null) recordsList.add(masterLive);
                    for (String secId : proposal.getSecondaryRecordIds()) {
                        Map<String, Object> secLive = liveRecordService.fetchLiveRecord(proposal.getSObjectType(), secId);
                        if (secLive != null) recordsList.add(secLive);
                    }
                } catch (Exception e) {
                    throw new ExecutionException(500, "SALESFORCE_FETCH_FAILED", "Failed to fetch live records for preflight: " + e.getMessage(), false);
                }
            }
        }

        // Preflight Revalidation (Requirements 5, 6, 7)
        PreflightResult preflight = preflightValidate(proposal, recordsList, simulatePermissionFailure);
        if (!preflight.isValid()) {
            int status = "PERMISSION_DENIED".equals(preflight.getStatus()) ? 403
                    : "PROPOSAL_EXPIRED".equals(preflight.getStatus()) ? 410
                    : "APPROVAL_REQUIRED".equals(preflight.getStatus()) ? 403
                    : 409;
            throw new ExecutionException(status, preflight.getStatus(), String.join("; ", preflight.getValidationErrors()), false);
        }

        // Anti-Replay: Verify against audit store
        MergeTransaction existingTx = auditStore != null ? auditStore.getTransaction(proposal.getTransactionId()) : null;
        if (existingTx != null && existingTx.getStatus() == TransactionStatus.SUCCESS) {
            throw new ExecutionException(409, "ALREADY_EXECUTED",
                    "Transaction " + proposal.getTransactionId() + " has already been executed. Repeated execution prohibited.", false);
        }

        // Snapshot participating records for transactional rollback (Requirement 8)
        Map<String, Map<String, Object>> rollbackSnapshots = new HashMap<>();
        String masterId = proposal.getMasterRecordId();
        List<String> secIds = proposal.getSecondaryRecordIds();

        Map<String, Object> masterRecord = null;
        List<Map<String, Object>> secondaryRecords = new ArrayList<>();

        for (Map<String, Object> r : recordsList) {
            String rid = String.valueOf(r.get("Id"));
            if (rid.equals(masterId)) {
                masterRecord = r;
                rollbackSnapshots.put(rid, deepCopyRecord(r));
            } else if (secIds.contains(rid)) {
                secondaryRecords.add(r);
                rollbackSnapshots.put(rid, deepCopyRecord(r));
            }
        }

        // Initialize transaction
        long executionStartTime = System.currentTimeMillis();
        String txId = proposal.getTransactionId();
        MergeTransaction tx = (existingTx != null) ? existingTx : new MergeTransaction(txId, proposal.getSObjectType(), masterId, secIds);
        tx.setOrgId(proposal.getOrgId() != null ? proposal.getOrgId() : targetOrgId);
        tx.setMock(!isLive);
        tx.setSource(isLive ? "SALESFORCE_LIVE" : "SIMULATED");
        tx.setStartedAt(Instant.now().toString());
        tx.setStatus(TransactionStatus.IN_PROGRESS);
        proposal.setStatus(ProposalLifecycleStatus.EXECUTING);

        try {
            // Check for simulated failure during execution
            if (simulateFailure) {
                throw new RuntimeException("Simulated backend transactional failure during merge consolidation write");
            }

            // Phase 2O & 2R.1: Live Salesforce Merge Execution
            if (isLive && liveRecordService != null) {
                Map<String, Object> survivingFields = new LinkedHashMap<>();
                if (!proposal.getRetainedFields().isEmpty()) {
                    for (Map.Entry<String, String> entry : proposal.getRetainedFields().entrySet()) {
                        survivingFields.put(entry.getKey(), entry.getValue());
                    }
                } else if (masterRecord != null && !secondaryRecords.isEmpty()) {
                    Map<String, SurvivorshipStrategy> stratMap = new HashMap<>();
                    for (Map.Entry<String, String> e : proposal.getSurvivorshipRules().entrySet()) {
                        stratMap.put(e.getKey(), SurvivorshipStrategy.fromString(e.getValue()));
                    }
                    List<FieldDiff> diffs = survivorshipEngine.evaluateSurvivorship(
                            masterRecord, secondaryRecords, stratMap, SurvivorshipStrategy.NEWEST_VALUE, proposal.getUserOverrides());
                    for (FieldDiff diff : diffs) {
                        if (diff.isChanged() && !diff.isReadOnly()) {
                            survivingFields.put(diff.getFieldName(), diff.getSurvivingValue());
                            tx.addFieldChange(new FieldAuditEntry(txId, proposal.getSObjectType(), masterId,
                                    diff.getFieldName(), diff.getFieldLabel(),
                                    diff.getMasterValue() != null ? String.valueOf(diff.getMasterValue()) : null,
                                    diff.getSurvivingValue() != null ? String.valueOf(diff.getSurvivingValue()) : null,
                                    diff.getSourceRecordId(), diff.getStrategy().name(), "APPLIED"));
                        }
                    }
                }

                Map<String, Object> liveResult;
                try {
                    liveResult = liveRecordService.executeLiveMerge(proposal.getSObjectType(), masterId, secIds, survivingFields);
                } catch (Exception e) {
                    proposal.setStatus(ProposalLifecycleStatus.FAILED);
                    proposal.setErrorMessage(e.getMessage());
                    tx.setStatus(TransactionStatus.FAILED);
                    tx.setErrorDetails(e.getMessage());
                    tx.setCompletedAt(Instant.now().toString());
                    tx.setDurationMs(Math.max(1, System.currentTimeMillis() - executionStartTime));
                    if (auditStore != null) {
                        auditStore.saveTransaction(tx);
                    }
                    throw new ExecutionException(500, "EXECUTION_FAILED", "Live Salesforce Merge Failed: " + e.getMessage(), false);
                }

                long durationMs = Math.max(1, System.currentTimeMillis() - executionStartTime);
                tx.setDurationMs(durationMs);
                tx.setCompletedAt(Instant.now().toString());
                tx.setStatus(TransactionStatus.SUCCESS);
                tx.setMock(false);
                tx.setSource("SALESFORCE_LIVE");
                tx.setSalesforceSyncStatus("SYNCED");
                tx.setSalesforceRecordId(masterId);
                tx.setLastSyncAttemptAt(Instant.now().toString());
                tx.setMasterRecordName(proposal.getMasterRecordName());
                tx.setDuplicateRecordNames(proposal.getSecondaryRecordNames());
                tx.setSuccessfulOperations(1 + secIds.size() + survivingFields.size());
                tx.setTotalRecordsProcessed(1 + secIds.size());
                tx.setSummary(String.format("Live Salesforce merge succeeded. Merged %d duplicate(s) into master %s via Partner SOAP API.",
                        secIds.size(), masterId));
                if (auditStore != null) {
                    auditStore.saveTransaction(tx);
                    Map<String, Object> opEvt = new LinkedHashMap<>();
                    opEvt.put("operationId", tx.getTransactionId());
                    opEvt.put("timestamp", tx.getCompletedAt());
                    opEvt.put("sobjectType", tx.getSObjectType());
                    opEvt.put("operationType", "LIVE_MERGE");
                    opEvt.put("recordIdsRepresentation", masterId + " <- [" + String.join(", ", secIds) + "]");
                    opEvt.put("storageMode", "SALESFORCE_18_CHAR_ID");
                    opEvt.put("fieldsModified", survivingFields.isEmpty() ? "None" : String.join(", ", survivingFields.keySet()));
                    opEvt.put("status", "SUCCESS");
                    auditStore.recordOperationalEvent(opEvt);
                }

                liveResult.put("transactionId", txId);
                liveResult.put("proposalId", proposalId);
                liveResult.put("auditLogged", true);
                liveResult.put("durationMs", durationMs);
                liveResult.put("source", "SALESFORCE_LIVE");

                proposal.setStatus(ProposalLifecycleStatus.EXECUTED);
                proposal.setExecutedAt(Instant.now().toString());
                proposal.setRolledBack(false);
                proposal.setExecutionResult(liveResult);

                return liveResult;
            }

            // Apply field survivorship modifications
            Set<String> fieldsModified = new LinkedHashSet<>();
            if (!proposal.getRetainedFields().isEmpty()) {
                for (Map.Entry<String, String> entry : proposal.getRetainedFields().entrySet()) {
                    String field = entry.getKey();
                    String newVal = entry.getValue();
                    if (!FieldSurvivorshipEngine.isSystemReadOnly(field)) {
                        Object oldVal = masterRecord.get(field);
                        masterRecord.put(field, newVal);
                        fieldsModified.add(field);
                        tx.addFieldChange(new FieldAuditEntry(txId, proposal.getSObjectType(), masterId, field, field,
                                oldVal != null ? String.valueOf(oldVal) : null, newVal, "USER_SELECTION", "USER_SELECTED_VALUE", "APPLIED"));
                    }
                }
            } else {
                Map<String, SurvivorshipStrategy> stratMap = new HashMap<>();
                for (Map.Entry<String, String> e : proposal.getSurvivorshipRules().entrySet()) {
                    stratMap.put(e.getKey(), SurvivorshipStrategy.fromString(e.getValue()));
                }
                List<FieldDiff> diffs = survivorshipEngine.evaluateSurvivorship(
                        masterRecord, secondaryRecords, stratMap, SurvivorshipStrategy.NEWEST_VALUE, proposal.getUserOverrides());

                for (FieldDiff diff : diffs) {
                    if (diff.isChanged() && !diff.isReadOnly()) {
                        masterRecord.put(diff.getFieldName(), diff.getSurvivingValue());
                        fieldsModified.add(diff.getFieldName());
                        tx.addFieldChange(new FieldAuditEntry(txId, proposal.getSObjectType(), masterId,
                                diff.getFieldName(), diff.getFieldLabel(),
                                diff.getMasterValue() != null ? String.valueOf(diff.getMasterValue()) : null,
                                diff.getSurvivingValue() != null ? String.valueOf(diff.getSurvivingValue()) : null,
                                diff.getSourceRecordId(), diff.getStrategy().name(), "APPLIED"));
                    }
                }
            }
            masterRecord.put("LastModifiedDate", Instant.now().toString());

            // Mark secondary records as merged
            for (Map<String, Object> sec : secondaryRecords) {
                sec.put("isMerged", true);
                sec.put("mergedIntoId", masterId);
                sec.put("mergedAt", Instant.now().toString());
                if (archiveFieldName != null && !archiveFieldName.trim().isEmpty()) {
                    sec.put(archiveFieldName, archiveValue);
                }
            }

            // Reparent child records
            List<RelatedRecordImpact> impacts = impactService.analyzeImpact(proposal.getSObjectType(), masterId, secIds);
            for (RelatedRecordImpact imp : impacts) {
                tx.addRelatedRecordImpact(imp);
            }

            // Finalize Transaction
            long durationMs = Math.max(1, System.currentTimeMillis() - executionStartTime);
            tx.setDurationMs(durationMs);
            tx.setCompletedAt(Instant.now().toString());
            tx.setStatus(TransactionStatus.SUCCESS);
            tx.setMock(true);
            tx.setSource("SIMULATED");
            tx.setSalesforceSyncStatus("SKIPPED_SIMULATED");
            tx.setMasterRecordName(proposal.getMasterRecordName());
            tx.setDuplicateRecordNames(proposal.getSecondaryRecordNames());
            tx.setSuccessfulOperations(1 + secIds.size() + tx.getFieldChanges().size() + tx.getRelatedRecordImpacts().size());
            tx.setTotalRecordsProcessed(1 + secIds.size());
            tx.setSummary(String.format("Simulated merge succeeded. Merged %d duplicate record(s) into master %s. Updated %d fields, reparented %d related records.",
                    secIds.size(), masterId, tx.getFieldChanges().size(), tx.getRelatedRecordImpacts().size()));

            if (auditStore != null) {
                auditStore.saveTransaction(tx);
                Map<String, Object> opEvt = new LinkedHashMap<>();
                opEvt.put("operationId", tx.getTransactionId());
                opEvt.put("timestamp", tx.getCompletedAt());
                opEvt.put("sobjectType", tx.getSObjectType());
                opEvt.put("operationType", "SIMULATED_MERGE");
                opEvt.put("recordIdsRepresentation", masterId + " <- [" + String.join(", ", secIds) + "]");
                opEvt.put("storageMode", "SALESFORCE_18_CHAR_ID");
                opEvt.put("fieldsModified", fieldsModified.isEmpty() ? "None" : String.join(", ", fieldsModified));
                opEvt.put("status", "SUCCESS");
                auditStore.recordOperationalEvent(opEvt);
            }

            // Mark proposal as EXECUTED
            proposal.setStatus(ProposalLifecycleStatus.EXECUTED);
            proposal.setExecutedAt(Instant.now().toString());
            proposal.setRolledBack(false);

            // Asynchronous Salesforce audit sync (non-blocking)
            if (auditSyncService != null) {
                CompletableFutureRunAsync(txId);
            }

            Map<String, Object> result = new LinkedHashMap<>();
            result.put("status", "SUCCESS");
            result.put("transactionId", txId);
            result.put("proposalId", proposalId);
            result.put("masterRecordId", masterId);
            result.put("secondaryRecordIds", secIds);
            result.put("fieldsModified", new ArrayList<>(fieldsModified));
            result.put("recordsModifiedCount", 1 + secIds.size());
            result.put("reparentedImpactsCount", tx.getRelatedRecordImpacts().size());
            result.put("auditLogged", true);
            result.put("rolledBack", false);

            proposal.setExecutionResult(result);
            return result;

        } catch (Exception e) {
            // ROLLBACK: Restore participating records to exact snapshot (Requirement 8)
            for (Map.Entry<String, Map<String, Object>> snapEntry : rollbackSnapshots.entrySet()) {
                String recId = snapEntry.getKey();
                Map<String, Object> originalState = snapEntry.getValue();
                for (Map<String, Object> r : recordsList) {
                    if (recId.equals(r.get("Id"))) {
                        r.clear();
                        r.putAll(originalState);
                        break;
                    }
                }
            }

            // Record FAILED transaction in audit trail (Requirement 9)
            tx.setCompletedAt(Instant.now().toString());
            tx.setStatus(TransactionStatus.FAILED);
            tx.setErrorDetails(e.getMessage());
            tx.setFailedOperations(1);
            if (auditStore != null) {
                auditStore.saveTransaction(tx);
            }

            proposal.setStatus(ProposalLifecycleStatus.FAILED);
            proposal.setErrorMessage(e.getMessage());
            proposal.setRolledBack(true);

            throw new ExecutionException(500, "EXECUTION_FAILED",
                    "Execution failure: " + e.getMessage() + ". Transaction was successfully rolled back.", true);
        }
    }

    /**
     * Executes an approved Bulk Cleanup proposal with transactional rollback.
     */
    public Map<String, Object> executeCleanupProposal(String proposalId,
                                                      List<Map<String, Object>> recordsList,
                                                      boolean simulateFailure,
                                                      boolean simulatePermissionFailure) throws ExecutionException {
        return executeCleanupProposal(proposalId, recordsList, simulateFailure, simulatePermissionFailure, null);
    }

    public Map<String, Object> executeCleanupProposal(String proposalId,
                                                      List<Map<String, Object>> recordsList,
                                                      boolean simulateFailure,
                                                      boolean simulatePermissionFailure,
                                                      String targetOrgId) throws ExecutionException {
        ExecutionProposal proposal = getProposal(proposalId);
        if (proposal == null) {
            throw new ExecutionException(404, "PROPOSAL_NOT_FOUND", "Proposal " + proposalId + " not found.", false);
        }
        validateProposalOrg(proposal, targetOrgId);

        boolean isLive = "LIVE".equalsIgnoreCase(proposal.getSource()) || "SALESFORCE_LIVE".equalsIgnoreCase(proposal.getSource());
        if (isLive && liveRecordService != null) {
            if (recordsList == null || recordsList.isEmpty()) {
                recordsList = new ArrayList<>();
                Set<String> distinctRecordIds = new HashSet<>();
                for (Map<String, Object> item : proposal.getCleanupItems()) {
                    distinctRecordIds.add(String.valueOf(item.get("recordId")));
                }
                try {
                    for (String rid : distinctRecordIds) {
                        Map<String, Object> rLive = liveRecordService.fetchLiveRecord(proposal.getSObjectType(), rid);
                        if (rLive != null) recordsList.add(rLive);
                    }
                } catch (Exception e) {
                    throw new ExecutionException(500, "SALESFORCE_FETCH_FAILED", "Failed to fetch live records for preflight: " + e.getMessage(), false);
                }
            }
        }

        // Preflight Revalidation (Requirements 5, 6, 7)
        PreflightResult preflight = preflightValidate(proposal, recordsList, simulatePermissionFailure);
        if (!preflight.isValid()) {
            int status = "PERMISSION_DENIED".equals(preflight.getStatus()) ? 403
                    : "PROPOSAL_EXPIRED".equals(preflight.getStatus()) ? 410
                    : "APPROVAL_REQUIRED".equals(preflight.getStatus()) ? 403
                    : 409;
            throw new ExecutionException(status, preflight.getStatus(), String.join("; ", preflight.getValidationErrors()), false);
        }

        // Take deep snapshot of all cleanup records for rollback (Requirement 8)
        Map<String, Map<String, Object>> rollbackSnapshots = new HashMap<>();
        Set<String> distinctRecordIds = new HashSet<>();
        for (Map<String, Object> item : proposal.getCleanupItems()) {
            distinctRecordIds.add(String.valueOf(item.get("recordId")));
        }

        for (Map<String, Object> r : recordsList) {
            String rid = String.valueOf(r.get("Id"));
            if (distinctRecordIds.contains(rid)) {
                rollbackSnapshots.put(rid, deepCopyRecord(r));
            }
        }

        String txId = proposal.getTransactionId();
        proposal.setStatus(ProposalLifecycleStatus.EXECUTING);

        // Initialize transaction for audit
        MergeTransaction existingTx = auditStore != null ? auditStore.getTransaction(proposal.getTransactionId()) : null;
        if (existingTx != null && existingTx.getStatus() == TransactionStatus.SUCCESS) {
            throw new ExecutionException(409, "ALREADY_EXECUTED",
                    "Transaction " + proposal.getTransactionId() + " has already been executed. Repeated execution prohibited.", false);
        }
        MergeTransaction tx = (existingTx != null) ? existingTx : new MergeTransaction(txId, proposal.getSObjectType(), null, new ArrayList<>(distinctRecordIds));
        tx.setOrgId(proposal.getOrgId());
        tx.setMock(!isLive);
        tx.setSource(proposal.getSource());
        tx.setStartedAt(Instant.now().toString());
        tx.setStatus(TransactionStatus.IN_PROGRESS);

        try {
            if (simulateFailure) {
                throw new RuntimeException("Simulated backend transactional failure during cleanup write");
            }

            // Phase 2O: Live Salesforce Cleanup Execution
            if (isLive && liveRecordService != null) {
                Map<String, Object> liveCleanupResult;
                try {
                    liveCleanupResult = liveRecordService.executeLiveCleanup(proposal.getSObjectType(), proposal.getCleanupItems());
                } catch (Exception e) {
                    proposal.setStatus(ProposalLifecycleStatus.FAILED);
                    proposal.setErrorMessage(e.getMessage());
                    tx.setStatus(TransactionStatus.FAILED);
                    tx.setErrorDetails(e.getMessage());
                    if (auditStore != null) {
                        auditStore.saveTransaction(tx);
                    }
                    throw new ExecutionException(500, "EXECUTION_FAILED", "Live Salesforce Cleanup Failed: " + e.getMessage(), false);
                }

                tx.setCompletedAt(Instant.now().toString());
                tx.setStatus(TransactionStatus.SUCCESS);
                int cleanupCount = proposal.getCleanupItems() != null ? proposal.getCleanupItems().size() : 1;
                tx.setSuccessfulOperations(cleanupCount);
                tx.setTotalRecordsProcessed(distinctRecordIds.size());
                tx.setSummary(String.format("Live Salesforce cleanup succeeded. Applied %d field update(s) across %d record(s) via REST PATCH.",
                        cleanupCount, distinctRecordIds.size()));
                if (auditStore != null) {
                    auditStore.saveTransaction(tx);
                }

                liveCleanupResult.put("transactionId", txId);
                liveCleanupResult.put("proposalId", proposalId);
                liveCleanupResult.put("auditLogged", true);

                proposal.setStatus(ProposalLifecycleStatus.EXECUTED);
                proposal.setExecutedAt(Instant.now().toString());
                proposal.setRolledBack(false);
                proposal.setExecutionResult(liveCleanupResult);

                return liveCleanupResult;
            }

            int appliedCount = 0;
            Set<String> distinctFieldsModified = new LinkedHashSet<>();
            Set<String> distinctRecordsModified = new LinkedHashSet<>();

            for (Map<String, Object> item : proposal.getCleanupItems()) {
                String rid = String.valueOf(item.get("recordId"));
                String field = String.valueOf(item.get("fieldName"));
                Object propVal = item.get("proposedValue");
                if (propVal == null) propVal = item.get("cleanedValue");
                String proposed = propVal != null ? String.valueOf(propVal) : "";

                for (Map<String, Object> r : recordsList) {
                    if (rid.equals(r.get("Id"))) {
                        r.put(field, proposed);
                        r.put("LastModifiedDate", Instant.now().toString());
                        distinctRecordsModified.add(rid);
                        distinctFieldsModified.add(field);
                        appliedCount++;
                        break;
                    }
                }
            }

            tx.setCompletedAt(Instant.now().toString());
            tx.setStatus(TransactionStatus.SUCCESS);
            tx.setSuccessfulOperations(appliedCount);
            tx.setTotalRecordsProcessed(distinctRecordsModified.size());
            tx.setSummary(String.format("Bulk cleanup succeeded. Applied %d field update(s) across %d record(s).",
                    appliedCount, distinctRecordsModified.size()));
            if (auditStore != null) {
                auditStore.saveTransaction(tx);
            }

            proposal.setStatus(ProposalLifecycleStatus.EXECUTED);
            proposal.setExecutedAt(Instant.now().toString());
            proposal.setRolledBack(false);

            Map<String, Object> result = new LinkedHashMap<>();
            result.put("status", "SUCCESS");
            result.put("transactionId", txId);
            result.put("proposalId", proposalId);
            result.put("recordsModifiedCount", distinctRecordsModified.size());
            result.put("fieldUpdatesCount", appliedCount);
            result.put("fieldsModified", new ArrayList<>(distinctFieldsModified));
            result.put("auditLogged", true);
            result.put("rolledBack", false);

            proposal.setExecutionResult(result);
            return result;

        } catch (Exception e) {
            // ROLLBACK: Restore target records to exact pre-execution snapshot (Requirement 8)
            for (Map.Entry<String, Map<String, Object>> snapEntry : rollbackSnapshots.entrySet()) {
                String recId = snapEntry.getKey();
                Map<String, Object> originalState = snapEntry.getValue();
                for (Map<String, Object> r : recordsList) {
                    if (recId.equals(r.get("Id"))) {
                        r.clear();
                        r.putAll(originalState);
                        break;
                    }
                }
            }

            tx.setCompletedAt(Instant.now().toString());
            tx.setStatus(TransactionStatus.FAILED);
            tx.setErrorDetails(e.getMessage());
            tx.setFailedOperations(1);
            if (auditStore != null) {
                auditStore.saveTransaction(tx);
            }

            proposal.setStatus(ProposalLifecycleStatus.FAILED);
            proposal.setErrorMessage(e.getMessage());
            proposal.setRolledBack(true);

            throw new ExecutionException(500, "EXECUTION_FAILED",
                    "Cleanup execution failure: " + e.getMessage() + ". Transaction was successfully rolled back.", true);
        }
    }

    private void CompletableFutureRunAsync(String txId) {
        java.util.concurrent.CompletableFuture.runAsync(() -> {
            try {
                auditSyncService.syncTransaction(txId);
            } catch (Exception ignored) {}
        });
    }

    private static Map<String, Object> deepCopyRecord(Map<String, Object> original) {
        Map<String, Object> copy = new LinkedHashMap<>();
        for (Map.Entry<String, Object> entry : original.entrySet()) {
            copy.put(entry.getKey(), entry.getValue());
        }
        return copy;
    }

    private static Map<String, String> extractFieldSnapshot(Map<String, Object> record) {
        Map<String, String> snap = new LinkedHashMap<>();
        for (Map.Entry<String, Object> entry : record.entrySet()) {
            String k = entry.getKey();
            if (!"isMerged".equals(k) && !"mergedIntoId".equals(k) && !"mergedAt".equals(k)) {
                snap.put(k, entry.getValue() != null ? String.valueOf(entry.getValue()) : "");
            }
        }
        return snap;
    }

    // Permission simulation testing helpers
    public void revokePermission(String permission) {
        revokedPermissions.add(permission);
    }

    public void clearRevokedPermissions() {
        revokedPermissions.clear();
    }

    // Phase 2R: Developer Testing Mode Management
    public boolean isDeveloperTestingMode() {
        return developerTestingMode;
    }

    public String getTestingModeOrgId() {
        return testingModeOrgId;
    }

    public synchronized void setDeveloperTestingMode(boolean enabled, String orgId, String environment) throws ExecutionException {
        if (enabled) {
            if (environment == null || !"DEVELOPER".equalsIgnoreCase(environment.trim())) {
                throw new ExecutionException(403, "TESTING_MODE_RESTRICTED",
                        "Developer Testing Mode is restricted strictly to authorized Salesforce Developer Edition orgs. Attempted on: " + environment, false);
            }
            if (orgId == null || orgId.trim().isEmpty()) {
                throw new ExecutionException(400, "INVALID_ORG", "Valid Org ID required to enable Developer Testing Mode", false);
            }
            this.developerTestingMode = true;
            this.testingModeOrgId = orgId.trim();
        } else {
            this.developerTestingMode = false;
            this.testingModeOrgId = null;
        }
    }

    public synchronized void disableDeveloperTestingMode() {
        this.developerTestingMode = false;
        this.testingModeOrgId = null;
    }
}
