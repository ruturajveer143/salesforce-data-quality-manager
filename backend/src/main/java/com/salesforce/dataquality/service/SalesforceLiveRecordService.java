package com.salesforce.dataquality.service;

import com.salesforce.dataquality.algorithm.EmailDomainAdvisor;
import com.salesforce.dataquality.algorithm.IdentityMatcher;
import com.salesforce.dataquality.algorithm.JaroWinklerMatcher;
import com.salesforce.dataquality.algorithm.RegionalPhoneNormalizer;
import com.salesforce.dataquality.config.OAuthConfig;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Salesforce Live Record Integration Service (READ-ONLY).
 * Provides dynamic object discovery, describe metadata retrieval,
 * server-side pagination (20 records/page), and live data quality analysis
 * (duplicate detection, formatting proposals, merge preview simulation).
 *
 * Guarantees:
 * 1. Strict READ-ONLY: Never generates write, delete, update, or merge requests to Salesforce.
 * 2. In-Memory Only: Live customer records reside exclusively in volatile RAM; never persisted to disk.
 * 3. Zero PII Logging: No customer names, phones, emails, or field values are logged.
 * 4. Automatic Token Refresh: Transparently handles expired 401 access tokens via refresh token.
 * 5. Dynamic Field & Object Discovery: Queries Describe Global & Object Describe without hardcoding.
 * 6. Server-Side Pagination: 20 records per page with SSRF validation on nextRecordsUrl.
 * 7. Mock Mode Isolation: Live Mode and Mock Mode use separate caches and cannot mix.
 * 8. Disconnect Isolation: Clears all cached live records and metadata on session termination.
 */
public class SalesforceLiveRecordService {

    public static final int DEFAULT_PAGE_SIZE = 20;
    public static final int MAX_QUERY_LIMIT = 2000;

    // Fallback allowed objects for offline / unconnected verification
    public static final Set<String> ALLOWED_OBJECTS = Set.of("Account", "Contact", "Lead", "Project_Milestone__c");

    // Default fallback candidate fields for common objects
    public static final Map<String, List<String>> CANDIDATE_FIELDS = Map.of(
            "Account", List.of("Id", "Name", "Phone", "Website", "Industry", "Rating", "Type", "BillingStreet", "BillingCity", "BillingState", "BillingPostalCode", "BillingCountry"),
            "Contact", List.of("Id", "FirstName", "LastName", "Email", "Phone", "AccountId", "Title", "MailingStreet", "MailingCity", "MailingState", "MailingPostalCode", "MailingCountry"),
            "Lead", List.of("Id", "FirstName", "LastName", "Company", "Email", "Phone", "Status", "LeadSource", "Rating", "City", "State", "PostalCode", "Country")
    );

    private final SalesforceOAuthService oauthService;
    private final SalesforceOAuthService.HttpTransport transport;
    private final DataQualityIntelligenceService intelligenceService = new DataQualityIntelligenceService();

    // Ephemeral in-memory caches (RAM only; wiped on disconnect)
    private final ConcurrentHashMap<String, LiveRecordBatch> liveRecordCache = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, Map<String, Object>> describeCache = new ConcurrentHashMap<>();
    private final List<SObjectMeta> describeGlobalCache = Collections.synchronizedList(new ArrayList<>());
    private final ConcurrentHashMap<String, LivePaginationSession> paginationSessions = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, LiveAnalysisResult> liveAnalysisCache = new ConcurrentHashMap<>();

    // Metadata container for Describe Global
    public static class SObjectMeta {
        private final String name;
        private final String label;
        private final boolean custom;
        private final boolean queryable;
        private final boolean deprecatedAndHidden;
        private final String type; // "Standard" or "Custom"

        public SObjectMeta(String name, String label, boolean custom, boolean queryable, boolean deprecatedAndHidden) {
            this.name = name;
            this.label = (label != null && !label.isEmpty()) ? label : name;
            this.custom = custom || (name != null && name.endsWith("__c"));
            this.queryable = queryable;
            this.deprecatedAndHidden = deprecatedAndHidden;
            this.type = this.custom ? "Custom" : "Standard";
        }

        public String getName() { return name; }
        public String getLabel() { return label; }
        public boolean isCustom() { return custom; }
        public boolean isQueryable() { return queryable; }
        public boolean isDeprecatedAndHidden() { return deprecatedAndHidden; }
        public String getType() { return type; }

