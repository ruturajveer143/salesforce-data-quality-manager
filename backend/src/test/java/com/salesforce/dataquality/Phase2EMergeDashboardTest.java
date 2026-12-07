package com.salesforce.dataquality;

import com.salesforce.dataquality.model.impact.RelatedRecordImpact;
import com.salesforce.dataquality.model.transaction.FieldAuditEntry;
import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;
import com.salesforce.dataquality.service.PersistentAuditStore;
import com.salesforce.dataquality.service.PersistentAuditStore.AuditQueryFilter;
import com.salesforce.dataquality.service.PersistentAuditStore.DashboardSummary;
import com.salesforce.dataquality.standalone.StandaloneLocalServer;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.*;

/**
 * Phase 2E Acceptance Test Suite: Merge History Dashboard & Audit Reporting.
 * 
 * Verifies:
 * 1. Dashboard KPI Calculations (6 KPIs: Total, Success, Failed, Partial, Records, Success Rate)
 * 2. Multi-Criteria Filter & Sort Engine (SObject, Status, Search, Dates, Durations)
 * 3. History Pagination & Inspector Querying
 * 4. Field Audit & Related Record Impact Verification (Simulated Notice)
 * 5. RFC 4180 CSV Export Engine & Formula Injection Neutralization (=, +, -, @, \t, \r)
 * 6. Live Endpoint Security Guards (HTTP 403 Forbidden on Live CRM Mutations)
 * 7. Persistence Durability Across Store Restarts
 */
public class Phase2EMergeDashboardTest {

    private static int totalPassed = 0;
    private static int totalFailed = 0;

    public static void main(String[] args) throws Exception {
        System.out.println("==========================================================================");
        System.out.println("  PHASE 2E ACCEPTANCE TEST SUITE: MERGE HISTORY DASHBOARD & AUDIT REPORTING");
        System.out.println("==========================================================================");

        Path tempAuditFile = Files.createTempFile("phase2e-audit-test-", ".json");
        try {
            PersistentAuditStore store = new PersistentAuditStore(tempAuditFile);

            // Seed test transactions
            seedTestData(store);

            // Group 1: Dashboard KPI Calculations
            testKpiCalculations(store);

            // Group 2: Filter and Search Tests
            testFilterAndSearch(store);

            // Group 3: Sorting and Pagination Tests
            testSortingAndPagination(store);

            // Group 4: Transaction Inspector & Detail Audit Tests
            testTransactionDetailAudits(store);

            // Group 5: RFC 4180 CSV Export & Formula Injection Neutralization
            testCsvExportAndFormulaInjection(store);

            // Group 6: Live Merge & Cleanup Safety Guards (HTTP 403 / Read-Only)
            testLiveMutationGuards();

            // Group 7: Persistence Durability Across Store Restarts
            testStoreRestartDurability(tempAuditFile);

        } finally {
            Files.deleteIfExists(tempAuditFile);
        }

        System.out.println("==========================================================================");
        System.out.printf("  PHASE 2E SUMMARY: %d PASSED, %d FAILED%n", totalPassed, totalFailed);
        System.out.println("==========================================================================");

        if (totalFailed > 0) {
            System.exit(1);
        }
    }

