package com.salesforce.dataquality.algorithm;

import java.util.HashMap;
import java.util.Map;

/**
 * Non-destructive email domain typo advisor.
 * Strictly produces suggestions - NEVER silently modifies or replaces email addresses.
 */
public class EmailDomainAdvisor {

    private static final Map<String, String> COMMON_TYPO_MAP = new HashMap<>();

    static {
        // Common domain typos mapped to canonical providers
        COMMON_TYPO_MAP.put("gmai.com", "gmail.com");
        COMMON_TYPO_MAP.put("gmaill.com", "gmail.com");
        COMMON_TYPO_MAP.put("gmial.com", "gmail.com");
        COMMON_TYPO_MAP.put("gamil.com", "gmail.com");
        COMMON_TYPO_MAP.put("hotmial.com", "hotmail.com");
        COMMON_TYPO_MAP.put("hotmaill.com", "hotmail.com");
        COMMON_TYPO_MAP.put("yaho.com", "yahoo.com");
        COMMON_TYPO_MAP.put("yahooo.com", "yahoo.com");
        COMMON_TYPO_MAP.put("outlok.com", "outlook.com");
        COMMON_TYPO_MAP.put("outloo.com", "outlook.com");
    }

    public static class Advice {
        private final boolean typoDetected;
        private final String originalEmail;
        private final String suggestedEmail;
        private final String originalDomain;
        private final String suggestedDomain;
        private final String advisoryNote;

        public Advice(boolean typoDetected, String originalEmail, String suggestedEmail,
                      String originalDomain, String suggestedDomain, String advisoryNote) {
            this.typoDetected = typoDetected;
            this.originalEmail = originalEmail;
            this.suggestedEmail = suggestedEmail;
            this.originalDomain = originalDomain;
            this.suggestedDomain = suggestedDomain;
            this.advisoryNote = advisoryNote;
        }

        public boolean isTypoDetected() { return typoDetected; }
        public String getOriginalEmail() { return originalEmail; }
        public String getSuggestedEmail() { return suggestedEmail; }
        public String getOriginalDomain() { return originalDomain; }
        public String getSuggestedDomain() { return suggestedDomain; }
        public String getAdvisoryNote() { return advisoryNote; }
    }

    public static Advice inspect(String rawEmail) {
        if (rawEmail == null || rawEmail.trim().isEmpty()) {
            return new Advice(false, rawEmail, null, null, null, "Email is blank");
        }

        String email = rawEmail.trim();
        int atIndex = email.lastIndexOf('@');
        if (atIndex <= 0 || atIndex == email.length() - 1) {
            return new Advice(false, email, null, null, null, "Malformed email format");
        }

        String localPart = email.substring(0, atIndex);
        String domainPart = email.substring(atIndex + 1).toLowerCase();

        if (COMMON_TYPO_MAP.containsKey(domainPart)) {
            String canonicalDomain = COMMON_TYPO_MAP.get(domainPart);
            String suggested = localPart + "@" + canonicalDomain;
            return new Advice(
                    true,
                    email,
                    suggested,
                    domainPart,
                    canonicalDomain,
                    "Suggested domain correction: @" + canonicalDomain + " (detected typo: @" + domainPart + ")"
            );
        }

        return new Advice(false, email, null, domainPart, null, "No domain typo detected");
    }
}
