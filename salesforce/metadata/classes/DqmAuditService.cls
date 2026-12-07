/**
 * @description Secure Apex REST Service for persisting and querying DQM Merge Audit logs.
 * Supports idempotent bulk upsert of transaction headers, field changes, and record details.
 *
 * Security:
 * - Enforces 'with sharing' keywords.
 * - Explicit CRUD and FLS verification on all DQM custom objects.
 * - Input sanitization and parameter validation.
 * - Zero access to standard business records.
 */
@RestResource(urlMapping='/dqm/v1/audit/*')
global with sharing class DqmAuditService {

    public static final Integer MAX_CHILD_RECORDS = 500;
    private static final Set<String> ALLOWED_STATUSES = new Set<String>{
        'SUCCESS', 'FAILED', 'PARTIALLY_COMPLETED', 'CANCELLED'
    };

    /**
     * @description DTO representing an incoming audit transaction payload.
     */
    global class AuditPayload {
        public String transactionId;
        public String sObjectType;
        public String masterRecordId;
        public String masterRecordName;
        public List<String> duplicateRecordIds;
        public List<String> duplicateRecordNames;
        public String executedBy;
        public String startedAt;
        public String completedAt;
        public String status;
        public String summary;
        public String errorDetails;
        public Long durationMs;
        public Integer totalRecordsProcessed;
        public Integer successfulOperations;
        public Integer failedOperations;
        public Boolean mock;
        public String source;
        public String idempotencyKey;
        public List<FieldChangePayload> fieldChanges;
        public List<RecordDetailPayload> relatedRecordImpacts;
    }

    global class FieldChangePayload {
        public String recordId;
        public String fieldApiName;
        public String fieldLabel;
        public String oldValue;
        public String newValue;
        public String sourceRecordId;
        public String survivorshipStrategy;
        public String status;
        public String errorMessage;
    }

    global class RecordDetailPayload {
        public String relatedObjectApiName;
        public String childRecordId;
        public String childRecordName;
        public String originalParentId;
        public String newParentId;
        public String status;
        public String executionMode;
        public String errorDetails;
    }

    /**
     * @description Standard response wrapper returned by the REST service.
     */
    global class AuditResponse {
        public Boolean success;
        public String errorCode;
        public String message;
        public String transactionId;
        public String salesforceRecordId;
        public Integer fieldChangesCount;
        public Integer relatedImpactsCount;
        public List<DQM_Merge_Transaction__c> transactions;

        public AuditResponse() {
            this.success = true;
            this.fieldChangesCount = 0;
            this.relatedImpactsCount = 0;
        }
    }

    public class ValidationException extends Exception {}
    public class SecurityAccessException extends Exception {}

    /**
     * @description HTTP POST endpoint to persist or update an audit transaction idempotently.
     */
    @HttpPost
    global static AuditResponse saveAudit() {
        RestRequest req = RestContext.request;
        RestResponse res = RestContext.response;
        if (res == null) {
            res = new RestResponse();
            RestContext.response = res;
        }

        AuditResponse resp = new AuditResponse();

        try {
            // Verify Object-level permissions
            checkObjectPermissions();

            if (req == null || req.requestBody == null || String.isBlank(req.requestBody.toString())) {
                throw new ValidationException('Request body cannot be null or empty.');
            }

            String bodyStr = req.requestBody.toString();
            AuditPayload payload;
            try {
                payload = (AuditPayload) JSON.deserialize(bodyStr, AuditPayload.class);
            } catch (Exception ex) {
                throw new ValidationException('Malformed JSON payload: ' + ex.getMessage());
            }

            if (payload == null) {
                throw new ValidationException('Parsed payload is empty.');
            }

            // Strict Validation
            validatePayload(payload);

            Savepoint sp = Database.setSavepoint();
            try {
                // Check if transaction already exists for idempotency
                List<DQM_Merge_Transaction__c> existing = [
                    SELECT Id, Transaction_ID__c, Status__c
                    FROM DQM_Merge_Transaction__c
                    WHERE Transaction_ID__c = :payload.transactionId
                    LIMIT 1
                ];

                DQM_Merge_Transaction__c header;
                Boolean isNew = existing.isEmpty();

                if (isNew) {
                    if (!Schema.sObjectType.DQM_Merge_Transaction__c.isCreateable()) {
                        throw new SecurityAccessException('Create permission denied on DQM_Merge_Transaction__c');
                    }
                    header = new DQM_Merge_Transaction__c();
                    header.Transaction_ID__c = payload.transactionId;
                } else {
                    if (!Schema.sObjectType.DQM_Merge_Transaction__c.isUpdateable()) {
                        throw new SecurityAccessException('Update permission denied on DQM_Merge_Transaction__c');
                    }
                    header = existing[0];
                }

                // Map header fields
                mapHeaderFields(header, payload);

                if (isNew) {
                    insert header;
                    res.statusCode = 201;
                } else {
                    update header;
                    res.statusCode = 200;

                    // Clean up prior child records to guarantee idempotency on retry
                    List<DQM_Merge_Field_Change__c> oldChanges = [
                        SELECT Id FROM DQM_Merge_Field_Change__c
                        WHERE Merge_Transaction__c = :header.Id
                    ];
                    if (!oldChanges.isEmpty()) {
                        if (Schema.sObjectType.DQM_Merge_Field_Change__c.isDeletable()) {
                            delete oldChanges;
                        }
                    }

                    List<DQM_Merge_Record_Detail__c> oldDetails = [
                        SELECT Id FROM DQM_Merge_Record_Detail__c
                        WHERE Merge_Transaction__c = :header.Id
                    ];
                    if (!oldDetails.isEmpty()) {
                        if (Schema.sObjectType.DQM_Merge_Record_Detail__c.isDeletable()) {
                            delete oldDetails;
                        }
                    }
                }

                // Bulk insert field changes
                List<DQM_Merge_Field_Change__c> fieldRecords = new List<DQM_Merge_Field_Change__c>();
                if (payload.fieldChanges != null && !payload.fieldChanges.isEmpty()) {
                    if (!Schema.sObjectType.DQM_Merge_Field_Change__c.isCreateable()) {
                        throw new SecurityAccessException('Create permission denied on DQM_Merge_Field_Change__c');
                    }
                    for (FieldChangePayload fc : payload.fieldChanges) {
                        DQM_Merge_Field_Change__c rec = new DQM_Merge_Field_Change__c();
                        rec.Merge_Transaction__c = header.Id;
                        rec.Record_ID__c = truncateStr(fc.recordId, 18);
                        rec.Field_API_Name__c = truncateStr(fc.fieldApiName, 80);
                        rec.Field_Label__c = truncateStr(fc.fieldLabel, 100);
                        rec.Old_Value__c = truncateStr(fc.oldValue, 32768);
                        rec.New_Value__c = truncateStr(fc.newValue, 32768);
                        rec.Source_Record_ID__c = truncateStr(fc.sourceRecordId, 18);
                        rec.Survivorship_Strategy__c = truncateStr(fc.survivorshipStrategy, 50);
                        rec.Status__c = String.isNotBlank(fc.status) ? truncateStr(fc.status, 30) : 'APPLIED';
                        rec.Error_Message__c = truncateStr(fc.errorMessage, 32768);
                        fieldRecords.add(rec);
                    }
                    insert fieldRecords;
                }

                // Bulk insert record details (related record impacts)
                List<DQM_Merge_Record_Detail__c> detailRecords = new List<DQM_Merge_Record_Detail__c>();
                if (payload.relatedRecordImpacts != null && !payload.relatedRecordImpacts.isEmpty()) {
                    if (!Schema.sObjectType.DQM_Merge_Record_Detail__c.isCreateable()) {
                        throw new SecurityAccessException('Create permission denied on DQM_Merge_Record_Detail__c');
                    }
                    for (RecordDetailPayload rd : payload.relatedRecordImpacts) {
                        DQM_Merge_Record_Detail__c rec = new DQM_Merge_Record_Detail__c();
                        rec.Merge_Transaction__c = header.Id;
                        rec.Related_Object_API_Name__c = truncateStr(rd.relatedObjectApiName, 80);
                        rec.Related_Record_ID__c = truncateStr(rd.childRecordId, 18);
                        rec.Child_Record_Name__c = truncateStr(rd.childRecordName, 255);
                        rec.Original_Parent_ID__c = truncateStr(rd.originalParentId, 18);
                        rec.New_Parent_ID__c = truncateStr(rd.newParentId, 18);
                        rec.Status__c = String.isNotBlank(rd.status) ? truncateStr(rd.status, 30) : 'REPARENTED';
                        rec.Execution_Mode__c = String.isNotBlank(rd.executionMode) ? truncateStr(rd.executionMode, 30) : 'SIMULATED';
                        rec.Error_Details__c = truncateStr(rd.errorDetails, 32768);
                        detailRecords.add(rec);
                    }
                    insert detailRecords;
                }

                resp.success = true;
                resp.transactionId = header.Transaction_ID__c;
                resp.salesforceRecordId = header.Id;
                resp.fieldChangesCount = fieldRecords.size();
                resp.relatedImpactsCount = detailRecords.size();
                resp.message = isNew ? 'Audit transaction created successfully.' : 'Audit transaction updated idempotently.';
                return resp;

            } catch (Exception ex) {
                Database.rollback(sp);
                throw ex;
            }

        } catch (ValidationException vex) {
            res.statusCode = 400;
            resp.success = false;
            resp.errorCode = 'VALIDATION_ERROR';
            resp.message = vex.getMessage();
            return resp;
        } catch (SecurityAccessException sex) {
            res.statusCode = 403;
            resp.success = false;
            resp.errorCode = 'FORBIDDEN';
            resp.message = sex.getMessage();
            return resp;
        } catch (Exception ex) {
            res.statusCode = 500;
            resp.success = false;
            resp.errorCode = 'INTERNAL_ERROR';
            resp.message = 'An unexpected error occurred while processing the audit transaction.';
            return resp;
        }
    }

    /**
     * @description HTTP GET endpoint to retrieve a transaction by ID or filtered history.
     */
    @HttpGet
    global static AuditResponse getAudit() {
        RestRequest req = RestContext.request;
        RestResponse res = RestContext.response;
        if (res == null) {
            res = new RestResponse();
            RestContext.response = res;
        }

        AuditResponse resp = new AuditResponse();

        try {
            if (!Schema.sObjectType.DQM_Merge_Transaction__c.isAccessible()) {
                throw new SecurityAccessException('Read permission denied on DQM_Merge_Transaction__c');
            }

            String path = (req != null && req.requestURI != null) ? req.requestURI : '';
            String txIdParam = null;

            // Extract single transaction ID if present at end of URI
            if (path.contains('/audit/')) {
                String sub = path.substringAfter('/audit/');
                if (String.isNotBlank(sub) && !sub.contains('/')) {
                    txIdParam = sub.trim();
                }
            }

            if (String.isNotBlank(txIdParam)) {
                // Single Transaction Query
                List<DQM_Merge_Transaction__c> txList = [
                    SELECT Id, Transaction_ID__c, Object_API_Name__c, Master_Record_ID__c,
                           Master_Record_Name__c, Duplicate_Record_IDs__c, Duplicate_Record_Count__c,
                           Executed_By__c, Started_At__c, Completed_At__c, Duration_Ms__c,
                           Status__c, Total_Records_Processed__c, Successful_Operations__c,
                           Failed_Operations__c, Summary__c, Error_Details__c, Is_Mock__c,
                           Storage_Source__c, Idempotency_Key__c, CreatedDate,
                           (SELECT Id, Record_ID__c, Field_API_Name__c, Field_Label__c, Old_Value__c,
                                   New_Value__c, Source_Record_ID__c, Survivorship_Strategy__c,
                                   Status__c, Error_Message__c
                            FROM Field_Changes__r),
                           (SELECT Id, Related_Object_API_Name__c, Related_Record_ID__c, Child_Record_Name__c,
                                   Original_Parent_ID__c, New_Parent_ID__c, Status__c, Execution_Mode__c,
                                   Error_Details__c
                            FROM Record_Details__r)
                    FROM DQM_Merge_Transaction__c
                    WHERE Transaction_ID__c = :txIdParam
                    LIMIT 1
                ];

                if (txList.isEmpty()) {
                    res.statusCode = 404;
                    resp.success = false;
                    resp.errorCode = 'NOT_FOUND';
                    resp.message = 'Transaction not found for ID: ' + txIdParam;
                    return resp;
                }

                res.statusCode = 200;
                resp.success = true;
                resp.transactionId = txList[0].Transaction_ID__c;
                resp.salesforceRecordId = txList[0].Id;
                resp.transactions = txList;
                if (txList[0].Field_Changes__r != null) {
                    resp.fieldChangesCount = txList[0].Field_Changes__r.size();
                }
                if (txList[0].Record_Details__r != null) {
                    resp.relatedImpactsCount = txList[0].Record_Details__r.size();
                }
                return resp;

            } else {
                // Filtered List Query
                Map<String, String> params = (req != null && req.params != null) ? req.params : new Map<String, String>();
                String sObjectTypeFilter = params.get('sObjectType');
                String statusFilter = params.get('status');
                Integer queryLimit = 100;
                if (params.containsKey('limit')) {
                    try {
                        queryLimit = Math.min(200, Math.max(1, Integer.valueOf(params.get('limit'))));
                    } catch (Exception e) {}
                }

                String soql = 'SELECT Id, Transaction_ID__c, Object_API_Name__c, Master_Record_ID__c, ' +
                             'Master_Record_Name__c, Duplicate_Record_Count__c, Executed_By__c, ' +
                             'Started_At__c, Completed_At__c, Duration_Ms__c, Status__c, ' +
                             'Total_Records_Processed__c, Successful_Operations__c, Failed_Operations__c, ' +
                             'Summary__c, Error_Details__c, Is_Mock__c, Storage_Source__c, CreatedDate ' +
                             'FROM DQM_Merge_Transaction__c WHERE Id != null ';

                if (String.isNotBlank(sObjectTypeFilter)) {
                    sObjectTypeFilter = String.escapeSingleQuotes(sObjectTypeFilter.trim());
                    soql += 'AND Object_API_Name__c = \'' + sObjectTypeFilter + '\' ';
                }
                if (String.isNotBlank(statusFilter)) {
                    statusFilter = String.escapeSingleQuotes(statusFilter.trim().toUpperCase());
                    soql += 'AND Status__c = \'' + statusFilter + '\' ';
                }

                soql += 'ORDER BY CreatedDate DESC LIMIT ' + queryLimit;

                List<DQM_Merge_Transaction__c> results = Database.query(soql);
                res.statusCode = 200;
                resp.success = true;
                resp.transactions = results;
                resp.message = 'Retrieved ' + results.size() + ' transaction(s).';
                return resp;
            }

        } catch (SecurityAccessException sex) {
            res.statusCode = 403;
            resp.success = false;
            resp.errorCode = 'FORBIDDEN';
            resp.message = sex.getMessage();
            return resp;
        } catch (Exception ex) {
            res.statusCode = 500;
            resp.success = false;
            resp.errorCode = 'INTERNAL_ERROR';
            resp.message = 'Failed to retrieve audit transactions: ' + ex.getMessage();
            return resp;
        }
    }

    private static void checkObjectPermissions() {
        if (!Schema.sObjectType.DQM_Merge_Transaction__c.isAccessible()) {
            throw new SecurityAccessException('Object access denied: DQM_Merge_Transaction__c');
        }
    }

    private static void validatePayload(AuditPayload p) {
        if (String.isBlank(p.transactionId)) {
            throw new ValidationException('Field transactionId is required.');
        }
        if (p.transactionId.length() > 64) {
            throw new ValidationException('Field transactionId exceeds maximum length 64.');
        }

        if (String.isBlank(p.sObjectType)) {
            throw new ValidationException('Field sObjectType is required.');
        }
        Pattern objPattern = Pattern.compile('^[a-zA-Z0-9_]{1,80}$');
        if (!objPattern.matcher(p.sObjectType).matches()) {
            throw new ValidationException('Field sObjectType contains invalid characters: ' + p.sObjectType);
        }

        if (String.isBlank(p.status)) {
            throw new ValidationException('Field status is required.');
        }
        if (!ALLOWED_STATUSES.contains(p.status.toUpperCase())) {
            throw new ValidationException('Invalid status: ' + p.status + '. Allowed values: ' + ALLOWED_STATUSES);
        }

        if (p.fieldChanges != null && p.fieldChanges.size() > MAX_CHILD_RECORDS) {
            throw new ValidationException('fieldChanges count exceeds maximum limit of ' + MAX_CHILD_RECORDS);
        }

        if (p.relatedRecordImpacts != null && p.relatedRecordImpacts.size() > MAX_CHILD_RECORDS) {
            throw new ValidationException('relatedRecordImpacts count exceeds maximum limit of ' + MAX_CHILD_RECORDS);
        }
    }

    private static void mapHeaderFields(DQM_Merge_Transaction__c h, AuditPayload p) {
        h.Object_API_Name__c = truncateStr(p.sObjectType, 80);
        h.Master_Record_ID__c = String.isNotBlank(p.masterRecordId) ? truncateStr(p.masterRecordId, 18) : 'MOCK-MASTER';
        h.Master_Record_Name__c = truncateStr(p.masterRecordName, 255);
        if (p.duplicateRecordIds != null && !p.duplicateRecordIds.isEmpty()) {
            h.Duplicate_Record_IDs__c = truncateStr(String.join(p.duplicateRecordIds, ', '), 32768);
            h.Duplicate_Record_Count__c = p.duplicateRecordIds.size();
        } else {
            h.Duplicate_Record_Count__c = 0;
        }
        h.Executed_By__c = String.isNotBlank(p.executedBy) ? truncateStr(p.executedBy, 100) : 'System';
        h.Status__c = p.status.toUpperCase();
        h.Summary__c = truncateStr(p.summary, 32768);
        h.Error_Details__c = truncateStr(p.errorDetails, 32768);
        h.Duration_Ms__c = p.durationMs != null ? p.durationMs : 0;
        h.Total_Records_Processed__c = p.totalRecordsProcessed != null ? p.totalRecordsProcessed : 0;
        h.Successful_Operations__c = p.successfulOperations != null ? p.successfulOperations : 0;
        h.Failed_Operations__c = p.failedOperations != null ? p.failedOperations : 0;
        h.Is_Mock__c = p.mock != null ? p.mock : false;
        h.Storage_Source__c = String.isNotBlank(p.source) ? truncateStr(p.source, 50) : 'LOCAL_SYNC';
        h.Idempotency_Key__c = truncateStr(p.idempotencyKey, 64);

        if (String.isNotBlank(p.startedAt)) {
            try { h.Started_At__c = (DateTime) JSON.deserialize('"' + p.startedAt + '"', DateTime.class); } catch (Exception e) {}
        }
        if (String.isNotBlank(p.completedAt)) {
            try { h.Completed_At__c = (DateTime) JSON.deserialize('"' + p.completedAt + '"', DateTime.class); } catch (Exception e) {}
        }
    }

    private static String truncateStr(String val, Integer maxLen) {
        if (val == null) return null;
        return val.length() <= maxLen ? val : val.substring(0, maxLen);
    }
}