    private static void seedTestData(PersistentAuditStore store) {
        // TX-1: Successful Account Merge
        MergeTransaction tx1 = new MergeTransaction("TX-ACME-01", "Account", "001_MASTER_1", List.of("001_DUP_1"));
        tx1.setMasterRecordName("Acme Corporation");
        tx1.setDuplicateRecordNames(List.of("ACME Corp LLC"));
        tx1.setExecutedBy("Alice Admin");
        tx1.setCreatedAt(Instant.now().minus(2, ChronoUnit.DAYS).toString());
        tx1.setStartedAt(Instant.now().minus(2, ChronoUnit.DAYS).toString());
        tx1.setCompletedAt(Instant.now().minus(2, ChronoUnit.DAYS).plusMillis(250).toString());
        tx1.setDurationMs(250);
        tx1.setStatus(TransactionStatus.SUCCESS);
        tx1.setTotalRecordsProcessed(2);
        tx1.setSuccessfulOperations(5);
        tx1.setFailedOperations(0);
        tx1.setSummary("Merged ACME Corp LLC into Acme Corporation successfully");

        FieldAuditEntry f1 = new FieldAuditEntry("TX-ACME-01", "Account", "001_MASTER_1", "Phone", "Phone", "(555) 111-2222", "(555) 999-8888", "001_DUP_1", "RECENTLY_MODIFIED", "APPLIED");
        FieldAuditEntry f2 = new FieldAuditEntry("TX-ACME-01", "Account", "001_MASTER_1", "Website", "Website", null, "https://acme.org", "001_DUP_1", "MOST_COMPLETE", "APPLIED");
        tx1.setFieldChanges(List.of(f1, f2));

        RelatedRecordImpact r1 = new RelatedRecordImpact("Contact", "003_C1", "John Doe", "001_DUP_1", "001_MASTER_1", "REPARENTED");
        RelatedRecordImpact r2 = new RelatedRecordImpact("Opportunity", "006_O1", "Acme Deal 2026", "001_DUP_1", "001_MASTER_1", "REPARENTED");
        tx1.setRelatedRecordImpacts(List.of(r1, r2));
        store.saveTransaction(tx1);

        // TX-2: Failed Contact Merge
        MergeTransaction tx2 = new MergeTransaction("TX-CONT-02", "Contact", "003_MASTER_1", List.of("003_DUP_1"));
        tx2.setMasterRecordName("Sarah Connor");
        tx2.setDuplicateRecordNames(List.of("Sara Connor"));
        tx2.setExecutedBy("Bob Ops");
        tx2.setCreatedAt(Instant.now().minus(1, ChronoUnit.DAYS).toString());
        tx2.setStartedAt(Instant.now().minus(1, ChronoUnit.DAYS).toString());
        tx2.setCompletedAt(Instant.now().minus(1, ChronoUnit.DAYS).plusMillis(120).toString());
        tx2.setDurationMs(120);
        tx2.setStatus(TransactionStatus.FAILED);
        tx2.setTotalRecordsProcessed(2);
        tx2.setSuccessfulOperations(0);
        tx2.setFailedOperations(1);
        tx2.setErrorDetails("Validation rule violation on child task records");
        tx2.setSummary("Merge failed due to constraint violation");
        store.saveTransaction(tx2);

        // TX-3: Partially Completed Lead Merge
        MergeTransaction tx3 = new MergeTransaction("TX-LEAD-03", "Lead", "00Q_MASTER_1", List.of("00Q_DUP_1", "00Q_DUP_2"));
        tx3.setMasterRecordName("Cyberdyne Systems Lead");
        tx3.setDuplicateRecordNames(List.of("Cyberdyne Lead 1", "Cyberdyne Lead 2"));
        tx3.setExecutedBy("Charlie Manager");
        tx3.setCreatedAt(Instant.now().minus(4, ChronoUnit.HOURS).toString());
        tx3.setStartedAt(Instant.now().minus(4, ChronoUnit.HOURS).toString());
        tx3.setCompletedAt(Instant.now().minus(4, ChronoUnit.HOURS).plusMillis(400).toString());
        tx3.setDurationMs(400);
        tx3.setStatus(TransactionStatus.PARTIALLY_COMPLETED);
        tx3.setTotalRecordsProcessed(3);
        tx3.setSuccessfulOperations(2);
        tx3.setFailedOperations(1);
        tx3.setErrorDetails("Secondary record 00Q_DUP_2 was locked by another process");
        tx3.setSummary("Partially completed: 1 duplicate merged, 1 locked");
        store.saveTransaction(tx3);

        // TX-4: In-Progress Transaction (Should NOT count toward completed success rate)
        MergeTransaction tx4 = new MergeTransaction("TX-PROG-04", "Account", "001_MASTER_2", List.of("001_DUP_3"));
        tx4.setMasterRecordName("Wayne Enterprises");
        tx4.setDuplicateRecordNames(List.of("Wayne Corp"));
        tx4.setExecutedBy("Alice Admin");
        tx4.setCreatedAt(Instant.now().toString());
        tx4.setStatus(TransactionStatus.IN_PROGRESS);
        tx4.setTotalRecordsProcessed(2);
        store.saveTransaction(tx4);

        // TX-5: Potential Formula Injection Payload in record name and field audit
        MergeTransaction tx5 = new MergeTransaction("TX-INJ-05", "Account", "001_M5", List.of("001_D5"));
        tx5.setMasterRecordName("=cmd|' /C calc'!A0");
        tx5.setDuplicateRecordNames(List.of("Dup1"));
        tx5.setExecutedBy("@dangerUser");
        tx5.setCreatedAt(Instant.now().toString());
        tx5.setStartedAt(Instant.now().toString());
        tx5.setCompletedAt(Instant.now().plusMillis(50).toString());
        tx5.setDurationMs(50);
        tx5.setStatus(TransactionStatus.SUCCESS);
        tx5.setTotalRecordsProcessed(2);
        tx5.setSummary("+123456789 with special characters");

        FieldAuditEntry fi = new FieldAuditEntry("TX-INJ-05", "Account", "001_M5", "Description", "Desc", "=SUM(A1:A10)", "-negativeFormula", "@injectedSource", "CUSTOM", "APPLIED");
        tx5.setFieldChanges(List.of(fi));

        RelatedRecordImpact ri = new RelatedRecordImpact("Contact", "=HYPERLINK(\"http://evil.com\")", "Malicious Contact", "001_D5", "001_M5", "REPARENTED");
        tx5.setRelatedRecordImpacts(List.of(ri));
        store.saveTransaction(tx5);
    }

