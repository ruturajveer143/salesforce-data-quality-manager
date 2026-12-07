package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.OAuthTokenStorage;
import com.salesforce.dataquality.service.SalesforceLiveRecordService;
import com.salesforce.dataquality.service.SalesforceOAuthService;

import java.util.Map;

/**
 * Initializes and verifies Production OAuth 2.0 PKCE / Refresh Token integration
 * without exposing tokens in logs or console output.
 */
public class ProductionOAuthInitializer {

    public static void main(String[] args) {
        try {
            String refreshToken = System.getenv("SF_REFRESH_TOKEN");
            if (refreshToken == null || refreshToken.trim().isEmpty()) {
                if (args.length > 0 && args[0] != null && !args[0].isBlank()) {
                    refreshToken = args[0].trim();
                }
            }

            if (refreshToken == null || refreshToken.trim().isEmpty()) {
                System.err.println("[ERROR] SF_REFRESH_TOKEN not provided.");
                System.exit(1);
            }

            String instanceUrl = "https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com";
            String orgId = "00Dak000018GKPAEA4";
            String userId = "005ak00000et7cvAAA";
            String username = "vruturaj633+demo.aec0fefa22ee@agentforce.com";

            // 1. Configure OAuthConfig
            OAuthConfig config = new OAuthConfig();
            config.setClientId("PlatformCLI");
            config.setLoginEnv("PRODUCTION");
            config.saveConfiguration();
            System.out.println("  [PASS] OAuthConfig updated (PlatformCLI / PRODUCTION).");

            // 2. Encrypt & store refresh token with AES-256-GCM
            OAuthTokenStorage storage = new OAuthTokenStorage();
            storage.storeRefreshToken(refreshToken, instanceUrl, orgId, userId);
            System.out.println("  [PASS] Refresh token securely encrypted and stored (AES-256-GCM).");

            // 3. Test Refresh & Read-only API verification
            SalesforceOAuthService oauthService = new SalesforceOAuthService(config, storage);
            Map<String, Object> refreshResult = oauthService.refreshAccessToken();
            System.out.println("  [PASS] OAuth token refresh successful: " + refreshResult.get("status"));
            System.out.println("  [PASS] Connected instance: " + refreshResult.get("instanceUrl"));

            // 4. Test Live Record Service describe & query
            SalesforceLiveRecordService liveService = new SalesforceLiveRecordService(oauthService);
            var describeGlobal = liveService.fetchDescribeGlobal(true);
            System.out.printf("  [PASS] Describe Global retrieved: %d queryable sObjects%n", describeGlobal.size());

            var accessibleFields = liveService.getAccessibleFields("Account");
            System.out.printf("  [PASS] Account accessible fields retrieved: %s%n", accessibleFields);

            var liveBatch = liveService.queryRecordsPage("Account", 1, "FIRST", 20);
            System.out.printf("  [PASS] Live Account query retrieved %s records (total in org: %s)%n",
                    liveBatch.get("totalReturned"), liveBatch.get("totalSize"));

            // 5. Test Live Analysis
            var analysis = liveService.analyzeLiveRecords("Account", "US", false);
            System.out.printf("  [PASS] Live Data Quality Analysis completed: %d records scanned, %d duplicate clusters, %d quality issues%n",
                    analysis.getTotalRecordsScanned(), analysis.getDuplicateClusters().size(), analysis.getQualityProposals().size());

            System.out.println("==========================================================================");
            System.out.println("  PRODUCTION READ-ONLY INTEGRATION INITIALIZED & VERIFIED SUCCESSFULLY");
            System.out.println("==========================================================================");
            System.exit(0);
        } catch (Exception e) {
            System.err.println("[ERROR] Failed to initialize production OAuth: " + e.getMessage());
            e.printStackTrace();
            System.exit(1);
        }
    }
}
