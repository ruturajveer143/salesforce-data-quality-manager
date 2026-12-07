package com.salesforce.dataquality.fixtures;

import com.salesforce.dataquality.service.OAuthTokenStorage;

import java.util.*;

/**
 * Predefined, clearly identified Mock Salesforce Org Fixtures for Multi-Org Architecture verification.
 *
 * Mandatory Rules:
 * 1. Mock orgs are NEVER presented as real connected Salesforce orgs.
 * 2. Every fixture is explicitly tagged with isMock = true and display name prefix "[FIXTURE]".
 * 3. Never attempts actual network connections to Salesforce servers.
 * 4. Enables 100% rigorous multi-org switching, token isolation, and cache boundary testing
 *    without requiring the user to purchase or configure additional Salesforce orgs.
 */
public final class MockOrgFixtures {

    public static final String FIXTURE_SANDBOX_ORG_ID = "00D900000001SBOXAAA";
    public static final String FIXTURE_SANDBOX_NAME = "[FIXTURE] Acme Enterprise Full Sandbox (CS88)";
    public static final String FIXTURE_SANDBOX_INSTANCE = "https://acme-ent--cs88.sandbox.my.salesforce.com";
    public static final String FIXTURE_SANDBOX_ENV = "SANDBOX";
    public static final String FIXTURE_SANDBOX_MY_DOMAIN = "acme-ent--cs88";
    public static final String FIXTURE_SANDBOX_USER_ID = "005900000001SBUSER";
    public static final String FIXTURE_SANDBOX_USERNAME = "admin@acme-ent.sandbox.com";

    public static final String FIXTURE_PROD_ORG_ID = "00D800000002PRODAAA";
    public static final String FIXTURE_PROD_NAME = "[FIXTURE] Global Corp EMEA Production (EU44)";
    public static final String FIXTURE_PROD_INSTANCE = "https://global-emea.my.salesforce.com";
    public static final String FIXTURE_PROD_ENV = "PRODUCTION";
    public static final String FIXTURE_PROD_MY_DOMAIN = "global-emea";
    public static final String FIXTURE_PROD_USER_ID = "005800000002PRUSER";
    public static final String FIXTURE_PROD_USERNAME = "admin@emea.globalcorp.com";

    private MockOrgFixtures() {}

    /**
     * Checks if a given Org ID belongs to a known test mock fixture.
     */
    public static boolean isMockOrg(String orgId) {
        if (orgId == null) return false;
        String trimmed = orgId.trim();
        return trimmed.startsWith("00D900000001SBOX")
                || trimmed.startsWith("00D800000002PROD")
                || trimmed.equalsIgnoreCase("00D000000000001AAA")
                || trimmed.contains("MOCK")
                || trimmed.contains("FIXTURE");
    }

    /**
     * Creates an OrgAuthorization representing a simulated Full Sandbox.
     */
    public static OAuthTokenStorage.OrgAuthorization createSandboxFixture(OAuthTokenStorage storage) {
        OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(
                FIXTURE_SANDBOX_ORG_ID, FIXTURE_SANDBOX_INSTANCE, FIXTURE_SANDBOX_ENV);
        auth.setOrgName(FIXTURE_SANDBOX_NAME);
        auth.setUserId(FIXTURE_SANDBOX_USER_ID);
        auth.setUsername(FIXTURE_SANDBOX_USERNAME);
        auth.setVerifiedApiVersion("REST v60.0 [Simulated]");
        auth.setMock(true);
        if (storage != null) {
            auth.setEncryptedRefreshToken(storage.encrypt("mock_refresh_token_sandbox_cs88_secure_99182"));
        }
        return auth;
    }

    /**
     * Creates an OrgAuthorization representing a simulated secondary Production Org.
     */
    public static OAuthTokenStorage.OrgAuthorization createEmeaProdFixture(OAuthTokenStorage storage) {
        OAuthTokenStorage.OrgAuthorization auth = new OAuthTokenStorage.OrgAuthorization(
                FIXTURE_PROD_ORG_ID, FIXTURE_PROD_INSTANCE, FIXTURE_PROD_ENV);
        auth.setOrgName(FIXTURE_PROD_NAME);
        auth.setUserId(FIXTURE_PROD_USER_ID);
        auth.setUsername(FIXTURE_PROD_USERNAME);
        auth.setVerifiedApiVersion("REST v60.0 [Simulated]");
        auth.setMock(true);
        if (storage != null) {
            auth.setEncryptedRefreshToken(storage.encrypt("mock_refresh_token_emea_prod_secure_77142"));
        }
        return auth;
    }

    /**
     * Returns metadata for all available test fixtures.
     */
    public static List<Map<String, Object>> getFixtureDefinitions() {
        List<Map<String, Object>> list = new ArrayList<>();

        Map<String, Object> sb = new LinkedHashMap<>();
        sb.put("orgId", FIXTURE_SANDBOX_ORG_ID);
        sb.put("orgName", FIXTURE_SANDBOX_NAME);
        sb.put("instanceUrl", FIXTURE_SANDBOX_INSTANCE);
        sb.put("environment", FIXTURE_SANDBOX_ENV);
        sb.put("myDomain", FIXTURE_SANDBOX_MY_DOMAIN);
        sb.put("userId", FIXTURE_SANDBOX_USER_ID);
        sb.put("username", FIXTURE_SANDBOX_USERNAME);
        sb.put("isMock", true);
        sb.put("isFixture", true);
        sb.put("description", "Simulated Salesforce Full Sandbox for multi-org switching and sandbox-specific logic verification.");
        list.add(sb);

        Map<String, Object> pr = new LinkedHashMap<>();
        pr.put("orgId", FIXTURE_PROD_ORG_ID);
        pr.put("orgName", FIXTURE_PROD_NAME);
        pr.put("instanceUrl", FIXTURE_PROD_INSTANCE);
        pr.put("environment", FIXTURE_PROD_ENV);
        pr.put("myDomain", FIXTURE_PROD_MY_DOMAIN);
        pr.put("userId", FIXTURE_PROD_USER_ID);
        pr.put("username", FIXTURE_PROD_USERNAME);
        pr.put("isMock", true);
        pr.put("isFixture", true);
        pr.put("description", "Simulated Secondary Salesforce Production Org for multi-org token isolation and cache boundary testing.");
        list.add(pr);

        return list;
    }
}