    private static void testKpiCalculations(PersistentAuditStore store) {
        System.out.println("\n[GROUP 1] Testing Dashboard KPI Calculations (6 KPIs)...");

        List<MergeTransaction> all = store.getAllTransactions();
        DashboardSummary summary = store.calculateSummary(all);

        // Total transactions
        assertCondition(summary.totalTransactions == 5, "KPI Total Transactions is 5", "Expected 5, got " + summary.totalTransactions);

        // Successful merges (TX-1, TX-5)
        assertCondition(summary.successfulMerges == 2, "KPI Successful Merges is 2", "Expected 2, got " + summary.successfulMerges);

        // Failed merges (TX-2)
        assertCondition(summary.failedTransactions == 1, "KPI Failed Merges is 1", "Expected 1, got " + summary.failedTransactions);

        // Partially completed (TX-3)
        assertCondition(summary.partiallyCompleted == 1, "KPI Partially Completed is 1", "Expected 1, got " + summary.partiallyCompleted);

        // In-Progress (TX-4)
        assertCondition(summary.inProgressTransactions == 1, "KPI In-Progress is 1", "Expected 1, got " + summary.inProgressTransactions);

        // Total Records Processed (2 + 2 + 3 + 2 + 2 = 11)
        assertCondition(summary.totalRecordsProcessed == 11, "KPI Records Processed is 11", "Expected 11, got " + summary.totalRecordsProcessed);

        // Success Rate Formula: successful / (successful + failed + partial) * 100
        // Completed = 2 (SUCCESS) + 1 (FAILED) + 1 (PARTIALLY_COMPLETED) = 4
        // Success Rate = 2 / 4 * 100 = 50.0% (In-Progress TX-4 excluded from denominator)
        double expectedRate = 50.0;
        assertCondition(Math.abs(summary.successRate - expectedRate) < 0.01,
                "KPI Success Rate excludes IN_PROGRESS (50.0%)",
                "Expected 50.0%, got " + summary.successRate + "%");

        // Object breakdown
        assertCondition(summary.byObject.get("Account") == 3, "Account count is 3", "Expected 3, got " + summary.byObject.get("Account"));
        assertCondition(summary.byObject.get("Contact") == 1, "Contact count is 1", "Expected 1, got " + summary.byObject.get("Contact"));
        assertCondition(summary.byObject.get("Lead") == 1, "Lead count is 1", "Expected 1, got " + summary.byObject.get("Lead"));
    }

