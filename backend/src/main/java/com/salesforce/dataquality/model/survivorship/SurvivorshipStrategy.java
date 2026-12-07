package com.salesforce.dataquality.model.survivorship;

/**
 * Field-level survivorship strategies for duplicate record merge operations.
 * Governs which record's value survives on the consolidated master record.
 */
public enum SurvivorshipStrategy {

    /**
     * Preserves the existing master record's value regardless of secondary records.
     * Default safe strategy.
     */
    KEEP_MASTER_VALUE("Keep Master Value", "Retains the master record's current value"),

    /**
     * If the master record's field is null or blank, adopts the first available non-empty value
     * from secondary duplicate records.
     */
    USE_NON_EMPTY_VALUE("Use Non-Empty Value", "Fills blank master fields from duplicate records"),

    /**
     * Evaluates values across all participating records and adopts the most complete
     * (longest and most informative non-placeholder) value.
     */
    MOST_COMPLETE_VALUE("Most Complete Value", "Selects the longest and most informative value"),

    /**
     * Adopts the value from the record with the most recent LastModifiedDate (or CreatedDate).
     */
    NEWEST_VALUE("Newest Record Value", "Selects the value from the most recently updated record"),

    /**
     * Adopts the value from the record with the oldest CreatedDate (earliest created).
     */
    OLDEST_VALUE("Oldest Record Value", "Selects the value from the earliest created record"),

    /**
     * User explicitly selected a specific duplicate record's value or entered a manual override value.
     */
    USER_SELECTED_VALUE("User Selected Value", "Explicit user override from a chosen record or manual entry");

    private final String displayName;
    private final String description;

    SurvivorshipStrategy(String displayName, String description) {
        this.displayName = displayName;
        this.description = description;
    }

    public String getDisplayName() {
        return displayName;
    }

    public String getDescription() {
        return description;
    }

    public static SurvivorshipStrategy fromString(String text) {
        if (text == null || text.trim().isEmpty()) {
            return KEEP_MASTER_VALUE;
        }
        String normalized = text.trim().toUpperCase().replace("-", "_").replace(" ", "_");
        for (SurvivorshipStrategy s : values()) {
            if (s.name().equalsIgnoreCase(normalized)) {
                return s;
            }
        }
        return KEEP_MASTER_VALUE;
    }
}
