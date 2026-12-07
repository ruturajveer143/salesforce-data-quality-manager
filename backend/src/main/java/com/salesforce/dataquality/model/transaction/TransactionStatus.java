package com.salesforce.dataquality.model.transaction;

/**
 * Strict state machine lifecycle statuses for merge transactions.
 */
public enum TransactionStatus {

    /**
     * Initial draft state prior to generating full preview.
     */
    DRAFT,

    /**
     * Preview has been generated with field survivorship decisions and child record impacts.
     */
    PREVIEWED,

    /**
     * Preview has been reviewed and requires explicit user confirmation.
     */
    PENDING_CONFIRMATION,

    /**
     * Execution has started and is currently processing.
     */
    IN_PROGRESS,

    /**
     * Terminal state: Merge operation completed successfully with all updates and reparenting.
     */
    SUCCESS,

    /**
     * Terminal state: Merge operation failed or was rolled back due to error.
     */
    FAILED,

    /**
     * Terminal state: Some records or fields updated successfully but errors occurred on others.
     */
    PARTIALLY_COMPLETED,

    /**
     * Terminal state: Merge proposal was cancelled or rejected by the user.
     */
    CANCELLED;

    /**
     * Checks if this status is a terminal state.
     */
    public boolean isTerminal() {
        return this == SUCCESS || this == FAILED || this == PARTIALLY_COMPLETED || this == CANCELLED;
    }

    /**
     * Validates if transition to the target status is allowed.
     */
    public boolean canTransitionTo(TransactionStatus target) {
        if (target == null) return false;
        if (this == target) return true;
        if (isTerminal()) return false; // Terminal states cannot transition

        switch (this) {
            case DRAFT:
                return target == PREVIEWED || target == CANCELLED;
            case PREVIEWED:
                return target == PENDING_CONFIRMATION || target == IN_PROGRESS || target == CANCELLED;
            case PENDING_CONFIRMATION:
                return target == IN_PROGRESS || target == CANCELLED;
            case IN_PROGRESS:
                return target == SUCCESS || target == FAILED || target == PARTIALLY_COMPLETED;
            default:
                return false;
        }
    }
}
