package com.salesforce.dataquality.algorithm;

/**
 * Region-aware phone normalization.
 * Strictly adheres to the rule: DO NOT automatically guess missing country codes.
 * Requires an explicit country code or user-configured regional policy.
 */
public class RegionalPhoneNormalizer {

    public enum Status {
        NORMALIZED,
        ALREADY_NORMALIZED,
        UNRESOLVED_COUNTRY_CODE,
        INVALID_FORMAT
    }

    public static class Result {
        private final Status status;
        private final String originalValue;
        private final String normalizedValue;
        private final String regionCode;
        private final String message;

        public Result(Status status, String originalValue, String normalizedValue, String regionCode, String message) {
            this.status = status;
            this.originalValue = originalValue;
            this.normalizedValue = normalizedValue;
            this.regionCode = regionCode;
            this.message = message;
        }

        public Status getStatus() { return status; }
        public String getOriginalValue() { return originalValue; }
        public String getNormalizedValue() { return normalizedValue; }
        public String getRegionCode() { return regionCode; }
        public String getMessage() { return message; }
    }

    /**
     * Normalizes a phone number using strict regional rules.
     *
     * @param rawPhone Raw phone string from Salesforce
     * @param defaultRegion Configured regional setting (e.g., "US", "GB", "IN")
     * @param enforceExplicitCountryCode If true, rejects numbers missing an explicit '+' prefix
     */
    public static Result normalize(String rawPhone, String defaultRegion, boolean enforceExplicitCountryCode) {
        if (rawPhone == null || rawPhone.trim().isEmpty()) {
            return new Result(Status.INVALID_FORMAT, rawPhone, null, null, "Phone number is empty");
        }

        String trimmed = rawPhone.trim();
        String digitsOnly = trimmed.replaceAll("[^0-9]", "");

        if (digitsOnly.length() < 7 || digitsOnly.length() > 15) {
            return new Result(Status.INVALID_FORMAT, trimmed, null, null,
                    "Invalid digit count: " + digitsOnly.length() + " (expected 7 to 15 digits)");
        }

        boolean hasExplicitPlus = trimmed.startsWith("+");

        // Case 1: Explicit '+' Country Code present
        if (hasExplicitPlus) {
            if (digitsOnly.startsWith("1") && digitsOnly.length() == 11) {
                // North American Numbering Plan (+1)
                String area = digitsOnly.substring(1, 4);
                String prefix = digitsOnly.substring(4, 7);
                String line = digitsOnly.substring(7);
                String formatted = String.format("+1 (%s) %s-%s", area, prefix, line);
                return new Result(formatted.equals(trimmed) ? Status.ALREADY_NORMALIZED : Status.NORMALIZED,
                        trimmed, formatted, "US/CA", "Standardized with explicit +1 country code");
            }
            if (digitsOnly.startsWith("44")) {
                String ukDigits = digitsOnly;
                if (ukDigits.startsWith("440")) {
                    ukDigits = "44" + ukDigits.substring(3);
                }
                if (ukDigits.length() >= 11 && ukDigits.length() <= 12) {
                    // UK (+44)
                    String formatted = "+44 " + ukDigits.substring(2);
                    return new Result(formatted.equals(trimmed) ? Status.ALREADY_NORMALIZED : Status.NORMALIZED,
                            trimmed, formatted, "GB", "Standardized with explicit +44 country code");
                }
            }
            if (digitsOnly.startsWith("91")) {
                String inDigits = digitsOnly;
                if (inDigits.startsWith("910") && inDigits.length() == 13) {
                    inDigits = "91" + inDigits.substring(3);
                }
                if (inDigits.length() == 12) {
                    // India (+91)
                    String formatted = "+91 " + inDigits.substring(2, 7) + " " + inDigits.substring(7);
                    return new Result(formatted.equals(trimmed) ? Status.ALREADY_NORMALIZED : Status.NORMALIZED,
                            trimmed, formatted, "IN", "Standardized with explicit +91 country code");
                }
            }

            // General international format retention
            String formatted = "+" + digitsOnly;
            return new Result(formatted.equals(trimmed) ? Status.ALREADY_NORMALIZED : Status.NORMALIZED,
                    trimmed, formatted, "INTL", "Standardized to E.164 format");
        }

        // Case 2: No explicit '+' prefix and enforcement is active -> DO NOT GUESS
        if (enforceExplicitCountryCode) {
            return new Result(Status.UNRESOLVED_COUNTRY_CODE, trimmed, null, null,
                    "Missing explicit country code (+) and strict country code enforcement is active. Not guessing.");
        }

        // Case 3: Regional policy resolution
        if (defaultRegion != null && !defaultRegion.trim().isEmpty()) {
            String region = defaultRegion.trim().toUpperCase();
            if (("US".equals(region) || "CA".equals(region)) && digitsOnly.length() == 10) {
                String area = digitsOnly.substring(0, 3);
                String prefix = digitsOnly.substring(3, 6);
                String line = digitsOnly.substring(6);
                String formatted = String.format("+1 (%s) %s-%s", area, prefix, line);
                return new Result(Status.NORMALIZED, trimmed, formatted, region,
                        "Applied configured default region (" + region + ")");
            }
            if ("GB".equals(region) && (digitsOnly.length() == 10 || digitsOnly.length() == 11)) {
                String localDigits = digitsOnly.startsWith("0") ? digitsOnly.substring(1) : digitsOnly;
                String formatted = "+44 " + localDigits;
                return new Result(Status.NORMALIZED, trimmed, formatted, region,
                        "Applied configured default region (" + region + ")");
            }
            if ("IN".equals(region) && (digitsOnly.length() == 10 || (digitsOnly.length() == 11 && digitsOnly.startsWith("0")))) {
                String localDigits = digitsOnly.startsWith("0") ? digitsOnly.substring(1) : digitsOnly;
                if (localDigits.length() == 10) {
                    String formatted = "+91 " + localDigits.substring(0, 5) + " " + localDigits.substring(5);
                    return new Result(Status.NORMALIZED, trimmed, formatted, region,
                            "Applied configured default region (" + region + ")");
                }
            }
        }

        // Unresolved: do not guess
        return new Result(Status.UNRESOLVED_COUNTRY_CODE, trimmed, null, null,
                "Phone lacks country code and does not match configured regional policy (" + defaultRegion + "). Not guessing.");
    }
}
