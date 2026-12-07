package com.salesforce.dataquality.model.proposal;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.*;

/**
 * Encapsulates an approval-gated proposal for Duplicate Merge or Bulk Data Cleanup.
 * Enforces the strict lifecycle: ANALYZE -> PROPOSE -> PREVIEW -> APPROVE -> EXECUTE -> AUDIT.
 * Holds optimistic concurrency expectations, record version hashes, expiration timer, and approval tokens.
 */
public class ExecutionProposal {

    public static final long DEFAULT_TTL_MINUTES = 15;

    private String proposalId;
    private String orgId;
    private ProposalType proposalType;
    private String sObjectType;
    private ProposalLifecycleStatus status = ProposalLifecycleStatus.PROPOSED;
    private String createdAt;
    private String expiresAt;
    private long ttlMinutes = DEFAULT_TTL_MINUTES;

    // Approval gating fields
    private boolean userApproved = false;
    private String approvedAt;
    private String approvedBy;
    private String approvalToken;
    private String approvalNotes;

    // Duplicate Merge attributes
    private String masterRecordId;
    private String masterRecordName;
    private List<String> secondaryRecordIds = new ArrayList<>();
    private List<String> secondaryRecordNames = new ArrayList<>();
    private String mergeStrategy = "ATTRIBUTE_CONSOLIDATION";
    private Map<String, String> retainedFields = new LinkedHashMap<>();
    private Map<String, String> survivorshipRules = new LinkedHashMap<>();
    private Map<String, Object> userOverrides = new LinkedHashMap<>();

    // Bulk Cleanup attributes (list of proposed field corrections)
    private List<Map<String, Object>> cleanupItems = new ArrayList<>();

    // Concurrency and Optimistic Locking: expected original field values before preview
    // Map<RecordId, Map<FieldName, ExpectedValue>>
    private Map<String, Map<String, String>> expectedOriginalValues = new LinkedHashMap<>();

    // Record versions: Map<RecordId, LastModifiedDate/VersionHash>
    private Map<String, String> recordVersions = new LinkedHashMap<>();

    // Permissions required for execution
    private List<String> requiredPermissions = new ArrayList<>();

    // Execution state and rollback
    private String executedAt;
    private Map<String, Object> executionResult = new LinkedHashMap<>();
    private String errorMessage;
    private String rejectedBy;
    private String rejectionReason;
    private boolean rolledBack = false;
    private String source = "MOCK"; // MOCK or LIVE
    private String transactionId;

    // Proposal Management Center attributes
    private String title;
    private String description;
    private String priority = "MEDIUM"; // HIGH, MEDIUM, LOW
    private String severity = "MEDIUM"; // CRITICAL, HIGH, MEDIUM, LOW

    public ExecutionProposal() {
        Instant now = Instant.now();
        this.createdAt = now.toString();
        this.expiresAt = now.plus(Duration.ofMinutes(DEFAULT_TTL_MINUTES)).toString();
    }

    public ExecutionProposal(String proposalId, ProposalType proposalType, String sObjectType) {
        this();
        this.proposalId = proposalId;
        this.proposalType = proposalType;
        this.sObjectType = sObjectType;
        this.transactionId = proposalId;
        initializeDefaultPermissions();
    }

    private void initializeDefaultPermissions() {
        this.requiredPermissions.clear();
        if (sObjectType != null) {
            this.requiredPermissions.add("READ_" + sObjectType.toUpperCase());
            this.requiredPermissions.add("EDIT_" + sObjectType.toUpperCase());
            if (proposalType == ProposalType.DUPLICATE_MERGE) {
                this.requiredPermissions.add("MERGE_" + sObjectType.toUpperCase());
                this.requiredPermissions.add("DELETE_" + sObjectType.toUpperCase());
            }
        }
    }

    /**
     * Checks whether this proposal has expired. If expired, transitions state to EXPIRED.
     */
    public boolean isExpired() {
        if (status == ProposalLifecycleStatus.EXPIRED) {
            return true;
        }
        if (status.isTerminal()) {
            return false;
        }
        if (expiresAt != null) {
            try {
                Instant exp = Instant.parse(expiresAt);
                if (Instant.now().isAfter(exp)) {
                    this.status = ProposalLifecycleStatus.EXPIRED;
                    return true;
                }
            } catch (Exception ignored) {}
        }
        return false;
    }

    /**
     * Explicit user approval action. Generates an approval token and transitions status to APPROVED.
     */
    public boolean approve(String user, String notes) {
        if (isExpired()) {
            return false;
        }
        if (status != ProposalLifecycleStatus.PROPOSED && status != ProposalLifecycleStatus.PREVIEWED) {
            return false;
        }

        this.userApproved = true;
        this.approvedBy = (user != null && !user.trim().isEmpty()) ? user.trim() : "CurrentExtensionUser";
        this.approvedAt = Instant.now().toString();
        this.approvalNotes = notes;
        this.approvalToken = generateApprovalToken(this.proposalId, this.approvedAt, this.approvedBy);
        this.status = ProposalLifecycleStatus.APPROVED;
        return true;
    }