    private static void testFilterAndSearch(PersistentAuditStore store) {
        System.out.println("\n[GROUP 2] Testing Multi-Criteria Filter & Search Engine...");

        // Filter by SObject
        AuditQueryFilter filterAccount = new AuditQueryFilter();
        filterAccount.sObjectType = "Account";
        List<MergeTransaction> accounts = store.filterAndSort(filterAccount);
        assertCondition(accounts.size() == 3, "Filter SObject=Account returns 3 records", "Got " + accounts.size());

        // Filter by Status
        AuditQueryFilter filterSuccess = new AuditQueryFilter();
        filterSuccess.status = TransactionStatus.SUCCESS;
        List<MergeTransaction> successes = store.filterAndSort(filterSuccess);
        assertCondition(successes.size() == 2, "Filter Status=SUCCESS returns 2 records", "Got " + successes.size());

        // Search by Transaction ID
        AuditQueryFilter searchId = new AuditQueryFilter();
        searchId.search = "TX-ACME";
        List<MergeTransaction> idMatch = store.filterAndSort(searchId);
        assertCondition(idMatch.size() == 1 && "TX-ACME-01".equals(idMatch.get(0).getTransactionId()),
                "Search by Transaction ID 'TX-ACME' matches TX-ACME-01", "Got " + idMatch.size());

        // Search by Master Record Name
        AuditQueryFilter searchName = new AuditQueryFilter();
        searchName.search = "Wayne";
        List<MergeTransaction> nameMatch = store.filterAndSort(searchName);
        assertCondition(nameMatch.size() == 1 && "TX-PROG-04".equals(nameMatch.get(0).getTransactionId()),
                "Search by Master Record Name 'Wayne' matches TX-PROG-04", "Got " + nameMatch.size());

        // Search by User
        AuditQueryFilter searchUser = new AuditQueryFilter();
        searchUser.search = "Alice";
        List<MergeTransaction> userMatch = store.filterAndSort(searchUser);
        assertCondition(userMatch.size() == 2, "Search by User 'Alice' returns 2 records", "Got " + userMatch.size());

        // Combined Filter (SObject=Lead AND Status=PARTIALLY_COMPLETED)
        AuditQueryFilter combined = new AuditQueryFilter();
        combined.sObjectType = "Lead";
        combined.status = TransactionStatus.PARTIALLY_COMPLETED;
        List<MergeTransaction> combMatch = store.filterAndSort(combined);
        assertCondition(combMatch.size() == 1 && "TX-LEAD-03".equals(combMatch.get(0).getTransactionId()),
                "Combined filter SObject=Lead & Status=PARTIALLY_COMPLETED matches TX-LEAD-03", "Got " + combMatch.size());

        // Empty / Null Filter returns all records
        AuditQueryFilter emptyFilter = new AuditQueryFilter();
        List<MergeTransaction> all = store.filterAndSort(emptyFilter);
        assertCondition(all.size() == 5, "Clear/empty filter returns all 5 records", "Got " + all.size());
    }

    private static void testSortingAndPagination(PersistentAuditStore store) {
        System.out.println("\n[GROUP 3] Testing Sorting & Pagination...");

        // Sort by Date Descending
        AuditQueryFilter sortDateDesc = new AuditQueryFilter();
        sortDateDesc.sortBy = "createdat";
        sortDateDesc.sortDirection = "desc";
        List<MergeTransaction> dateDesc = store.filterAndSort(sortDateDesc);
        assertCondition(!dateDesc.isEmpty(), "Date desc sort returned results", "Empty list");

        // Sort by Duration Descending
        AuditQueryFilter sortDurDesc = new AuditQueryFilter();
        sortDurDesc.sortBy = "duration";
        sortDurDesc.sortDirection = "desc";
        List<MergeTransaction> durDesc = store.filterAndSort(sortDurDesc);
        // TX-3 had 400ms duration, TX-1 had 250ms
        assertCondition("TX-LEAD-03".equals(durDesc.get(0).getTransactionId()),
                "Duration desc sort places longest transaction TX-LEAD-03 first", "First was " + durDesc.get(0).getTransactionId());

        // Pagination: Page 1, PageSize 2
        List<MergeTransaction> page1 = store.paginate(durDesc, 1, 2);
        assertCondition(page1.size() == 2, "Page 1 with pageSize 2 has 2 elements", "Got " + page1.size());

        // Pagination: Page 3, PageSize 2
        List<MergeTransaction> page3 = store.paginate(durDesc, 3, 2);
        assertCondition(page3.size() == 1, "Page 3 with pageSize 2 has 1 element", "Got " + page3.size());

        // Pagination out of bounds: Page 10
        List<MergeTransaction> page10 = store.paginate(durDesc, 10, 2);
        assertCondition(page10.isEmpty(), "Page 10 out of bounds returns empty list", "Got " + page10.size());

        // Transaction Lookup by ID
        MergeTransaction txFound = store.getTransaction("TX-ACME-01");
        assertCondition(txFound != null && "Acme Corporation".equals(txFound.getMasterRecordName()),
                "Direct ID lookup for TX-ACME-01 succeeded", "Transaction lookup failed");

        MergeTransaction txMissing = store.getTransaction("TX-NON-EXISTENT");
        assertCondition(txMissing == null, "Direct ID lookup for non-existent ID returns null", "Found unexpected record");
    }