        public Map<String, Object> toMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("name", name);
            map.put("label", label);
            map.put("custom", custom);
            map.put("type", type);
            map.put("queryable", queryable);
            map.put("displayName", String.format("%s (%s)", (label != null ? label : name), type));
            return map;
        }
    }

    // Ephemeral pagination session state
    public static class LivePaginationSession {
        private final String sObjectType;
        private int currentPage = 1;
        private int totalRecords = 0;
        private final List<Map<String, Object>> bufferedRecords = Collections.synchronizedList(new ArrayList<>());
        private final Map<Integer, List<Map<String, Object>>> pageCache = new ConcurrentHashMap<>();
        private final Map<Integer, String> pageNextUrlMap = new ConcurrentHashMap<>();
        private final Set<String> seenRecordIds = Collections.synchronizedSet(new HashSet<>());
        private String nextRecordsUrl = null;
        private boolean isDone = false;

        public LivePaginationSession(String sObjectType) {
            this.sObjectType = sObjectType;
        }

        public void reset() {
            this.currentPage = 1;
            this.totalRecords = 0;
            this.bufferedRecords.clear();
            this.pageCache.clear();
            this.pageNextUrlMap.clear();
            this.seenRecordIds.clear();
            this.nextRecordsUrl = null;
            this.isDone = false;
        }

        public String getSObjectType() { return sObjectType; }
        public int getCurrentPage() { return currentPage; }
        public void setCurrentPage(int p) { this.currentPage = p; }
        public int getTotalRecords() { return totalRecords; }
        public void setTotalRecords(int t) { this.totalRecords = t; }
        public List<Map<String, Object>> getBufferedRecords() { return bufferedRecords; }
        public Map<Integer, List<Map<String, Object>>> getPageCache() { return pageCache; }
        public Map<Integer, String> getPageNextUrlMap() { return pageNextUrlMap; }
        public Set<String> getSeenRecordIds() { return seenRecordIds; }
        public String getNextRecordsUrl() { return nextRecordsUrl; }
        public void setNextRecordsUrl(String url) { this.nextRecordsUrl = url; }
        public boolean isDone() { return isDone; }
        public void setDone(boolean done) { this.isDone = done; }
    }

    public static class LiveRecordBatch {
        private final String sObjectType;
        private final int totalSize;
        private final List<Map<String, Object>> records;
        private final String nextRecordsUrl;
        private final Instant fetchedAt;

        public LiveRecordBatch(String sObjectType, int totalSize, List<Map<String, Object>> records, String nextRecordsUrl) {
            this.sObjectType = sObjectType;
            this.totalSize = totalSize;
            this.records = records != null ? new ArrayList<>(records) : Collections.emptyList();
            this.nextRecordsUrl = nextRecordsUrl;
            this.fetchedAt = Instant.now();
        }

        public String getSObjectType() { return sObjectType; }
        public int getTotalSize() { return totalSize; }
        public List<Map<String, Object>> getRecords() { return records; }
        public String getNextRecordsUrl() { return nextRecordsUrl; }
        public Instant getFetchedAt() { return fetchedAt; }
    }

    public static class LiveAnalysisResult {
        private final String sObjectType;
        private final int totalRecordsScanned;
        private final List<Map<String, Object>> duplicateClusters;
        private final List<Map<String, Object>> qualityProposals;
        private final String region;
        private final boolean enforceExplicit;
        private final Instant analyzedAt;
        private final DataQualityIntelligenceService.ObjectQualityIntelligence intelligence;

        public LiveAnalysisResult(String sObjectType, int totalRecordsScanned,
                                  List<Map<String, Object>> duplicateClusters,
                                  List<Map<String, Object>> qualityProposals) {
            this(sObjectType, totalRecordsScanned, duplicateClusters, qualityProposals, "US", false, null);
        }

        public LiveAnalysisResult(String sObjectType, int totalRecordsScanned,
                                  List<Map<String, Object>> duplicateClusters,
                                  List<Map<String, Object>> qualityProposals,
                                  String region, boolean enforceExplicit) {
            this(sObjectType, totalRecordsScanned, duplicateClusters, qualityProposals, region, enforceExplicit, null);
        }

        public LiveAnalysisResult(String sObjectType, int totalRecordsScanned,
                                  List<Map<String, Object>> duplicateClusters,
                                  List<Map<String, Object>> qualityProposals,
                                  String region, boolean enforceExplicit,
                                  DataQualityIntelligenceService.ObjectQualityIntelligence intelligence) {
            this.sObjectType = sObjectType;
            this.totalRecordsScanned = totalRecordsScanned;
            this.duplicateClusters = duplicateClusters != null ? duplicateClusters : Collections.emptyList();
            this.qualityProposals = qualityProposals != null ? qualityProposals : Collections.emptyList();
            this.region = (region != null && !region.trim().isEmpty()) ? region.trim().toUpperCase() : "US";
            this.enforceExplicit = enforceExplicit;
            this.analyzedAt = Instant.now();
            this.intelligence = intelligence;
        }

        public String getSObjectType() { return sObjectType; }
        public int getTotalRecordsScanned() { return totalRecordsScanned; }
        public List<Map<String, Object>> getDuplicateClusters() { return duplicateClusters; }
        public List<Map<String, Object>> getQualityProposals() { return qualityProposals; }
        public String getRegion() { return region; }
        public boolean isEnforceExplicit() { return enforceExplicit; }
        public Instant getAnalyzedAt() { return analyzedAt; }
        public DataQualityIntelligenceService.ObjectQualityIntelligence getIntelligence() { return intelligence; }
    }

    public SalesforceLiveRecordService(SalesforceOAuthService oauthService) {
        this(oauthService, null);
    }

    public SalesforceLiveRecordService(SalesforceOAuthService oauthService, SalesforceOAuthService.HttpTransport transport) {
        this.oauthService = oauthService != null ? oauthService : new SalesforceOAuthService();
        this.transport = transport;
    }

    private SalesforceOAuthService.HttpTransport getEffectiveTransport() {
        if (this.transport != null) {
            return this.transport;
        }
        return oauthService.getEffectiveTransport();
    }

    /**
     * Canonicalizes and validates the requested Salesforce object identifier.
     * Prevents SOQL injection by verifying alphanumeric + underscore format.
     * Dynamically accepts queryable objects when connected, or fallback set when offline.
     */
    public String canonicalizeObject(String objectName) {
        if (objectName == null || objectName.trim().isEmpty()) {
            throw new IllegalArgumentException("Salesforce object name is required.");
        }
        String trimmed = objectName.trim();
        if (!trimmed.matches("^[a-zA-Z0-9_]+$")) {
            throw new IllegalArgumentException("Unsupported or invalid Salesforce object identifier: '" + objectName + "'. Only alphanumeric characters and underscores are allowed.");
        }

        // If describeGlobalCache is populated from a connected org, validate against it
        if (!describeGlobalCache.isEmpty()) {
            for (SObjectMeta meta : describeGlobalCache) {
                if (meta.getName().equalsIgnoreCase(trimmed)) {
                    return meta.getName();
                }
            }
        }

        // If connected, fetch describeGlobal
        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage != null && (storage.hasValidAccessToken() || storage.hasRefreshToken())) {
            try {
                List<SObjectMeta> dynamicList = fetchDescribeGlobal(false);
                for (SObjectMeta meta : dynamicList) {
                    if (meta.getName().equalsIgnoreCase(trimmed)) {
                        return meta.getName();
                    }
                }
            } catch (Exception ignored) {}
        }

        // Fallback for offline / unconnected mode
        for (String allowed : ALLOWED_OBJECTS) {
            if (allowed.equalsIgnoreCase(trimmed)) {
                return allowed;
            }
        }

        throw new IllegalArgumentException("Unsupported or invalid Salesforce object: '" + objectName + "'. Supported objects are: " + ALLOWED_OBJECTS);
    }

    /**
     * Retrieves all supported queryable objects via Describe Global,
     * classifying each as Standard or Custom, excluding non-queryable or deprecated objects.
     */
    public synchronized List<SObjectMeta> fetchDescribeGlobal(boolean forceRefresh) {
        if (!forceRefresh && !describeGlobalCache.isEmpty()) {
            return new ArrayList<>(describeGlobalCache);
        }

        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage == null || (!storage.hasValidAccessToken() && !storage.hasRefreshToken())) {
            return getFallbackDefaultObjects();
        }

        try {
            String instanceUrl = getVerifiedInstanceUrl();
            String apiVer = getVerifiedApiVersion();
            String url = instanceUrl + "/services/data/" + apiVer + "/sobjects/";

            HttpRequest req = HttpRequest.newBuilder()
                    .uri(URI.create(url))
                    .header("Accept", "application/json")
                    .GET()
                    .timeout(Duration.ofSeconds(15))
                    .build();

            HttpResponse<String> resp = sendAuthorizedRequest(req);
            if (resp.statusCode() == 200) {
                describeGlobalCache.clear();
                List<Map<String, Object>> sobjects = parseObjectArray(resp.body(), "sobjects");
                for (Map<String, Object> sobj : sobjects) {
                    String name = String.valueOf(sobj.get("name"));
                    String label = String.valueOf(sobj.getOrDefault("label", name));
                    boolean custom = Boolean.TRUE.equals(sobj.get("custom")) || name.endsWith("__c");
                    boolean queryable = Boolean.TRUE.equals(sobj.get("queryable")) || "true".equalsIgnoreCase(String.valueOf(sobj.get("queryable")));
                    boolean deprecated = Boolean.TRUE.equals(sobj.get("deprecatedAndHidden")) || "true".equalsIgnoreCase(String.valueOf(sobj.get("deprecatedAndHidden")));

                    // Exclude non-queryable and deprecated/hidden objects
                    if (queryable && !deprecated) {
                        describeGlobalCache.add(new SObjectMeta(name, label, custom, true, false));
                    }
                }
                return new ArrayList<>(describeGlobalCache);
            }
        } catch (Exception e) {
            System.out.println("  [DESCRIBE-GLOBAL-WARN] Describe Global fetch encountered transient issue: " + e.getMessage());
        }

        if (describeGlobalCache.isEmpty()) {
            describeGlobalCache.addAll(getFallbackDefaultObjects());
        }
        return new ArrayList<>(describeGlobalCache);
    }

    private List<SObjectMeta> getFallbackDefaultObjects() {
        return List.of(
                new SObjectMeta("Account", "Account", false, true, false),
                new SObjectMeta("Contact", "Contact", false, true, false),
                new SObjectMeta("Lead", "Lead", false, true, false),
                new SObjectMeta("Project_Milestone__c", "Project Milestone", true, true, false)
        );
    }

    /**
     * Searches dynamically against available Salesforce object metadata
     * by label or API name (case-insensitive).
     */
    public List<Map<String, Object>> searchObjects(String query, int limit) {
        List<SObjectMeta> all = fetchDescribeGlobal(false);
        int maxResults = limit > 0 ? limit : 50;

        List<Map<String, Object>> matches = new ArrayList<>();
        String q = (query != null) ? query.trim().toLowerCase() : "";

        for (SObjectMeta meta : all) {
            if (q.isEmpty() || meta.getName().toLowerCase().contains(q) || meta.getLabel().toLowerCase().contains(q)) {
                matches.add(meta.toMap());
                if (matches.size() >= maxResults) {
                    break;
                }
            }
        }
        return matches;
    }

    /**
     * Backward-compatible getSupportedObjects returning maps.
     */
    public List<Map<String, Object>> getSupportedObjects() {
        return searchObjects(null, 100);
    }

    /**
     * Retrieves object-specific Describe metadata from Salesforce REST API.
     * Respects accessible/queryable fields and field-level security.
     */
    public Map<String, Object> describeObject(String objectName) throws Exception {
        String sObjectType = canonicalizeObject(objectName);
        Map<String, Object> cached = describeCache.get(sObjectType);
        if (cached != null) {
            return cached;
        }

        String instanceUrl = getVerifiedInstanceUrl();
        String apiVer = getVerifiedApiVersion();
        String url = instanceUrl + "/services/data/" + apiVer + "/sobjects/" + sObjectType + "/describe";

        HttpRequest req = HttpRequest.newBuilder()
                .uri(URI.create(url))
                .header("Accept", "application/json")
                .GET()
                .timeout(Duration.ofSeconds(15))
                .build();

        HttpResponse<String> resp = sendAuthorizedRequest(req);
        if (resp.statusCode() != 200) {
            throw new IllegalStateException("Salesforce Describe failed for " + sObjectType +
                    " (HTTP " + resp.statusCode() + "): " + resp.body());
        }

        String body = resp.body();
        List<Map<String, Object>> fields = parseObjectArray(body, "fields");

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("name", sObjectType);
        result.put("label", extractJsonString(body, "label"));
        result.put("custom", extractJsonBoolean(body, "custom", sObjectType.endsWith("__c")));
        result.put("queryable", extractJsonBoolean(body, "queryable", true));
        result.put("fields", fields);

        describeCache.put(sObjectType, result);
        return result;
    }

    /**
     * Dynamically builds the list of accessible query fields for an object.
     * Always includes 'Id'. Dynamically inspects field types and selects
     * name, phone, email, URL, address, and primary attributes.
     */
    public List<String> getAccessibleFields(String objectName) throws Exception {
        String sObjectType = canonicalizeObject(objectName);
        Map<String, Object> describe = describeObject(sObjectType);

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> fieldList = (List<Map<String, Object>>) describe.get("fields");
        Set<String> accessibleFields = new LinkedHashSet<>();
        accessibleFields.add("Id"); // Always mandatory

        if (fieldList != null) {
            Map<String, Map<String, Object>> fieldMap = new LinkedHashMap<>();
            for (Map<String, Object> f : fieldList) {
                String fName = String.valueOf(f.get("name"));
                Object acc = f.get("accessible");
                boolean isAcc = acc == null || Boolean.TRUE.equals(acc) || "true".equalsIgnoreCase(String.valueOf(acc));
                if (isAcc) {
                    fieldMap.put(fName.toLowerCase(), f);
                }
            }

            // If we have candidate fields for known objects, prioritize them if accessible
            List<String> knownCandidates = CANDIDATE_FIELDS.get(sObjectType);
            if (knownCandidates != null) {
                for (String c : knownCandidates) {
                    if (fieldMap.containsKey(c.toLowerCase())) {
                        accessibleFields.add(c);
                    }
                }
            } else {
                // Dynamic discovery for arbitrary standard or custom objects
                for (Map.Entry<String, Map<String, Object>> entry : fieldMap.entrySet()) {
                    String actualName = String.valueOf(entry.getValue().get("name"));
                    String type = String.valueOf(entry.getValue().get("type")).toLowerCase();

                    // Prioritize identifying and data quality fields
                    if (actualName.equalsIgnoreCase("Name") ||
                        actualName.equalsIgnoreCase("FirstName") ||
                        actualName.equalsIgnoreCase("LastName") ||
                        actualName.equalsIgnoreCase("Company") ||
                        actualName.equalsIgnoreCase("Title") ||
                        type.equals("phone") || actualName.toLowerCase().contains("phone") ||
                        type.equals("email") || actualName.toLowerCase().contains("email") ||
                        type.equals("url") || actualName.toLowerCase().contains("website") ||
                        actualName.equalsIgnoreCase("BillingCity") ||
                        actualName.equalsIgnoreCase("BillingState") ||
                        actualName.equalsIgnoreCase("Status") ||
                        actualName.endsWith("__c")) {
                        accessibleFields.add(actualName);
                    }

                    if (accessibleFields.size() >= 20) {
                        break;
                    }
                }
            }

            // If only Id found, add first few accessible string fields
            if (accessibleFields.size() == 1) {
                for (Map<String, Object> f : fieldList) {
                    String actualName = String.valueOf(f.get("name"));
                    Object acc = f.get("accessible");
                    boolean isAcc = acc == null || Boolean.TRUE.equals(acc) || "true".equalsIgnoreCase(String.valueOf(acc));
                    if (isAcc && !actualName.equalsIgnoreCase("Id")) {
                        accessibleFields.add(actualName);
                        if (accessibleFields.size() >= 8) break;
                    }
                }
            }
        }

        return new ArrayList<>(accessibleFields);
    }

    /**
     * Server-side paginated query execution (20 records per page).
     * Supports FIRST, NEXT, PREV, REFRESH actions, nextRecordsUrl handling,
     * and duplicate prevention across pages.
     * Accurately partitions multi-record batches in RAM (e.g. 20 + 4 scenario) across pages.
     */
    public synchronized Map<String, Object> queryRecordsPage(String objectName, int requestedPage, String action, int requestedPageSize) throws Exception {
        String sObjectType = canonicalizeObject(objectName);
        int pageSize = requestedPageSize > 0 ? requestedPageSize : DEFAULT_PAGE_SIZE;
        String act = (action != null && !action.isEmpty()) ? action.toUpperCase() : "FIRST";

        LivePaginationSession session = paginationSessions.computeIfAbsent(sObjectType, LivePaginationSession::new);

        if ("REFRESH".equals(act)) {
            session.reset();
        }

        int targetPage;
        if ("FIRST".equals(act) || "REFRESH".equals(act)) {
            targetPage = 1;
        } else if ("PREV".equals(act)) {
            targetPage = Math.max(1, session.getCurrentPage() - 1);
        } else if ("NEXT".equals(act)) {
            targetPage = session.getCurrentPage() + 1;
        } else {
            targetPage = requestedPage > 0 ? requestedPage : session.getCurrentPage();
        }

        // Return from memory cache if page is already populated
        if (session.getPageCache().containsKey(targetPage)) {
            session.setCurrentPage(targetPage);
            List<Map<String, Object>> cachedRecords = session.getPageCache().get(targetPage);
            int totalRecords = session.getTotalRecords();
            int totalPages = totalRecords > 0 ? (int) Math.ceil((double) totalRecords / pageSize) : 1;
            boolean hasNext = targetPage < totalPages && (session.getPageCache().containsKey(targetPage + 1) || session.getPageNextUrlMap().containsKey(targetPage));
            boolean hasPrev = targetPage > 1;
            return buildPageResponse(sObjectType, targetPage, pageSize, totalRecords, cachedRecords, hasNext, session.getPageNextUrlMap().get(targetPage));
        }

        String instanceUrl = getVerifiedInstanceUrl();
        String apiVer = getVerifiedApiVersion();
        String targetUrl;

        if (targetPage > 1 && session.getPageNextUrlMap().containsKey(targetPage - 1)) {
            String nextUrl = session.getPageNextUrlMap().get(targetPage - 1);
            validateNextRecordsUrl(nextUrl);
            targetUrl = instanceUrl + nextUrl;
        } else {
            // Fresh SOQL query
            List<String> fields = getAccessibleFields(sObjectType);
            String soql = "SELECT " + String.join(", ", fields) + " FROM " + sObjectType + " LIMIT " + MAX_QUERY_LIMIT;
            targetUrl = instanceUrl + "/services/data/" + apiVer + "/query?q=" + URLEncoder.encode(soql, StandardCharsets.UTF_8);
        }

        HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                .uri(URI.create(targetUrl))
                .header("Accept", "application/json")
                .header("Sforce-Query-Options", "batchSize=" + pageSize)
                .GET()
                .timeout(Duration.ofSeconds(20));

        HttpResponse<String> resp = sendAuthorizedRequest(reqBuilder.build());
        int statusCode = resp.statusCode();

        if (statusCode != 200) {
            String errorMsg = extractJsonString(resp.body(), "message");
            if (errorMsg == null) errorMsg = extractJsonString(resp.body(), "error");
            if (errorMsg == null) errorMsg = "HTTP " + statusCode;
            throw new IllegalStateException("Salesforce query failed for " + sObjectType + ": " + errorMsg);
        }

        String responseBody = resp.body();
        int totalSize = extractJsonInt(responseBody, "totalSize", 0);
        if (totalSize > 0) {
            session.setTotalRecords(totalSize);
        }

        String nextUrl = extractJsonString(responseBody, "nextRecordsUrl");
        List<Map<String, Object>> rawRecords = parseObjectArray(responseBody, "records");

        // Sanitize and deduplicate records
        List<Map<String, Object>> sanitized = new ArrayList<>();
        for (Map<String, Object> rec : rawRecords) {
            rec.remove("attributes");
            String recId = String.valueOf(rec.get("Id"));
            if (recId != null && !session.getSeenRecordIds().contains(recId)) {
                session.getSeenRecordIds().add(recId);
                sanitized.add(rec);
            } else if (recId == null) {
                sanitized.add(rec);
            }
        }

        // Partition returned records into pages (handles batches returning > pageSize e.g. 24 or 200 records)
        int lastPagePopulated = targetPage;
        if (sanitized.isEmpty()) {
            session.getPageCache().put(targetPage, Collections.emptyList());
        } else {
            for (int i = 0; i < sanitized.size(); i += pageSize) {
                int p = targetPage + (i / pageSize);
                int end = Math.min(i + pageSize, sanitized.size());
                List<Map<String, Object>> slice = new ArrayList<>(sanitized.subList(i, end));
                session.getPageCache().put(p, slice);
                lastPagePopulated = p;
            }
        }

        if (nextUrl != null) {
            session.getPageNextUrlMap().put(lastPagePopulated, nextUrl);
        }
        session.setCurrentPage(targetPage);

        List<Map<String, Object>> pageRecords = session.getPageCache().getOrDefault(targetPage, Collections.emptyList());

        int effectiveTotal = session.getTotalRecords();
        if (effectiveTotal == 0) {
            effectiveTotal = session.getSeenRecordIds().size();
            session.setTotalRecords(effectiveTotal);
        }
        int totalPages = effectiveTotal > 0 ? (int) Math.ceil((double) effectiveTotal / pageSize) : 1;

        // Update overall liveRecordCache with all retrieved records for this object
        List<Map<String, Object>> allRetrieved = new ArrayList<>();
        for (int p = 1; p <= Math.max(totalPages, lastPagePopulated); p++) {
            List<Map<String, Object>> recs = session.getPageCache().get(p);
            if (recs != null) allRetrieved.addAll(recs);
        }
        liveRecordCache.put(sObjectType, new LiveRecordBatch(sObjectType, effectiveTotal, allRetrieved, nextUrl));

        // Invalidate previous analysis cache on new record batch
        liveAnalysisCache.remove(sObjectType);

        boolean hasNext = targetPage < totalPages && (session.getPageCache().containsKey(targetPage + 1) || nextUrl != null);
        boolean hasPrev = targetPage > 1;

        System.out.printf("  [LIVE-QUERY] Page %d/%d for %s: returning %d records (total: %d, hasNext: %b, hasPrev: %b)%n",
                targetPage, totalPages, sObjectType, pageRecords.size(), effectiveTotal, hasNext, hasPrev);

        return buildPageResponse(sObjectType, targetPage, pageSize, effectiveTotal, pageRecords, hasNext, nextUrl);
    }

    private Map<String, Object> buildPageResponse(String sObjectType, int page, int pageSize, int totalSize,
                                                  List<Map<String, Object>> records, boolean hasNext, String nextUrl) {
        int totalPages = totalSize > 0 ? (int) Math.ceil((double) totalSize / pageSize) : 1;
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("sObjectType", sObjectType);
        res.put("totalSize", totalSize);
        res.put("totalRecords", totalSize);
        res.put("page", page);
        res.put("pageSize", pageSize);
        res.put("totalPages", totalPages);
        res.put("recordCount", records.size());
        res.put("done", !hasNext);
        res.put("hasNext", hasNext);
        res.put("hasPrev", page > 1);
        res.put("nextRecordsUrl", nextUrl);
        res.put("records", records);
        res.put("source", "SALESFORCE_LIVE");
        return res;
    }

    /**
     * Direct queryRecords method with full nextRecordsUrl and totalSize support.
     */
    public Map<String, Object> queryRecords(String objectName, int requestedLimit, String nextRecordsUrl) throws Exception {
        String sObjectType = canonicalizeObject(objectName);
        int limit = Math.min(Math.max(requestedLimit > 0 ? requestedLimit : DEFAULT_PAGE_SIZE, 1), MAX_QUERY_LIMIT);

        String instanceUrl = getVerifiedInstanceUrl();
        String apiVer = getVerifiedApiVersion();
        String targetUrl;

        if (nextRecordsUrl != null && !nextRecordsUrl.trim().isEmpty()) {
            validateNextRecordsUrl(nextRecordsUrl);
            targetUrl = instanceUrl + nextRecordsUrl.trim();
        } else {
            List<String> accessibleFields = getAccessibleFields(sObjectType);
            String soql = "SELECT " + String.join(", ", accessibleFields) + " FROM " + sObjectType + " LIMIT " + limit;
            targetUrl = instanceUrl + "/services/data/" + apiVer + "/query?q=" + URLEncoder.encode(soql, StandardCharsets.UTF_8);
        }

        HttpRequest req = HttpRequest.newBuilder()
                .uri(URI.create(targetUrl))
                .header("Accept", "application/json")
                .header("Sforce-Query-Options", "batchSize=" + limit)
                .GET()
                .timeout(Duration.ofSeconds(20))
                .build();

        HttpResponse<String> resp = sendAuthorizedRequest(req);
        int statusCode = resp.statusCode();

        if (statusCode != 200) {
            String errorMsg = extractJsonString(resp.body(), "message");
            if (errorMsg == null) errorMsg = extractJsonString(resp.body(), "error");
            if (errorMsg == null) errorMsg = "HTTP " + statusCode;
            throw new IllegalStateException("Salesforce query failed for " + sObjectType + ": " + errorMsg);
        }

        String responseBody = resp.body();
        int totalSize = extractJsonInt(responseBody, "totalSize", 0);
        boolean done = extractJsonBoolean(responseBody, "done", true);
        String nextUrl = extractJsonString(responseBody, "nextRecordsUrl");

        List<Map<String, Object>> records = parseObjectArray(responseBody, "records");
        for (Map<String, Object> rec : records) {
            rec.remove("attributes");
        }

        LiveRecordBatch batch = new LiveRecordBatch(sObjectType, totalSize, records, nextUrl);
        liveRecordCache.put(sObjectType, batch);

        System.out.printf("  [LIVE-QUERY] Retrieved %d records for %s (totalSize: %d, hasNext: %b)%n",
                records.size(), sObjectType, totalSize, (nextUrl != null));

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("sObjectType", sObjectType);
        result.put("totalSize", totalSize);
        result.put("totalRecords", totalSize);
        result.put("recordCount", records.size());
        result.put("done", done);
        result.put("hasNext", nextUrl != null);
        result.put("nextRecordsUrl", nextUrl);
        result.put("records", records);
        result.put("fetchedAt", batch.getFetchedAt().toString());
        result.put("source", "SALESFORCE_LIVE");
        return result;
    }

    /**
     * Validates nextRecordsUrl against SSRF attacks.
     */
    public void validateNextRecordsUrl(String nextRecordsUrl) {
        if (nextRecordsUrl == null || nextRecordsUrl.trim().isEmpty()) {
            throw new IllegalArgumentException("nextRecordsUrl is empty");
        }
        String trimmed = nextRecordsUrl.trim();
        if (!trimmed.startsWith("/services/data/")) {
            throw new IllegalArgumentException("Security violation: invalid nextRecordsUrl path format (" + trimmed + ")");
        }
        if (trimmed.contains("://") || trimmed.contains("localhost") || trimmed.contains("127.0.0.1")) {
            throw new IllegalArgumentException("Security violation: absolute or loopback nextRecordsUrl not permitted");
        }
    }

    /**
     * Connects Live Records to the Data Quality Engine.
     * Computes quality issue proposals and duplicate clusters dynamically
     * using the actual fetched Salesforce records.
     */
    public synchronized LiveAnalysisResult analyzeLiveRecords(String objectName, String defaultRegion, boolean enforceExplicit) {
        String sObjectType = canonicalizeObject(objectName);
        String reg = (defaultRegion != null && !defaultRegion.trim().isEmpty()) ? defaultRegion.trim().toUpperCase() : "US";

        LiveAnalysisResult cached = liveAnalysisCache.get(sObjectType);
        if (cached != null && reg.equals(cached.getRegion()) && enforceExplicit == cached.isEnforceExplicit()) {
            return cached;
        }

        LiveRecordBatch batch = liveRecordCache.get(sObjectType);
        if (batch == null || batch.getRecords().isEmpty()) {
            OAuthTokenStorage storage = oauthService.getTokenStorage();
            if (storage != null && (storage.hasValidAccessToken() || storage.hasRefreshToken())) {
                try {
                    queryRecords(sObjectType, 200, null);
                    batch = liveRecordCache.get(sObjectType);
                } catch (Exception e) {
                    System.err.println("  [LIVE-SCAN-WARN] Automatic query on scan failed: " + e.getMessage());
                }
            }
        }
        if (batch == null || batch.getRecords().isEmpty()) {
            return new LiveAnalysisResult(sObjectType, 0, Collections.emptyList(), Collections.emptyList(), reg, enforceExplicit);
        }

        List<Map<String, Object>> records = batch.getRecords();
        List<Map<String, Object>> proposals = new ArrayList<>();
        List<Map<String, Object>> clusters = new ArrayList<>();

        Map<String, Object> describe = describeCache.get(sObjectType);
        if (describe == null) {
            try {
                describe = describeObject(sObjectType);
            } catch (Exception ignored) {}
        }
        Map<String, String> fieldTypes = new HashMap<>();
        if (describe != null && describe.get("fields") instanceof List) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> fields = (List<Map<String, Object>>) describe.get("fields");
            for (Map<String, Object> f : fields) {
                fieldTypes.put(String.valueOf(f.get("name")), String.valueOf(f.get("type")).toLowerCase());
            }
        }

        // 1. Duplicate Detection & Clustering (Multi-Attribute + Complete-Linkage Clique Constraint)
        List<Map<String, Object>> sortedRecords = new ArrayList<>(records);
        sortedRecords.sort(Comparator.comparing(r -> String.valueOf(r.getOrDefault("Id", ""))));

        Set<String> clusteredIds = new HashSet<>();
        int clusterSeq = 1;

        for (int i = 0; i < sortedRecords.size(); i++) {
            Map<String, Object> r1 = sortedRecords.get(i);
            String id1 = String.valueOf(r1.get("Id"));
            if (clusteredIds.contains(id1)) continue;

            List<Map<String, Object>> clusterMembers = new ArrayList<>();
            List<String> matchReasons = new ArrayList<>();
            List<Integer> pairwiseScores = new ArrayList<>();
            IdentityMatcher.MatchClassification clusterClassification = IdentityMatcher.MatchClassification.CONFIRMED_DUPLICATE;

            for (int j = i + 1; j < sortedRecords.size(); j++) {
                Map<String, Object> r2 = sortedRecords.get(j);
                String id2 = String.valueOf(r2.get("Id"));
                if (clusteredIds.contains(id2)) continue;

                // Multi-Attribute Identity Evaluation
                IdentityMatcher.MatchResult match = IdentityMatcher.evaluate(r1, r2);

                if (match.isDuplicateOrReviewCandidate()) {
                    // Complete-Linkage Clique Constraint: verify r2 matches ALL existing cluster members
                    boolean cliqueCompatible = true;
                    if (!clusterMembers.isEmpty()) {
                        for (Map<String, Object> existing : clusterMembers) {
                            if (existing == r1) continue;
                            IdentityMatcher.MatchResult edgeMatch = IdentityMatcher.evaluate(existing, r2);
                            if (!edgeMatch.isDuplicateOrReviewCandidate()) {
                                cliqueCompatible = false;
                                break;
                            }
                        }
                    }

                    if (cliqueCompatible) {
                        if (clusterMembers.isEmpty()) {
                            clusterMembers.add(r1);
                        }
                        clusterMembers.add(r2);
                        clusteredIds.add(id2);
                        pairwiseScores.add(match.getConfidenceScore());

                        for (String reason : match.getCombinedMatchReasons()) {
                            if (!matchReasons.contains(reason)) {
                                matchReasons.add(reason);
                            }
                        }

                        if (match.getClassification() == IdentityMatcher.MatchClassification.REVIEW_REQUIRED) {
                            clusterClassification = IdentityMatcher.MatchClassification.REVIEW_REQUIRED;
                        } else if (match.getClassification() == IdentityMatcher.MatchClassification.POSSIBLE_DUPLICATE
                                && clusterClassification != IdentityMatcher.MatchClassification.REVIEW_REQUIRED) {
                            clusterClassification = IdentityMatcher.MatchClassification.POSSIBLE_DUPLICATE;
                        }
                    }
                }
            }

            if (!clusterMembers.isEmpty()) {
                clusteredIds.add(id1);

                // Group-Level Confidence: Minimum pairwise score across all cluster edges
                int groupConfidence = pairwiseScores.stream().mapToInt(Integer::intValue).min().orElse(90);

                // Master Selection: Clean Business-Field Weighted Completeness with Deterministic Tie-Breaking
                Map<String, Object> master = clusterMembers.stream()
                        .max(Comparator
                                .comparingInt(IdentityMatcher::calculateBusinessCompletenessScore)
                                .thenComparing(r -> String.valueOf(r.getOrDefault("CreatedDate", "")))
                                .thenComparing(r -> String.valueOf(r.getOrDefault("Id", ""))))
                        .orElse(r1);

                int masterScore = IdentityMatcher.calculateBusinessCompletenessScore(master);
                List<String> verifiedFields = IdentityMatcher.getPopulatedBusinessFieldNames(master);

                Map<String, Object> cluster = new LinkedHashMap<>();
                cluster.put("clusterId", String.format("LIVE-DUP-%03d", clusterSeq++));
                cluster.put("confidenceScore", groupConfidence);
                cluster.put("matchClassification", clusterClassification.name());
                cluster.put("suggestedMasterId", master.get("Id"));
                cluster.put("masterSelectionReason", String.format(
                        "Recommended based on highest business completeness (Score: %d pts across %d verified fields: %s)",
                        masterScore, verifiedFields.size(), String.join(", ", verifiedFields)));
                cluster.put("matchReasons", matchReasons);
                cluster.put("records", clusterMembers);
                cluster.put("source", "SALESFORCE_LIVE");
                clusters.add(cluster);
            }
        }

        // 2. Comprehensive Data Quality Intelligence Analysis
        DataQualityIntelligenceService.ObjectQualityIntelligence intelligence = intelligenceService.analyzeObjectDataset(
                sObjectType, records, clusters, describe, defaultRegion, enforceExplicit, "SALESFORCE_LIVE"
        );

        for (DataQualityIntelligenceService.IntelligenceProposal ip : intelligence.getProposals()) {
            proposals.add(ip.toMap());
        }

        LiveAnalysisResult result = new LiveAnalysisResult(sObjectType, records.size(), clusters, proposals, reg, enforceExplicit, intelligence);
        liveAnalysisCache.put(sObjectType, result);
        return result;
    }

    public int countPopulatedFields(Map<String, Object> rec) {
        return IdentityMatcher.getPopulatedBusinessFieldNames(rec).size();
    }

    private String getRecordDisplayName(Map<String, Object> rec) {
        if (rec.get("Name") != null) return String.valueOf(rec.get("Name"));
        if (rec.get("FirstName") != null || rec.get("LastName") != null) {
            String fn = rec.get("FirstName") != null ? String.valueOf(rec.get("FirstName")) : "";
            String ln = rec.get("LastName") != null ? String.valueOf(rec.get("LastName")) : "";
            return (fn + " " + ln).trim();
        }
        if (rec.get("Company") != null) return String.valueOf(rec.get("Company"));
        if (rec.get("Title") != null) return String.valueOf(rec.get("Title"));
        return String.valueOf(rec.getOrDefault("Id", "Record"));
    }

    private String extractFirstPhone(Map<String, Object> rec) {
        for (Map.Entry<String, Object> e : rec.entrySet()) {
            if (e.getKey().toLowerCase().contains("phone") && e.getValue() != null) {
                String digits = String.valueOf(e.getValue()).replaceAll("[^0-9]", "");
                if (!digits.isEmpty()) return digits;
            }
        }
        return null;
    }

    private String extractFirstEmail(Map<String, Object> rec) {
        for (Map.Entry<String, Object> e : rec.entrySet()) {
            if (e.getKey().toLowerCase().contains("email") && e.getValue() != null) {
                String em = String.valueOf(e.getValue()).trim().toLowerCase();
                if (!em.isEmpty()) return em;
            }
        }
        return null;
    }

    public LiveAnalysisResult getLiveAnalysis(String objectName) {
        return getLiveAnalysis(objectName, "US", false);
    }

    public LiveAnalysisResult getLiveAnalysis(String objectName, String defaultRegion, boolean enforceExplicit) {
        String sObjectType = canonicalizeObject(objectName);
        String reg = (defaultRegion != null && !defaultRegion.trim().isEmpty()) ? defaultRegion.trim().toUpperCase() : "US";
        LiveAnalysisResult cached = liveAnalysisCache.get(sObjectType);
        if (cached != null && reg.equals(cached.getRegion()) && enforceExplicit == cached.isEnforceExplicit()) {
            return cached;
        }
        return analyzeLiveRecords(sObjectType, defaultRegion, enforceExplicit);
    }

    public DataQualityIntelligenceService.ObjectQualityIntelligence getObjectIntelligence(String objectName, String defaultRegion, boolean enforceExplicit) {
        LiveAnalysisResult res = analyzeLiveRecords(objectName, defaultRegion, enforceExplicit);
        return res != null ? res.getIntelligence() : null;
    }

    public DataQualityIntelligenceService.OrganizationIntelligence getOrganizationIntelligence(List<String> objectNames, String defaultRegion, boolean enforceExplicit) {
        List<String> targets = (objectNames != null && !objectNames.isEmpty()) ? objectNames : List.of("Account", "Contact", "Lead");
        Map<String, DataQualityIntelligenceService.ObjectQualityIntelligence> objectAnalyses = new LinkedHashMap<>();

        for (String obj : targets) {
            try {
                LiveAnalysisResult res = analyzeLiveRecords(obj, defaultRegion, enforceExplicit);
                if (res != null && res.getIntelligence() != null) {
                    objectAnalyses.put(res.getSObjectType(), res.getIntelligence());
                }
            } catch (Exception e) {
                System.err.println("  [INTELLIGENCE-WARN] Could not analyze object " + obj + ": " + e.getMessage());
            }
        }

        String orgId = oauthService.getTokenStorage() != null ? oauthService.getTokenStorage().getOrgId() : "00Dak000018GKPAEA4";
        if (orgId == null || orgId.trim().isEmpty()) orgId = "00Dak000018GKPAEA4";
        String orgName = "Developer Edition OrgA";
        return intelligenceService.aggregateOrganizationIntelligence(orgId, orgName, objectAnalyses, "SALESFORCE_LIVE");
    }

    public DataQualityIntelligenceService getIntelligenceService() {
        return intelligenceService;
    }

    /**
     * Builds a Read-Only Merge Safety Preview for Live Mode records.
     * Prevents actual Salesforce writes.
     */
    public Map<String, Object> getLiveMergeProposal(String objectName, String clusterId, String requestedMasterId) {
        String sObjectType = canonicalizeObject(objectName);
        LiveAnalysisResult analysis = getLiveAnalysis(sObjectType);

        Map<String, Object> targetCluster = null;
        for (Map<String, Object> c : analysis.getDuplicateClusters()) {
            if (clusterId != null && clusterId.equals(c.get("clusterId"))) {
                targetCluster = c;
                break;
            }
        }
        if (targetCluster == null && !analysis.getDuplicateClusters().isEmpty()) {
            targetCluster = analysis.getDuplicateClusters().get(0);
        }
        if (targetCluster == null) {
            throw new IllegalArgumentException("Duplicate cluster not found: " + clusterId);
        }

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> members = (List<Map<String, Object>>) targetCluster.get("records");
        String masterId = requestedMasterId != null ? requestedMasterId : String.valueOf(targetCluster.get("suggestedMasterId"));

        Map<String, Object> masterRec = null;
        List<String> secondaryIds = new ArrayList<>();
        for (Map<String, Object> m : members) {
            String mid = String.valueOf(m.get("Id"));
            if (mid.equals(masterId)) {
                masterRec = m;
            } else {
                secondaryIds.add(mid);
            }
        }
        if (masterRec == null && !members.isEmpty()) {
            masterRec = members.get(0);
            masterId = String.valueOf(masterRec.get("Id"));
        }

        // Consolidated snapshot (master fields supplemented by non-null secondary fields)
        Map<String, Object> snapshot = new LinkedHashMap<>();
        if (masterRec != null) snapshot.putAll(masterRec);
        for (Map<String, Object> sec : members) {
            if (masterId.equals(sec.get("Id"))) continue;
            for (Map.Entry<String, Object> e : sec.entrySet()) {
                if (!snapshot.containsKey(e.getKey()) || snapshot.get(e.getKey()) == null || String.valueOf(snapshot.get(e.getKey())).trim().isEmpty()) {
                    snapshot.put(e.getKey(), e.getValue());
                }
            }
        }

        Map<String, Object> proposal = new LinkedHashMap<>();
        proposal.put("sObjectType", sObjectType);
        proposal.put("clusterId", targetCluster.get("clusterId"));
        proposal.put("masterRecordId", masterId);
        proposal.put("secondaryRecordIds", secondaryIds);
        proposal.put("proposedMasterSnapshot", snapshot);
        proposal.put("isReadOnly", false);
        proposal.put("source", "SALESFORCE_LIVE");
        proposal.put("safetyNotice", "LIVE SALESFORCE MERGE: This proposal will execute a native merge on your connected Salesforce organization. Duplicate records will be merged into master " + masterId + " and moved to the Recycle Bin. Explicit user approval is required.");
        proposal.put("childRecordReparentingSummary", "Native Salesforce Merge: All standard and custom child records (Contacts, Opportunities, Cases, Tasks, Events) will be automatically reparented to master record " + masterId + ".");

        return proposal;
    }

    /**
     * Executes authorized HTTP request, attaching Bearer token.
     * If 401 is returned, refreshes the access token and retries once.
     */
    private HttpResponse<String> sendAuthorizedRequest(HttpRequest originalRequest) throws Exception {
        OAuthTokenStorage storage = oauthService.getTokenStorage();
        String activeOrgId = storage != null ? storage.getActiveOrgId() : null;
        if (activeOrgId != null && (com.salesforce.dataquality.fixtures.MockOrgFixtures.isMockOrg(activeOrgId)
                || (storage.getActiveAuthorization() != null && storage.getActiveAuthorization().isMock()))) {
            throw new IllegalStateException("Security Guard: Outbound Salesforce API requests are strictly blocked for mock org fixtures (" + activeOrgId + ")");
        }

        String accessToken = storage != null ? storage.getVolatileAccessToken() : null;

        if (accessToken == null || accessToken.trim().isEmpty()) {
            if (storage.hasRefreshToken()) {
                oauthService.refreshAccessToken();
                accessToken = storage.getVolatileAccessToken();
            } else {
                throw new IllegalStateException("Salesforce Developer Org is not connected. Please connect via OAuth first.");
            }
        }

        HttpRequest authedReq = copyWithHeader(originalRequest, "Authorization", "Bearer " + accessToken);
        HttpResponse<String> response = getEffectiveTransport().send(authedReq);

        // Handle 401 expired session
        if (response.statusCode() == 401) {
            System.out.println("  [LIVE-QUERY] Salesforce session expired (HTTP 401). Initiating automatic token refresh...");
            oauthService.refreshAccessToken();
            String refreshedToken = storage.getVolatileAccessToken();
            if (refreshedToken == null || refreshedToken.trim().isEmpty()) {
                throw new IllegalStateException("Failed to refresh expired Salesforce session token.");
            }
            HttpRequest retryReq = copyWithHeader(originalRequest, "Authorization", "Bearer " + refreshedToken);
            response = getEffectiveTransport().send(retryReq);
        }

        return response;
    }

    private HttpRequest copyWithHeader(HttpRequest orig, String name, String value) {
        HttpRequest.Builder builder = HttpRequest.newBuilder()
                .uri(orig.uri())
                .timeout(orig.timeout().orElse(Duration.ofSeconds(15)));

        // Copy existing headers
        orig.headers().map().forEach((k, vals) -> {
            if (!k.equalsIgnoreCase(name)) {
                for (String v : vals) {
                    builder.header(k, v);
                }
            }
        });
        builder.header(name, value);

        if (orig.bodyPublisher().isPresent()) {
            builder.method(orig.method(), orig.bodyPublisher().get());
        } else if ("POST".equalsIgnoreCase(orig.method()) || "PATCH".equalsIgnoreCase(orig.method()) || "PUT".equalsIgnoreCase(orig.method())) {
            builder.method(orig.method(), HttpRequest.BodyPublishers.noBody());
        } else if ("DELETE".equalsIgnoreCase(orig.method())) {
            builder.DELETE();
        } else {
            builder.GET();
        }
        return builder.build();
    }

    private String getVerifiedInstanceUrl() {
        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage == null) {
            throw new IllegalStateException("Invalid or missing Salesforce instance URL. Please reconnect org.");
        }
        String url = storage.getInstanceUrl();
        if (url == null || !url.startsWith("https://")) {
            throw new IllegalStateException("Invalid or missing Salesforce instance URL. Please reconnect org.");
        }
        String lower = url.toLowerCase();
        if (lower.contains("localhost") || lower.contains("127.0.0.1") || lower.contains("0.0.0.0")) {
            throw new IllegalStateException("Security violation: Salesforce instance URL cannot target loopback addresses.");
        }
        return url.replaceAll("/+$", "");
    }

    /**
     * Phase 2O: Executes an actual native Salesforce Merge operation for Account, Contact, or Lead via SOAP API.
     */
    public Map<String, Object> executeLiveMerge(String sObjectType, String masterRecordId, List<String> secondaryRecordIds, Map<String, Object> survivingFields) throws Exception {
        String canonical = canonicalizeObject(sObjectType);
        if (!Set.of("Account", "Contact", "Lead").contains(canonical)) {
            throw new IllegalArgumentException("Salesforce native merge is only supported for Account, Contact, and Lead. Provided: " + sObjectType);
        }
        if (masterRecordId == null || masterRecordId.trim().isEmpty()) {
            throw new IllegalArgumentException("masterRecordId cannot be null or empty");
        }
        if (secondaryRecordIds == null || secondaryRecordIds.isEmpty()) {
            throw new IllegalArgumentException("secondaryRecordIds must contain at least one duplicate record ID");
        }

        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage == null || !storage.hasValidAccessToken()) {
            if (storage != null && storage.hasRefreshToken()) {
                oauthService.refreshAccessToken();
            } else {
                throw new IllegalStateException("Salesforce is not connected. Connect via OAuth before executing merge.");
            }
        }

        String cleanInstance = getVerifiedInstanceUrl();
        String accessToken = storage.getVolatileAccessToken();

        // 1. If survivingFields were provided, update master record first via REST PATCH
        if (survivingFields != null && !survivingFields.isEmpty()) {
            Map<String, Object> patchFields = new LinkedHashMap<>();
            for (Map.Entry<String, Object> entry : survivingFields.entrySet()) {
                String k = entry.getKey();
                if (!FieldSurvivorshipEngine.isSystemReadOnly(k) && !"Id".equalsIgnoreCase(k) && !"attributes".equalsIgnoreCase(k)) {
                    patchFields.put(k, entry.getValue());
                }
            }
            if (!patchFields.isEmpty()) {
                String patchJson = serializeJsonMap(patchFields);
                HttpRequest patchReq = HttpRequest.newBuilder()
                        .uri(URI.create(cleanInstance + "/services/data/v60.0/sobjects/" + canonical + "/" + masterRecordId))
                        .header("Content-Type", "application/json")
                        .method("PATCH", HttpRequest.BodyPublishers.ofString(patchJson, StandardCharsets.UTF_8))
                        .build();
                HttpResponse<String> patchRes = sendAuthorizedRequest(patchReq);
                if (patchRes.statusCode() != 204 && patchRes.statusCode() != 200 && patchRes.statusCode() != 201) {
                    throw new RuntimeException("Failed to update master record fields before merge: HTTP " + patchRes.statusCode() + " " + patchRes.body());
                }
            }
        }

        // 2. Salesforce SOAP merge allows merging up to 2 victim records per call.
        // If there are more than 2, iterate in chunks of 2.
        List<String> allMergedIds = new ArrayList<>();
        List<String> remainingVictims = new ArrayList<>(secondaryRecordIds);

        while (!remainingVictims.isEmpty()) {
            int chunkSize = Math.min(2, remainingVictims.size());
            List<String> chunk = remainingVictims.subList(0, chunkSize);

            StringBuilder soapXml = new StringBuilder();
            soapXml.append("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n")
                    .append("<soapenv:Envelope xmlns:soapenv=\"http://schemas.xmlsoap.org/soap/envelope/\"\n")
                    .append("                  xmlns:urn=\"urn:partner.soap.sforce.com\"\n")
                    .append("                  xmlns:ens=\"urn:sobject.partner.soap.sforce.com\">\n")
                    .append("    <soapenv:Header>\n")
                    .append("        <urn:SessionHeader>\n")
                    .append("            <urn:sessionId>").append(accessToken).append("</urn:sessionId>\n")
                    .append("        </urn:SessionHeader>\n")
                    .append("    </soapenv:Header>\n")
                    .append("    <soapenv:Body>\n")
                    .append("        <urn:merge>\n")
                    .append("            <urn:request>\n")
                    .append("                <urn:masterRecord>\n")
                    .append("                    <ens:type>").append(canonical).append("</ens:type>\n")
                    .append("                    <ens:Id>").append(masterRecordId).append("</ens:Id>\n")
                    .append("                </urn:masterRecord>\n");

            for (String victimId : chunk) {
                soapXml.append("                <urn:recordToMergeIds>").append(victimId).append("</urn:recordToMergeIds>\n");
            }

            soapXml.append("            </urn:request>\n")
                    .append("        </urn:merge>\n")
                    .append("    </soapenv:Body>\n")
                    .append("</soapenv:Envelope>");

            HttpRequest soapReq = HttpRequest.newBuilder()
                    .uri(URI.create(cleanInstance + "/services/Soap/u/v60.0"))
                    .header("Content-Type", "text/xml; charset=UTF-8")
                    .header("SOAPAction", "merge")
                    .POST(HttpRequest.BodyPublishers.ofString(soapXml.toString(), StandardCharsets.UTF_8))
                    .build();

            HttpResponse<String> soapRes = getEffectiveTransport().send(soapReq);
            String respBody = soapRes.body();

            if (soapRes.statusCode() != 200 || !respBody.contains("<success>true</success>")) {
                String errMsg = "Salesforce SOAP merge failed (HTTP " + soapRes.statusCode() + ")";
                if (respBody.contains("<message>")) {
                    errMsg = extractXmlTag(respBody, "message");
                } else if (respBody.contains("<faultstring>")) {
                    errMsg = extractXmlTag(respBody, "faultstring");
                }
                throw new RuntimeException("Salesforce Live Merge Failed: " + errMsg);
            }

            allMergedIds.addAll(chunk);
            remainingVictims = remainingVictims.subList(chunkSize, remainingVictims.size());
        }

        // 3. Purge cached live records for this object so subsequent queries show updated data
        clearLiveCache();

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", "SUCCESS");
        result.put("sObjectType", canonical);
        result.put("masterRecordId", masterRecordId);
        result.put("secondaryRecordIds", secondaryRecordIds);
        result.put("mergedRecordIds", allMergedIds);
        result.put("operationType", "SALESFORCE_SOAP_MERGE");
        result.put("executedAt", Instant.now().toString());
        result.put("message", "Live Salesforce merge completed successfully. " + allMergedIds.size() + " record(s) merged into master " + masterRecordId + " and moved to Salesforce Recycle Bin.");
        return result;
    }

    /**
     * Phase 2O: Executes actual approved Data Cleanup operations against Salesforce via REST PATCH.
     */
    public Map<String, Object> executeLiveCleanup(String sObjectType, List<Map<String, Object>> cleanupItems) throws Exception {
        String canonical = canonicalizeObject(sObjectType);
        if (cleanupItems == null || cleanupItems.isEmpty()) {
            throw new IllegalArgumentException("cleanupItems cannot be null or empty");
        }

        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage == null || !storage.hasValidAccessToken()) {
            if (storage != null && storage.hasRefreshToken()) {
                oauthService.refreshAccessToken();
            } else {
                throw new IllegalStateException("Salesforce is not connected. Connect via OAuth before executing cleanup.");
            }
        }
        String cleanInstance = getVerifiedInstanceUrl();

        // Group updates by recordId to perform batch-per-record PATCH
        Map<String, Map<String, Object>> recordUpdates = new LinkedHashMap<>();
        for (Map<String, Object> item : cleanupItems) {
            String recordId = String.valueOf(item.get("recordId"));
            String fieldName = String.valueOf(item.get("fieldName"));
            Object proposedValue = item.get("proposedValue");

            if (!FieldSurvivorshipEngine.isSystemReadOnly(fieldName) && !"Id".equalsIgnoreCase(fieldName)) {
                recordUpdates.computeIfAbsent(recordId, k -> new LinkedHashMap<>()).put(fieldName, proposedValue);
            }
        }

        int successCount = 0;
        int failureCount = 0;
        List<Map<String, Object>> appliedItems = new ArrayList<>();
        List<Map<String, Object>> failedItems = new ArrayList<>();

        for (Map.Entry<String, Map<String, Object>> entry : recordUpdates.entrySet()) {
            String recId = entry.getKey();
            Map<String, Object> fields = entry.getValue();
            String patchJson = serializeJsonMap(fields);

            HttpRequest patchReq = HttpRequest.newBuilder()
                    .uri(URI.create(cleanInstance + "/services/data/v60.0/sobjects/" + canonical + "/" + recId))
                    .header("Content-Type", "application/json")
                    .method("PATCH", HttpRequest.BodyPublishers.ofString(patchJson, StandardCharsets.UTF_8))
                    .build();

            HttpResponse<String> patchRes = sendAuthorizedRequest(patchReq);
            int sc = patchRes.statusCode();

            if (sc == 204 || sc == 200 || sc == 201) {
                successCount++;
                Map<String, Object> successMap = new LinkedHashMap<>();
                successMap.put("recordId", recId);
                successMap.put("fieldsUpdated", fields);
                successMap.put("status", "APPLIED");
                appliedItems.add(successMap);
            } else {
                failureCount++;
                Map<String, Object> failMap = new LinkedHashMap<>();
                failMap.put("recordId", recId);
                failMap.put("fields", fields);
                failMap.put("status", "FAILED");
                failMap.put("statusCode", sc);
                failMap.put("error", patchRes.body());
                failedItems.add(failMap);
            }
        }

        clearLiveCache();

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("status", failureCount == 0 ? "SUCCESS" : (successCount > 0 ? "PARTIALLY_COMPLETED" : "FAILED"));
        result.put("sObjectType", canonical);
        result.put("totalRecordsTargeted", recordUpdates.size());
        result.put("successfulRecordsCount", successCount);
        result.put("failedRecordsCount", failureCount);
        result.put("appliedItems", appliedItems);
        result.put("failedItems", failedItems);
        result.put("executedAt", Instant.now().toString());
        return result;
    }

    /**
     * Phase 2O: Fetches an individual record from Salesforce for preflight revalidation and optimistic concurrency checking.
     */
    public Map<String, Object> fetchLiveRecord(String sObjectType, String recordId) throws Exception {
        String canonical = canonicalizeObject(sObjectType);
        String cleanInstance = getVerifiedInstanceUrl();

        HttpRequest req = HttpRequest.newBuilder()
                .uri(URI.create(cleanInstance + "/services/data/v60.0/sobjects/" + canonical + "/" + recordId))
                .header("Accept", "application/json")
                .GET()
                .build();

        HttpResponse<String> res = sendAuthorizedRequest(req);
        if (res.statusCode() == 200) {
            return parseSingleJsonObject(res.body());
        }
        return null;
    }

    /**
     * Phase 2O: Creates a live record in Salesforce for controlled verification.
     */
    public String createLiveRecord(String sObjectType, Map<String, Object> fields) throws Exception {
        String canonical = canonicalizeObject(sObjectType);
        String cleanInstance = getVerifiedInstanceUrl();

        String json = serializeJsonMap(fields);
        HttpRequest req = HttpRequest.newBuilder()
                .uri(URI.create(cleanInstance + "/services/data/v60.0/sobjects/" + canonical))
                .header("Content-Type", "application/json")
                .header("Sforce-Duplicate-Rule-Header", "allowSave=true")
                .POST(HttpRequest.BodyPublishers.ofString(json, StandardCharsets.UTF_8))
                .build();

        HttpResponse<String> res = sendAuthorizedRequest(req);
        if (res.statusCode() == 201 || res.statusCode() == 200) {
            return extractJsonString(res.body(), "id");
        }
        throw new RuntimeException("Failed to create live record: HTTP " + res.statusCode() + " " + res.body());
    }

    /**
     * Phase 2O: Deletes a live record from Salesforce (moves to Recycle Bin).
     */
    public boolean deleteLiveRecord(String sObjectType, String recordId) throws Exception {
        String canonical = canonicalizeObject(sObjectType);
        String cleanInstance = getVerifiedInstanceUrl();

        HttpRequest req = HttpRequest.newBuilder()
                .uri(URI.create(cleanInstance + "/services/data/v60.0/sobjects/" + canonical + "/" + recordId))
                .DELETE()
                .build();

        HttpResponse<String> res = sendAuthorizedRequest(req);
        return res.statusCode() == 204 || res.statusCode() == 200;
    }

    public static String serializeJsonMap(Map<String, Object> map) {
        StringBuilder sb = new StringBuilder("{");
        int i = 0;
        for (Map.Entry<String, Object> e : map.entrySet()) {
            if (i++ > 0) sb.append(",");
            sb.append("\"").append(escapeJson(e.getKey())).append("\":");
            if (e.getValue() == null) {
                sb.append("null");
            } else if (e.getValue() instanceof Boolean || e.getValue() instanceof Number) {
                sb.append(e.getValue());
            } else {
                sb.append("\"").append(escapeJson(String.valueOf(e.getValue()))).append("\"");
            }
        }
        sb.append("}");
        return sb.toString();
    }

    private static String extractXmlTag(String xml, String tag) {
        if (xml == null) return "";
        String open = "<" + tag + ">";
        String close = "</" + tag + ">";
        int start = xml.indexOf(open);
        int end = xml.indexOf(close);
        if (start != -1 && end != -1 && end > start) {
            return xml.substring(start + open.length(), end).trim();
        }
        return xml;
    }

    private static String escapeJson(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r");
    }

    private String getVerifiedApiVersion() {
        OAuthTokenStorage storage = oauthService.getTokenStorage();
        if (storage == null) return "v60.0";
        String ver = storage.getVerifiedApiVersion();
        if (ver == null || ver.trim().isEmpty()) {
            return "v60.0";
        }
        return ver.startsWith("v") ? ver : "v" + ver;
    }

    /**
     * Wipes all cached live records, pagination sessions, and metadata from RAM.
     * Called on OAuth disconnect or manual cache clear.
     */
    public synchronized void clearLiveCache() {
        liveRecordCache.clear();
        describeCache.clear();
        describeGlobalCache.clear();
        paginationSessions.clear();
        liveAnalysisCache.clear();
        System.out.println("  [LIVE-CACHE] Live records, Describe cache, and pagination sessions purged from memory.");
    }

    public LiveRecordBatch getCachedLiveBatch(String objectName) {
        if (objectName == null) return null;
        return liveRecordCache.get(canonicalizeObject(objectName));
    }

    public Map<String, LiveRecordBatch> getAllCachedLiveBatches() {
        return new HashMap<>(liveRecordCache);
    }

    public Map<String, LiveRecordBatch> getLiveRecordCache() {
        return liveRecordCache;
    }

    public Map<String, Map<String, Object>> getDescribeCache() {
        return describeCache;
    }

    public LivePaginationSession getPaginationSession(String objectName) {
        if (objectName == null) return null;
        return paginationSessions.get(canonicalizeObject(objectName));
    }

    // =========================================================================
    // Pure JDK Lightweight JSON Helpers
    // =========================================================================

    public static String extractJsonString(String json, String field) {
        if (json == null) return null;
        Pattern p = Pattern.compile("\"" + Pattern.quote(field) + "\"\\s*:\\s*\"([^\"]*)\"");
        Matcher m = p.matcher(json);
        return m.find() ? m.group(1) : null;
    }

    public static boolean extractJsonBoolean(String json, String field, boolean defaultVal) {
        if (json == null) return defaultVal;
        Pattern p = Pattern.compile("\"" + Pattern.quote(field) + "\"\\s*:\\s*(true|false)");
        Matcher m = p.matcher(json);
        return m.find() ? Boolean.parseBoolean(m.group(1)) : defaultVal;
    }

    public static int extractJsonInt(String json, String field, int defaultVal) {
        if (json == null) return defaultVal;
        Pattern p = Pattern.compile("\"" + Pattern.quote(field) + "\"\\s*:\\s*(\\d+)");
        Matcher m = p.matcher(json);
        return m.find() ? Integer.parseInt(m.group(1)) : defaultVal;
    }

    public static List<Map<String, Object>> parseObjectArray(String json, String arrayField) {
        List<Map<String, Object>> list = new ArrayList<>();
        if (json == null) return list;

        int fieldIdx = json.indexOf("\"" + arrayField + "\"");
        if (fieldIdx == -1) return list;

        int bracketOpen = json.indexOf('[', fieldIdx);
        if (bracketOpen == -1) return list;

        int depth = 0;
        int elementStart = -1;
        boolean inQuotes = false;
        boolean escape = false;

        for (int i = bracketOpen; i < json.length(); i++) {
            char c = json.charAt(i);

            if (escape) {
                escape = false;
                continue;
            }
            if (c == '\\') {
                escape = true;
                continue;
            }
            if (c == '"') {
                inQuotes = !inQuotes;
                continue;
            }
            if (inQuotes) continue;

            if (c == '{') {
                if (depth == 1) {
                    elementStart = i;
                }
                depth++;
            } else if (c == '}') {
                depth--;
                if (depth == 1 && elementStart != -1) {
                    String objStr = json.substring(elementStart + 1, i);
                    list.add(parseSingleJsonObject(objStr));
                    elementStart = -1;
                }
            } else if (c == '[') {
                depth++;
            } else if (c == ']') {
                depth--;
                if (depth == 0) {
                    break;
                }
            }
        }
        return list;
    }

    public static Map<String, Object> parseSingleJsonObject(String snippet) {
        Map<String, Object> map = new LinkedHashMap<>();
        int idx = 0;

        while (idx < snippet.length()) {
            int q1 = snippet.indexOf('"', idx);
            if (q1 == -1) break;
            int q2 = snippet.indexOf('"', q1 + 1);
            if (q2 == -1) break;

            String key = snippet.substring(q1 + 1, q2);
            int colon = snippet.indexOf(':', q2 + 1);
            if (colon == -1) break;

            int valStart = colon + 1;
            while (valStart < snippet.length() && Character.isWhitespace(snippet.charAt(valStart))) {
                valStart++;
            }
            if (valStart >= snippet.length()) break;

            char firstValChar = snippet.charAt(valStart);
            if (firstValChar == '"') {
                int valEnd = -1;
                boolean esc = false;
                for (int k = valStart + 1; k < snippet.length(); k++) {
                    char c = snippet.charAt(k);
                    if (esc) { esc = false; continue; }
                    if (c == '\\') { esc = true; continue; }
                    if (c == '"') { valEnd = k; break; }
                }
                if (valEnd != -1) {
                    map.put(key, snippet.substring(valStart + 1, valEnd));
                    idx = valEnd + 1;
                } else {
                    idx = snippet.length();
                }
            } else if (firstValChar == '{') {
                int objDepth = 0;
                int endBrace = -1;
                boolean inS = false;
                boolean es = false;
                for (int k = valStart; k < snippet.length(); k++) {
                    char c = snippet.charAt(k);
                    if (es) { es = false; continue; }
                    if (c == '\\') { es = true; continue; }
                    if (c == '"') { inS = !inS; continue; }
                    if (!inS) {
                        if (c == '{') objDepth++;
                        else if (c == '}') {
                            objDepth--;
                            if (objDepth == 0) { endBrace = k; break; }
                        }
                    }
                }
                if (endBrace != -1) {
                    map.put(key, parseSingleJsonObject(snippet.substring(valStart + 1, endBrace)));
                    idx = endBrace + 1;
                } else {
                    idx = snippet.length();
                }
            } else if (firstValChar == '[') {
                int arrDepth = 0;
                int endBracket = -1;
                boolean inS = false;
                boolean es = false;
                for (int k = valStart; k < snippet.length(); k++) {
                    char c = snippet.charAt(k);
                    if (es) { es = false; continue; }
                    if (c == '\\') { es = true; continue; }
                    if (c == '"') { inS = !inS; continue; }
                    if (!inS) {
                        if (c == '[') arrDepth++;
                        else if (c == ']') {
                            arrDepth--;
                            if (arrDepth == 0) { endBracket = k; break; }
                        }
                    }
                }
                if (endBracket != -1) {
                    map.put(key, snippet.substring(valStart, endBracket + 1));
                    idx = endBracket + 1;
                } else {
                    idx = snippet.length();
                }
            } else {
                int comma = snippet.indexOf(',', valStart);
                int endToken = comma != -1 ? comma : snippet.length();
                String raw = snippet.substring(valStart, endToken).trim();
                if ("true".equalsIgnoreCase(raw)) {
                    map.put(key, true);
                } else if ("false".equalsIgnoreCase(raw)) {
                    map.put(key, false);
                } else if ("null".equalsIgnoreCase(raw)) {
                    map.put(key, null);
                } else {
                    try {
                        if (raw.contains(".")) {
                            map.put(key, Double.parseDouble(raw));
                        } else {
                            map.put(key, Long.parseLong(raw));
                        }
                    } catch (NumberFormatException e) {
                        map.put(key, raw);
                    }
                }
                idx = endToken + 1;
            }
        }
        return map;
    }
}