    /**
     * Explicit user cancellation or rejection.
     */
    public boolean cancel(String reason) {
        if (status.isTerminal()) {
            return false;
        }
        this.status = ProposalLifecycleStatus.CANCELLED;
        this.errorMessage = reason;
        return true;
    }

    /**
     * Explicit user rejection.
     */
    public boolean reject(String user, String reason) {
        if (status.isTerminal()) {
            return false;
        }
        this.status = ProposalLifecycleStatus.REJECTED;
        this.errorMessage = reason;
        this.rejectionReason = reason;
        this.rejectedBy = user;
        if (user != null && !user.trim().isEmpty()) {
            this.approvedBy = user.trim();
        }
        return true;
    }

    public String getRejectedBy() { return rejectedBy; }
    public void setRejectedBy(String rejectedBy) { this.rejectedBy = rejectedBy; }

    public String getRejectionReason() { return rejectionReason; }
    public void setRejectionReason(String rejectionReason) { this.rejectionReason = rejectionReason; }

    /**
     * Validates if transition to target status is valid and performs it.
     */
    public boolean transitionTo(ProposalLifecycleStatus target) {
        if (status.canTransitionTo(target)) {
            this.status = target;
            return true;
        }
        return false;
    }

    private static String generateApprovalToken(String proposalId, String timestamp, String user) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            String raw = String.format("%s:%s:%s:DQM_APPROVAL_GATE", proposalId, timestamp, user);
            byte[] hash = digest.digest(raw.getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder();
            for (byte b : hash) {
                hex.append(String.format("%02x", b));
            }
            return hex.toString();
        } catch (Exception e) {
            return UUID.randomUUID().toString().replace("-", "");
        }
    }

    // Getters and Setters
    public String getProposalId() { return proposalId; }
    public void setProposalId(String proposalId) {
        this.proposalId = proposalId;
        if (this.transactionId == null) this.transactionId = proposalId;
    }

    public String getOrgId() { return orgId; }
    public void setOrgId(String orgId) { this.orgId = orgId; }

    public ProposalType getProposalType() { return proposalType; }
    public void setProposalType(ProposalType proposalType) { this.proposalType = proposalType; }

    public String getSObjectType() { return sObjectType; }
    public void setSObjectType(String sObjectType) {
        this.sObjectType = sObjectType;
        initializeDefaultPermissions();
    }

    public ProposalLifecycleStatus getStatus() {
        isExpired(); // Refresh expiration check
        return status;
    }
    public void setStatus(ProposalLifecycleStatus status) { this.status = status; }

    public String getCreatedAt() { return createdAt; }
    public void setCreatedAt(String createdAt) { this.createdAt = createdAt; }

    public String getExpiresAt() { return expiresAt; }
    public void setExpiresAt(String expiresAt) { this.expiresAt = expiresAt; }

    public long getTtlMinutes() { return ttlMinutes; }
    public void setTtlMinutes(long ttlMinutes) {
        this.ttlMinutes = ttlMinutes;
        if (createdAt != null) {
            try {
                this.expiresAt = Instant.parse(createdAt).plus(Duration.ofMinutes(ttlMinutes)).toString();
            } catch (Exception ignored) {}
        }
    }

    public boolean isUserApproved() { return userApproved; }
    public void setUserApproved(boolean userApproved) { this.userApproved = userApproved; }

    public String getApprovedAt() { return approvedAt; }
    public void setApprovedAt(String approvedAt) { this.approvedAt = approvedAt; }

    public String getApprovedBy() { return approvedBy; }
    public void setApprovedBy(String approvedBy) { this.approvedBy = approvedBy; }

    public String getApprovalToken() { return approvalToken; }
    public void setApprovalToken(String approvalToken) { this.approvalToken = approvalToken; }

    public String getApprovalNotes() { return approvalNotes; }
    public void setApprovalNotes(String approvalNotes) { this.approvalNotes = approvalNotes; }

    public String getMasterRecordId() { return masterRecordId; }
    public void setMasterRecordId(String masterRecordId) { this.masterRecordId = masterRecordId; }

    public String getMasterRecordName() { return masterRecordName; }
    public void setMasterRecordName(String masterRecordName) { this.masterRecordName = masterRecordName; }

    public List<String> getSecondaryRecordIds() { return secondaryRecordIds; }
    public void setSecondaryRecordIds(List<String> secondaryRecordIds) {
        this.secondaryRecordIds = secondaryRecordIds != null ? secondaryRecordIds : new ArrayList<>();
    }

    public List<String> getSecondaryRecordNames() { return secondaryRecordNames; }
    public void setSecondaryRecordNames(List<String> secondaryRecordNames) {
        this.secondaryRecordNames = secondaryRecordNames != null ? secondaryRecordNames : new ArrayList<>();
    }

    public String getMergeStrategy() { return mergeStrategy; }
    public void setMergeStrategy(String mergeStrategy) { this.mergeStrategy = mergeStrategy; }

    public Map<String, String> getRetainedFields() { return retainedFields; }
    public void setRetainedFields(Map<String, String> retainedFields) {
        this.retainedFields = retainedFields != null ? retainedFields : new LinkedHashMap<>();
    }

    public Map<String, String> getSurvivorshipRules() { return survivorshipRules; }
    public void setSurvivorshipRules(Map<String, String> survivorshipRules) {
        this.survivorshipRules = survivorshipRules != null ? survivorshipRules : new LinkedHashMap<>();
    }

    public Map<String, Object> getUserOverrides() { return userOverrides; }
    public void setUserOverrides(Map<String, Object> userOverrides) {
        this.userOverrides = userOverrides != null ? userOverrides : new LinkedHashMap<>();
    }

    public List<Map<String, Object>> getCleanupItems() { return cleanupItems; }
    public void setCleanupItems(List<Map<String, Object>> cleanupItems) {
        this.cleanupItems = cleanupItems != null ? cleanupItems : new ArrayList<>();
    }

    public Map<String, Map<String, String>> getExpectedOriginalValues() { return expectedOriginalValues; }
    public void setExpectedOriginalValues(Map<String, Map<String, String>> expectedOriginalValues) {
        this.expectedOriginalValues = expectedOriginalValues != null ? expectedOriginalValues : new LinkedHashMap<>();
    }

    public Map<String, String> getRecordVersions() { return recordVersions; }
    public void setRecordVersions(Map<String, String> recordVersions) {
        this.recordVersions = recordVersions != null ? recordVersions : new LinkedHashMap<>();
    }

    public List<String> getRequiredPermissions() { return requiredPermissions; }
    public void setRequiredPermissions(List<String> requiredPermissions) {
        this.requiredPermissions = requiredPermissions != null ? requiredPermissions : new ArrayList<>();
    }

    public String getExecutedAt() { return executedAt; }
    public void setExecutedAt(String executedAt) { this.executedAt = executedAt; }

    public Map<String, Object> getExecutionResult() { return executionResult; }
    public void setExecutionResult(Map<String, Object> executionResult) {
        this.executionResult = executionResult != null ? executionResult : new LinkedHashMap<>();
    }

    public String getErrorMessage() { return errorMessage; }
    public void setErrorMessage(String errorMessage) { this.errorMessage = errorMessage; }

    public boolean isRolledBack() { return rolledBack; }
    public void setRolledBack(boolean rolledBack) { this.rolledBack = rolledBack; }

    public String getSource() { return source; }
    public void setSource(String source) { this.source = source; }

    public String getTransactionId() { return transactionId != null ? transactionId : proposalId; }
    public void setTransactionId(String transactionId) { this.transactionId = transactionId; }

    public String getTitle() { return title; }
    public void setTitle(String title) { this.title = title; }

    public String getDescription() { return description; }
    public void setDescription(String description) { this.description = description; }

    public String getPriority() { return priority != null ? priority : "MEDIUM"; }
    public void setPriority(String priority) { this.priority = priority; }

    public String getSeverity() { return severity != null ? severity : "MEDIUM"; }
    public void setSeverity(String severity) { this.severity = severity; }

    public void recordExecutionSuccess(String txId) {
        this.status = ProposalLifecycleStatus.EXECUTED;
        this.executedAt = Instant.now().toString();
        this.rolledBack = false;
        if (txId != null) this.transactionId = txId;
    }

    public void recordExecutionFailure(String error) {
        this.status = ProposalLifecycleStatus.FAILED;
        this.errorMessage = error;
        this.rolledBack = true;
    }

    /**
     * Serialization to JSON string for REST responses.
     */
    public String toJson() {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"proposalId\":\"").append(escape(proposalId)).append("\",");
        sb.append("\"orgId\":").append(orgId != null ? "\"" + escape(orgId) + "\"" : "null").append(",");
        sb.append("\"transactionId\":\"").append(escape(getTransactionId())).append("\",");
        sb.append("\"proposalType\":\"").append(proposalType != null ? proposalType.name() : "").append("\",");
        sb.append("\"sObjectType\":\"").append(escape(sObjectType)).append("\",");
        sb.append("\"status\":\"").append(getStatus().name()).append("\",");
        sb.append("\"title\":\"").append(escape(title != null ? title : (proposalType == ProposalType.DUPLICATE_MERGE ? "Merge " + (sObjectType != null ? sObjectType : "Record") + " Duplicates" : "Clean " + (sObjectType != null ? sObjectType : "Record") + " Quality Issues"))).append("\",");
        sb.append("\"description\":\"").append(escape(description != null ? description : "")).append("\",");
        sb.append("\"priority\":\"").append(escape(getPriority())).append("\",");
        sb.append("\"severity\":\"").append(escape(getSeverity())).append("\",");
        sb.append("\"createdAt\":\"").append(createdAt != null ? createdAt : "").append("\",");
        sb.append("\"expiresAt\":\"").append(expiresAt != null ? expiresAt : "").append("\",");
        sb.append("\"ttlMinutes\":").append(ttlMinutes).append(",");
        sb.append("\"isExpired\":").append(isExpired()).append(",");
        sb.append("\"userApproved\":").append(userApproved).append(",");
        sb.append("\"approvedAt\":").append(approvedAt != null ? "\"" + escape(approvedAt) + "\"" : "null").append(",");
        sb.append("\"approvedBy\":").append(approvedBy != null ? "\"" + escape(approvedBy) + "\"" : "null").append(",");
        sb.append("\"approvalToken\":").append(approvalToken != null ? "\"" + escape(approvalToken) + "\"" : "null").append(",");
        sb.append("\"approvalNotes\":").append(approvalNotes != null ? "\"" + escape(approvalNotes) + "\"" : "null").append(",");
        sb.append("\"masterRecordId\":").append(masterRecordId != null ? "\"" + escape(masterRecordId) + "\"" : "null").append(",");
        sb.append("\"masterRecordName\":").append(masterRecordName != null ? "\"" + escape(masterRecordName) + "\"" : "null").append(",");
        sb.append("\"mergeStrategy\":").append(mergeStrategy != null ? "\"" + escape(mergeStrategy) + "\"" : "null").append(",");

        // Secondary Record IDs
        sb.append("\"secondaryRecordIds\":[");
        for (int i = 0; i < secondaryRecordIds.size(); i++) {
            sb.append("\"").append(escape(secondaryRecordIds.get(i))).append("\"");
            if (i < secondaryRecordIds.size() - 1) sb.append(",");
        }
        sb.append("],");

        // Secondary Record Names
        sb.append("\"secondaryRecordNames\":[");
        for (int i = 0; i < secondaryRecordNames.size(); i++) {
            sb.append("\"").append(escape(secondaryRecordNames.get(i))).append("\"");
            if (i < secondaryRecordNames.size() - 1) sb.append(",");
        }
        sb.append("],");

        // Retained Fields
        sb.append("\"retainedFields\":{");
        int rfi = 0;
        for (Map.Entry<String, String> rf : retainedFields.entrySet()) {
            if (rfi++ > 0) sb.append(",");
            sb.append("\"").append(escape(rf.getKey())).append("\":\"").append(escape(rf.getValue())).append("\"");
        }
        sb.append("},");

        // Required permissions
        sb.append("\"requiredPermissions\":[");
        for (int i = 0; i < requiredPermissions.size(); i++) {
            sb.append("\"").append(escape(requiredPermissions.get(i))).append("\"");
            if (i < requiredPermissions.size() - 1) sb.append(",");
        }
        sb.append("],");

        // Cleanup items
        sb.append("\"cleanupItemsCount\":").append(cleanupItems.size()).append(",");
        sb.append("\"cleanupItems\":[");
        for (int i = 0; i < cleanupItems.size(); i++) {
            Map<String, Object> ci = cleanupItems.get(i);
            sb.append("{");
            int cii = 0;
            for (Map.Entry<String, Object> cie : ci.entrySet()) {
                if (cii++ > 0) sb.append(",");
                sb.append("\"").append(escape(cie.getKey())).append("\":");
                if (cie.getValue() == null) {
                    sb.append("null");
                } else if (cie.getValue() instanceof Boolean || cie.getValue() instanceof Number) {
                    sb.append(cie.getValue());
                } else {
                    sb.append("\"").append(escape(String.valueOf(cie.getValue()))).append("\"");
                }
            }
            sb.append("}");
            if (i < cleanupItems.size() - 1) sb.append(",");
        }
        sb.append("],");

        sb.append("\"rolledBack\":").append(rolledBack).append(",");
        sb.append("\"source\":\"").append(escape(source)).append("\"");

        if (errorMessage != null) {
            sb.append(",\"errorMessage\":\"").append(escape(errorMessage)).append("\"");
        }
        if (executedAt != null) {
            sb.append(",\"executedAt\":\"").append(escape(executedAt)).append("\"");
        }

        sb.append("}");
        return sb.toString();
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\")
                .replace("\"", "\\\"")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
                .replace("\t", "\\t");
    }
}