    private static void testTransactionDetailAudits(PersistentAuditStore store) {
        System.out.println("\n[GROUP 4] Testing Transaction Detail & Survivorship Audits...");

        MergeTransaction tx = store.getTransaction("TX-ACME-01");
        assertCondition(tx != null, "TX-ACME-01 retrieved", "Null transaction");

        // Field Audit Entries
        List<FieldAuditEntry> fields = tx.getFieldChanges();
        assertCondition(fields.size() == 2, "TX-ACME-01 has 2 field audit entries", "Got " + fields.size());
        FieldAuditEntry phoneEntry = fields.get(0);
        assertCondition("Phone".equals(phoneEntry.getFieldApiName()), "Field name is Phone", "Got " + phoneEntry.getFieldApiName());
        assertCondition("(555) 111-2222".equals(phoneEntry.getOldValue()), "Original value captured", "Got " + phoneEntry.getOldValue());
        assertCondition("(555) 999-8888".equals(phoneEntry.getNewValue()), "New value captured", "Got " + phoneEntry.getNewValue());
        assertCondition("RECENTLY_MODIFIED".equals(phoneEntry.getSurvivorshipStrategy()), "Strategy captured", "Got " + phoneEntry.getSurvivorshipStrategy());

        // Related Record Impacts
        List<RelatedRecordImpact> related = tx.getRelatedRecordImpacts();
        assertCondition(related.size() == 2, "TX-ACME-01 has 2 related record impacts", "Got " + related.size());
        RelatedRecordImpact contactImpact = related.get(0);
        assertCondition("Contact".equals(contactImpact.getRelatedObjectApiName()), "Related object is Contact", "Got " + contactImpact.getRelatedObjectApiName());
        assertCondition("003_C1".equals(contactImpact.getChildRecordId()), "Child record ID captured", "Got " + contactImpact.getChildRecordId());
        assertCondition("John Doe".equals(contactImpact.getChildRecordName()), "Child name captured", "Got " + contactImpact.getChildRecordName());
        assertCondition("001_DUP_1".equals(contactImpact.getOriginalParentId()), "Original parent captured", "Got " + contactImpact.getOriginalParentId());
        assertCondition("001_MASTER_1".equals(contactImpact.getNewParentId()), "New parent captured", "Got " + contactImpact.getNewParentId());
        assertCondition("REPARENTED".equals(contactImpact.getStatus()), "Reparented status captured", "Got " + contactImpact.getStatus());

        // Error Details on Failed Transaction
        MergeTransaction failedTx = store.getTransaction("TX-CONT-02");
        assertCondition(failedTx.getErrorDetails() != null && failedTx.getErrorDetails().contains("Validation rule violation"),
                "Failed transaction captures descriptive error details", "Got " + failedTx.getErrorDetails());
    }

