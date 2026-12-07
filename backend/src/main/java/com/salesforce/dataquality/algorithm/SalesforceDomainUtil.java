package com.salesforce.dataquality.algorithm;

import java.net.URI;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Utility for parsing and identifying Salesforce URLs, hostnames, environments, and My Domain tokens.
 * Supports Production, Sandbox, Developer Edition, and Lightning Experience domains.
 */
public final class SalesforceDomainUtil {

    private static final Pattern SANDBOX_CS_PATTERN = Pattern.compile("(?i)^[a-z0-9-]+\\.cs[0-9]+(\\.my)?\\.(salesforce|force)\\.com$");
    private static final Pattern SUBDOMAIN_PATTERN = Pattern.compile("(?i)^https?://([^/:]+)");

    private SalesforceDomainUtil() {}

    /**
     * Determines whether a hostname belongs to a known Salesforce domain.
     */
    public static boolean isSalesforceDomain(String hostname) {
        if (hostname == null || hostname.trim().isEmpty()) {
            return false;
        }
        String h = hostname.trim().toLowerCase(Locale.ROOT);
        return h.endsWith(".salesforce.com") ||
               h.endsWith(".force.com") ||
               h.endsWith(".cloudforce.com") ||
               h.endsWith(".salesforce-setup.com");
    }

    /**
     * Classifies environment into PRODUCTION, SANDBOX, or DEVELOPER.
     */
    public static String classifyEnvironment(String hostname) {
        if (hostname == null || hostname.trim().isEmpty()) {
            return "PRODUCTION";
        }
        String h = hostname.trim().toLowerCase(Locale.ROOT);

        // Strip protocol/path if full URL was passed
        if (h.startsWith("http://") || h.startsWith("https://")) {
            try {
                URI uri = URI.create(h);
                if (uri.getHost() != null) {
                    h = uri.getHost().toLowerCase(Locale.ROOT);
                }
            } catch (Exception ignored) {}
        }

        if (h.equals("test.salesforce.com") ||
            h.contains(".sandbox.") ||
            h.contains("--") || // Standard Salesforce sandbox naming convention: org--sandbox
            SANDBOX_CS_PATTERN.matcher(h).matches()) {
            return "SANDBOX";
        }

        if (h.contains(".develop.") || h.contains("dev-ed") || h.contains("trailblaze") || h.contains("developer")) {
            return "DEVELOPER";
        }

        return "PRODUCTION";
    }

    /**
     * Classifies environment into PRODUCTION, SANDBOX, or DEVELOPER taking into account
     * explicit Salesforce orgType (e.g. "Developer Edition", "Enterprise Edition") and isSandbox flag.
     */
    public static String classifyEnvironment(String hostname, String orgType, Boolean isSandbox) {
        if (Boolean.TRUE.equals(isSandbox)) {
            return "SANDBOX";
        }
        if (orgType != null) {
            String ot = orgType.toLowerCase(Locale.ROOT);
            if (ot.contains("developer") || ot.contains("dev edition")) {
                return "DEVELOPER";
            }
            if (ot.contains("sandbox")) {
                return "SANDBOX";
            }
        }
        return classifyEnvironment(hostname);
    }

    /**
     * Extracts the My Domain prefix from a hostname or instance URL.
     * E.g. "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com" -> "orgfarm-6487ad66d9-dev-ed"
     * E.g. "acme--qa.sandbox.lightning.force.com" -> "acme--qa"
     */
    public static String extractMyDomain(String urlOrHostname) {
        if (urlOrHostname == null || urlOrHostname.trim().isEmpty()) {
            return null;
        }
        String h = urlOrHostname.trim();
        Matcher m = SUBDOMAIN_PATTERN.matcher(h);
        if (m.find()) {
            h = m.group(1);
        }
        h = h.toLowerCase(Locale.ROOT);

        // Remove port if present
        int colonIdx = h.indexOf(':');
        if (colonIdx > 0) {
            h = h.substring(0, colonIdx);
        }

        if (!isSalesforceDomain(h)) {
            return null;
        }

        // Generic login hosts do not have a My Domain prefix
        if (h.equals("login.salesforce.com") || h.equals("test.salesforce.com")) {
            return null;
        }

        // Split by dots and extract the first token
        String[] parts = h.split("\\.");
        if (parts.length > 0 && !parts[0].isEmpty()) {
            return parts[0];
        }
        return null;
    }

    /**
     * Determines whether a given browser hostname belongs to the same org as an authorized instance URL.
     */
    public static boolean matchesOrg(String hostname, String instanceUrl) {
        if (hostname == null || instanceUrl == null) {
            return false;
        }
        String h = hostname.trim().toLowerCase(Locale.ROOT);
        String inst = instanceUrl.trim().toLowerCase(Locale.ROOT);

        // Strip URI protocol from instanceUrl
        if (inst.startsWith("http://") || inst.startsWith("https://")) {
            try {
                URI uri = URI.create(inst);
                if (uri.getHost() != null) {
                    inst = uri.getHost().toLowerCase(Locale.ROOT);
                }
            } catch (Exception ignored) {}
        }

        // Exact match
        if (h.equals(inst)) {
            return true;
        }

        // Compare My Domain prefixes
        String myDomain1 = extractMyDomain(h);
        String myDomain2 = extractMyDomain(inst);
        if (myDomain1 != null && myDomain2 != null && myDomain1.equalsIgnoreCase(myDomain2)) {
            // Ensure environments are compatible (don't mix sandbox with production of same name)
            String env1 = classifyEnvironment(h);
            String env2 = classifyEnvironment(inst);
            return env1.equals(env2);
        }

        return false;
    }

    /**
     * Normalizes 15-character or 18-character Salesforce Org IDs to canonical 15-character prefix.
     */
    public static String canonicalOrgId(String orgId) {
        if (orgId == null || orgId.trim().isEmpty()) {
            return null;
        }
        String cleaned = orgId.trim();
        if (cleaned.length() >= 15) {
            return cleaned.substring(0, 15);
        }
        return cleaned;
    }

    /**
     * Checks if two Org IDs refer to the same Salesforce organization.
     */
    public static boolean isSameOrg(String orgId1, String orgId2) {
        if (orgId1 == null || orgId2 == null) {
            return false;
        }
        String c1 = canonicalOrgId(orgId1);
        String c2 = canonicalOrgId(orgId2);
        return c1 != null && c1.equalsIgnoreCase(c2);
    }
}
