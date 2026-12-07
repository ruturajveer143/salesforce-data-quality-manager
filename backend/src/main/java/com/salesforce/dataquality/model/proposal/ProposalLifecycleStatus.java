package com.salesforce.dataquality.model.proposal;

/**
 * Strict state machine lifecycle statuses for approval-gated proposals.
 * Lifecycle: ANALYZE -> PROPOSE -> PREVIEW -> APPROVE -> EXECUTE -> AUDIT
 */
public enum ProposalLifecycleStatus {

    /**
     * Data quality issue or duplicate cluster analyzed.
     */
    ANALYZED,

    /**
     * Formal proposal created with record snapshot and expiration timer.
     */
    PROPOSED,

    /**
     * User has previewed the survivorship, diffs, and impacts.
     */
    PREVIEWED,

    /**
     * Explicit user approval granted with signature/token.
     */
    APPROVED,

    /**
     * Execution transaction is currently in progress.
     */
    EXECUTING,

    /**
     * Terminal state: Execution succeeded and audit logged.
     */
    EXECUTED,

    /**
     * Terminal state: Execution failed and state rolled back.
     */
    FAILED,

    /**
     * Terminal state: Proposal was explicitly rejected by the user.
     */
    REJECTED,

    /**
     * Terminal state: Proposal was cancelled or dismissed.
     */
    CANCELLED,

    /**
     * Terminal state: Proposal expired before execution approval.
     */
    EXPIRED;

    /**
     * Checks if this status is terminal (cannot transition further).
     */
    public boolean isTerminal() {
        return this == EXECUTED || this == FAILED || this == REJECTED || this == CANCELLED || this == EXPIRED;
    }

    /**
     * Validates whether transition to target status is permitted.
     */
    public boolean canTransitionTo(ProposalLifecycleStatus target) {
        if (target == null) return false;
        if (this == target) return true;
        if (isTerminal()) return false;

        switch (this) {
            case ANALYZED:
                return target == PROPOSED || target == CANCELLED;
            case PROPOSED:
                return target == PREVIEWED || target == APPROVED || target == REJECTED || target == CANCELLED || target == EXPIRED;
            case PREVIEWED:
                return target == APPROVED || target == REJECTED || target == CANCELLED || target == EXPIRED;
            case APPROVED:
                return target == EXECUTING || target == CANCELLED || target == EXPIRED;
            case EXECUTING:
                return target == EXECUTED || target == FAILED;
            default:
                return false;
        }
    }
}