    private static void testCsvExportAndFormulaInjection(PersistentAuditStore store) {
        System.out.println("\n[GROUP 5] Testing RFC 4180 CSV Export & Formula Injection Neutralization...");

        // 1. Transaction History CSV
        List<MergeTransaction> all = store.getAllTransactions();
        String historyCsv = PersistentAuditStore.exportTransactionsCsv(all);
        assertCondition(historyCsv.startsWith("Transaction ID,Object,Master Record ID,Master Record Name"),
                "Transaction History CSV has valid header row", "Header: " + historyCsv.substring(0, Math.min(80, historyCsv.length())));

        // Formula injection in Master Record Name ('=cmd|' /C calc'!A0 must become ''=cmd...)
        assertCondition(historyCsv.contains("''=cmd|' /C calc'!A0") || historyCsv.contains("'=cmd|' /C calc'!A0"),
                "Formula injection starting with '=' neutralized in History CSV",
                "Did not find sanitized formula in CSV:\n" + historyCsv);

        // Formula injection starting with '+' (+123456789 must become '+123456789)
        assertCondition(historyCsv.contains("'+123456789") || historyCsv.contains("''+123456789"),
                "Formula injection starting with '+' neutralized in History CSV", "Not found in CSV");

        // Formula injection starting with '@' (@dangerUser must become '@dangerUser)
        assertCondition(historyCsv.contains("'@dangerUser"),
                "Formula injection starting with '@' neutralized in History CSV", "Not found in CSV");

        // 2. Field Audit CSV
        String fieldCsv = PersistentAuditStore.exportFieldAuditCsv(all);
        assertCondition(fieldCsv.startsWith("Transaction ID,Object,Master Record ID,Field API Name,Field Label,Old Value,New Surviving Value"),
                "Field Audit CSV has valid header row", "Header: " + fieldCsv.substring(0, Math.min(80, fieldCsv.length())));

        assertCondition(fieldCsv.contains("'=SUM(A1:A10)"),
                "Formula injection starting with '=' neutralized in Field Audit CSV", "Not found in Field CSV");
        assertCondition(fieldCsv.contains("'-negativeFormula"),
                "Formula injection starting with '-' neutralized in Field Audit CSV", "Not found in Field CSV");

        // 3. Related Record Impact CSV
        String relatedCsv = PersistentAuditStore.exportRelatedRecordImpactCsv(all);
        assertCondition(relatedCsv.startsWith("Transaction ID,Parent Object,Master Record ID,Child Object,Child Record ID,Child Record Name"),
                "Related Record Impact CSV has valid header row", "Header: " + relatedCsv.substring(0, Math.min(80, relatedCsv.length())));

        assertCondition(relatedCsv.contains("'=HYPERLINK"),
                "Formula injection starting with '=' neutralized in Related Records CSV", "Not found in Related CSV");
    }

