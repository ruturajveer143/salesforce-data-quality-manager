package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;

import java.util.*;

public class TestLiveConnection {
    public static void main(String[] args) {
        try {
            OAuthTokenStorage storage = new OAuthTokenStorage();
            System.out.println("Active Org ID: " + storage.getActiveOrgId());
            System.out.println("Instance URL: " + storage.getInstanceUrl());
            System.out.println("Environment: " + storage.getEnvironment());
            System.out.println("Has refresh token: " + storage.hasRefreshToken());
            System.out.println("Has valid access token: " + storage.hasValidAccessToken());

            SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), storage);
            if (!storage.hasValidAccessToken() && storage.hasRefreshToken()) {
                System.out.println("Refreshing access token via live OAuth refresh endpoint...");
                oauth.refreshAccessToken();
                System.out.println("Token refreshed! Valid: " + storage.hasValidAccessToken());
            }

            SalesforceLiveRecordService live = new SalesforceLiveRecordService(oauth);
            List<SalesforceLiveRecordService.SObjectMeta> objects = live.fetchDescribeGlobal(false);
            System.out.println("Describe Global retrieved! Total objects: " + objects.size());
            for (SalesforceLiveRecordService.SObjectMeta m : objects) {
                if (Set.of("Account", "Contact", "Lead").contains(m.getName())) {
                    System.out.println("  Verified object: " + m.getName() + " (" + m.getLabel() + "), queryable=" + m.isQueryable());
                }
            }

            // Query existing Accounts to see what is currently in Developer Edition OrgA
            Map<String, Object> page = live.queryRecordsPage("Account", 1, null, 10);
            System.out.println("\nQuery Accounts Result: totalSize=" + page.get("totalSize") + ", page=" + page.get("page"));
            List<Map<String, Object>> recs = (List<Map<String, Object>>) page.get("records");
            if (recs != null) {
                for (Map<String, Object> r : recs) {
                    System.out.println("  Account: Id=" + r.get("Id") + ", Name=" + r.get("Name") + ", Phone=" + r.get("Phone"));
                }
            }

        } catch (Exception e) {
            e.printStackTrace();
        }
    }
}