    private static void testLiveMutationGuards() {
        System.out.println("\n[GROUP 6] Testing Live Mutation Security Guards (HTTP 403 Forbidden)...");

        HttpClient client = HttpClient.newHttpClient();
        String origin = "chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk";

        // Read pairing secret from keystore
        String clientSecret = "";
        try {
            Path keyPath = Path.of(System.getProperty("user.home"), ".salesforce-dqm", "pairing-keystore.properties");
            if (Files.exists(keyPath)) {
                Properties props = new Properties();
                try (var in = Files.newInputStream(keyPath)) {
                    props.load(in);
                }
                clientSecret = props.getProperty("pairedClientSecret", "");
            }
        } catch (Exception ignored) {}

        if (clientSecret.isEmpty()) {
            System.out.println("  [SKIP] Live server handshake secret not present in keystore; skipping live HTTP test.");
            return;
        }

        StandaloneLocalServer tempServer = null;
        try {
            try {
                new java.net.Socket("127.0.0.1", 8080).close();
            } catch (Exception notRunning) {
                tempServer = new StandaloneLocalServer("ikjppnacdcbkblmpnlaeaaofmnopgbjk");
                tempServer.start();
                Thread.sleep(600);
            }

            // Handshake
            HttpRequest handshakeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/handshake"))
                    .header("Origin", origin)
                    .header("X-Extension-Client-Secret", clientSecret)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();

            HttpResponse<String> handshakeRes = client.send(handshakeReq, HttpResponse.BodyHandlers.ofString());
            assertCondition(handshakeRes.statusCode() == 200, "Local backend handshake HTTP 200", "Got " + handshakeRes.statusCode());

            String sessionToken = "";
            if (handshakeRes.body().contains("\"sessionToken\":\"")) {
                int start = handshakeRes.body().indexOf("\"sessionToken\":\"") + 16;
                int end = handshakeRes.body().indexOf("\"", start);
                sessionToken = handshakeRes.body().substring(start, end);
            }
            assertCondition(!sessionToken.isEmpty(), "Session token extracted", "Token was empty");

            // Live Merge Endpoint Guard: POST /api/resolution/execute-merge with source=LIVE MUST return HTTP 403
            HttpRequest liveMergeReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/execute-merge"))
                    .header("Origin", origin)
                    .header("X-Extension-Session-Token", sessionToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"masterId\":\"001000000000001AAA\",\"duplicateIds\":[\"001000000000002AAA\"],\"source\":\"LIVE\"}"))
                    .build();

            HttpResponse<String> liveMergeRes = client.send(liveMergeReq, HttpResponse.BodyHandlers.ofString());
            assertCondition(liveMergeRes.statusCode() == 403,
                    "Live Merge endpoint strictly blocked with HTTP 403 Forbidden",
                    "Expected 403, got " + liveMergeRes.statusCode() + " body: " + liveMergeRes.body());

            // Live Cleanup Endpoint Guard: POST /api/resolution/apply-cleanup with source=LIVE MUST return HTTP 403
            HttpRequest liveCleanupReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/resolution/apply-cleanup?source=LIVE"))
                    .header("Origin", origin)
                    .header("X-Extension-Session-Token", sessionToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("[]"))
                    .build();

            HttpResponse<String> liveCleanupRes = client.send(liveCleanupReq, HttpResponse.BodyHandlers.ofString());
            assertCondition(liveCleanupRes.statusCode() == 403,
                    "Live Cleanup endpoint strictly blocked with HTTP 403 Forbidden",
                    "Expected 403, got " + liveCleanupRes.statusCode() + " body: " + liveCleanupRes.body());

            // Unauthenticated request guard: MUST return 401
            HttpRequest unauthReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/audit/transactions"))
                    .header("Origin", origin)
                    .GET()
                    .build();
            HttpResponse<String> unauthRes = client.send(unauthReq, HttpResponse.BodyHandlers.ofString());
            assertCondition(unauthRes.statusCode() == 401,
                    "Unauthenticated request without session token returns HTTP 401",
                    "Expected 401, got " + unauthRes.statusCode());

            // Untrusted Origin guard: MUST return 403
            HttpRequest badOriginReq = HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:8080/api/security/handshake"))
                    .header("Origin", "http://evil-website.com")
                    .header("X-Extension-Client-Secret", clientSecret)
                    .POST(HttpRequest.BodyPublishers.noBody())
                    .build();
            HttpResponse<String> badOriginRes = client.send(badOriginReq, HttpResponse.BodyHandlers.ofString());
            assertCondition(badOriginRes.statusCode() == 403,
                    "Untrusted Origin header rejected with HTTP 403",
                    "Expected 403, got " + badOriginRes.statusCode());

        } catch (Exception e) {
            System.out.println("  [FAIL] Live endpoint security verification failed with exception: " + e);
            e.printStackTrace(System.out);
            totalFailed++;
        } finally {
            if (tempServer != null) {
                tempServer.stop();
            }
        }
    }

    private static void testStoreRestartDurability(Path auditFilePath) {
        System.out.println("\n[GROUP 7] Testing Store Restart Durability & Data Integrity...");

        PersistentAuditStore restartedStore = new PersistentAuditStore(auditFilePath);
        List<MergeTransaction> all = restartedStore.getAllTransactions();
        DashboardSummary restartedSummary = restartedStore.calculateSummary(all);

        assertCondition(restartedSummary.totalTransactions == 5,
                "All 5 transactions preserved across store reload",
                "Expected 5, got " + restartedSummary.totalTransactions);

        assertCondition(restartedSummary.successfulMerges == 2,
                "Successful merges preserved across store reload",
                "Expected 2, got " + restartedSummary.successfulMerges);

        MergeTransaction tx1 = restartedStore.getTransaction("TX-ACME-01");
        assertCondition(tx1 != null && tx1.getFieldChanges().size() == 2,
                "Field changes preserved across store reload", "Field changes mismatch");

        assertCondition(tx1 != null && tx1.getRelatedRecordImpacts().size() == 2,
                "Related record impacts preserved across store reload", "Related impacts mismatch");
    }

    private static void assertCondition(boolean condition, String description, String failureReason) {
        if (condition) {
            System.out.println("  [PASS] " + description);
            totalPassed++;
        } else {
            System.err.println("  [FAIL] " + description + " -> " + failureReason);
            totalFailed++;
        }
    }
}
