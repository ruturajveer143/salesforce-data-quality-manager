/**
 * @description Comprehensive unit test suite for DqmAuditService.
 * Validates all 15 required scenarios including CRUD, idempotency, validation, filtering, and security.
 */
@IsTest
private class DqmAuditServiceTest {

    private static String createSamplePayloadJson(String txId, String status, Integer fieldCount, Integer impactCount) {
        DqmAuditService.AuditPayload payload = new DqmAuditService.AuditPayload();
        payload.transactionId = txId;
        payload.sObjectType = 'Account';
        payload.masterRecordId = '001000000000001AAA';
        payload.masterRecordName = 'Acme Global Master';
        payload.duplicateRecordIds = new List<String>{'001000000000002BBB', '001000000000003CCC'};
        payload.duplicateRecordNames = new List<String>{'Acme Corp', 'Acme Ltd'};
        payload.executedBy = 'admin@example.com';
        payload.startedAt = '2026-11-13T10:00:00Z';
        payload.completedAt = '2026-11-13T10:00:05Z';
        payload.status = status;
        payload.summary = 'Successfully merged 2 duplicate records into master.';
        payload.errorDetails = null;
        payload.durationMs = 5000L;
        payload.totalRecordsProcessed = 3;
        payload.successfulOperations = 3;
        payload.failedOperations = 0;
        payload.mock = true;
        payload.source = 'LOCAL_SYNC';
        payload.idempotencyKey = 'IDEMP-' + txId;

        payload.fieldChanges = new List<DqmAuditService.FieldChangePayload>();
        for (Integer i = 0; i < fieldCount; i++) {
            DqmAuditService.FieldChangePayload fc = new DqmAuditService.FieldChangePayload();
            fc.recordId = payload.masterRecordId;
            fc.fieldApiName = 'Field_' + i + '__c';
            fc.fieldLabel = 'Field ' + i;
            fc.oldValue = 'Old Value ' + i;
            fc.newValue = 'New Surviving Value ' + i;
            fc.sourceRecordId = '001000000000002BBB';
            fc.survivorshipStrategy = 'MOST_RECENT';
            fc.status = 'APPLIED';
            fc.errorMessage = null;
            payload.fieldChanges.add(fc);
        }

        payload.relatedRecordImpacts = new List<DqmAuditService.RecordDetailPayload>();
        for (Integer j = 0; j < impactCount; j++) {
            DqmAuditService.RecordDetailPayload rd = new DqmAuditService.RecordDetailPayload();
            rd.relatedObjectApiName = 'Contact';
            rd.childRecordId = '00300000000000' + j + 'AAA';
            rd.childRecordName = 'Contact Test ' + j;
            rd.originalParentId = '001000000000002BBB';
            rd.newParentId = payload.masterRecordId;
            rd.status = 'REPARENTED';
            rd.executionMode = 'SIMULATED';
            rd.errorDetails = null;
            payload.relatedRecordImpacts.add(rd);
        }

        return JSON.serialize(payload);
    }

    private static void setupRestContext(String method, String uri, String body, Map<String, String> params) {
        RestRequest req = new RestRequest();
        req.httpMethod = method;
        req.requestURI = uri;
        if (body != null) {
            req.requestBody = Blob.valueOf(body);
        }
        if (params != null) {
            req.params.putAll(params);
        }
        RestResponse res = new RestResponse();
        RestContext.request = req;
        RestContext.response = res;
    }

    // 1. Successful transaction audit insertion
    @IsTest
    static void testSaveTransactionAudit_Success() {
        String jsonBody = createSamplePayloadJson('TX-SUCCESS-001', 'SUCCESS', 2, 2);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp.success, 'Save should succeed');
        System.assertEquals(201, RestContext.response.statusCode, 'Should return HTTP 201 Created');
        System.assertEquals('TX-SUCCESS-001', resp.transactionId);
        System.assertNotEquals(null, resp.salesforceRecordId);
        System.assertEquals(2, resp.fieldChangesCount);
        System.assertEquals(2, resp.relatedImpactsCount);

        DQM_Merge_Transaction__c tx = [
            SELECT Id, Transaction_ID__c, Status__c, Master_Record_Name__c, Duplicate_Record_Count__c
            FROM DQM_Merge_Transaction__c
            WHERE Transaction_ID__c = 'TX-SUCCESS-001'
        ];
        System.assertEquals('SUCCESS', tx.Status__c);
        System.assertEquals('Acme Global Master', tx.Master_Record_Name__c);
        System.assertEquals(2, tx.Duplicate_Record_Count__c);
    }

    // 2. Field audit insertion
    @IsTest
    static void testSaveTransactionAudit_FieldAuditInsertion() {
        String jsonBody = createSamplePayloadJson('TX-FIELDS-002', 'SUCCESS', 3, 0);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp.success);
        System.assertEquals(3, resp.fieldChangesCount);

        List<DQM_Merge_Field_Change__c> changes = [
            SELECT Id, Field_API_Name__c, Old_Value__c, New_Value__c, Survivorship_Strategy__c, Status__c
            FROM DQM_Merge_Field_Change__c
            WHERE Merge_Transaction__c = :resp.salesforceRecordId
        ];
        System.assertEquals(3, changes.size());
        System.assertEquals('MOST_RECENT', changes[0].Survivorship_Strategy__c);
        System.assertEquals('APPLIED', changes[0].Status__c);
    }

    // 3. Related impact insertion
    @IsTest
    static void testSaveTransactionAudit_RelatedImpactInsertion() {
        String jsonBody = createSamplePayloadJson('TX-IMPACT-003', 'SUCCESS', 0, 4);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp.success);
        System.assertEquals(4, resp.relatedImpactsCount);

        List<DQM_Merge_Record_Detail__c> details = [
            SELECT Id, Related_Object_API_Name__c, Status__c, Execution_Mode__c, Child_Record_Name__c
            FROM DQM_Merge_Record_Detail__c
            WHERE Merge_Transaction__c = :resp.salesforceRecordId
        ];
        System.assertEquals(4, details.size());
        System.assertEquals('Contact', details[0].Related_Object_API_Name__c);
        System.assertEquals('REPARENTED', details[0].Status__c);
        System.assertEquals('SIMULATED', details[0].Execution_Mode__c);
    }

    // 4. Duplicate transaction request (idempotency check)
    @IsTest
    static void testSaveTransactionAudit_DuplicateTransactionRequest() {
        String jsonBody = createSamplePayloadJson('TX-DUP-004', 'SUCCESS', 2, 2);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp1 = DqmAuditService.saveAudit();
        System.assertEquals(201, RestContext.response.statusCode);

        // Submit exact duplicate
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);
        DqmAuditService.AuditResponse resp2 = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp2.success);
        System.assertEquals(200, RestContext.response.statusCode, 'Second request should return 200 OK');
        System.assertEquals(resp1.salesforceRecordId, resp2.salesforceRecordId, 'Must update existing record, not duplicate');

        Integer headerCount = [SELECT COUNT() FROM DQM_Merge_Transaction__c WHERE Transaction_ID__c = 'TX-DUP-004'];
        System.assertEquals(1, headerCount, 'Header must not be duplicated');

        Integer childCount = [SELECT COUNT() FROM DQM_Merge_Field_Change__c WHERE Merge_Transaction__c = :resp1.salesforceRecordId];
        System.assertEquals(2, childCount, 'Child records must not be duplicated on retry');
    }

    // 5. Idempotent retry
    @IsTest
    static void testSaveTransactionAudit_IdempotentRetry() {
        // Initial insert as FAILED
        String jsonFail = createSamplePayloadJson('TX-RETRY-005', 'FAILED', 1, 1);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonFail, null);
        DqmAuditService.AuditResponse resp1 = DqmAuditService.saveAudit();
        System.assertEquals(201, RestContext.response.statusCode);

        // Retry with SUCCESS status and 3 field changes
        String jsonSuccess = createSamplePayloadJson('TX-RETRY-005', 'SUCCESS', 3, 2);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonSuccess, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp2 = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp2.success);
        System.assertEquals(200, RestContext.response.statusCode);

        DQM_Merge_Transaction__c updatedTx = [
            SELECT Id, Status__c FROM DQM_Merge_Transaction__c WHERE Id = :resp1.salesforceRecordId
        ];
        System.assertEquals('SUCCESS', updatedTx.Status__c, 'Status must be updated to SUCCESS on successful retry');

        Integer newChildCount = [SELECT COUNT() FROM DQM_Merge_Field_Change__c WHERE Merge_Transaction__c = :resp1.salesforceRecordId];
        System.assertEquals(3, newChildCount, 'Child count must reflect the updated retry payload');
    }

    // 6. Invalid payload (malformed JSON)
    @IsTest
    static void testSaveTransactionAudit_InvalidPayload() {
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', '{ malformed json ---', null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(400, RestContext.response.statusCode);
        System.assertEquals('VALIDATION_ERROR', resp.errorCode);
    }

    // 7. Missing transaction ID
    @IsTest
    static void testSaveTransactionAudit_MissingTransactionId() {
        String jsonBody = createSamplePayloadJson('', 'SUCCESS', 1, 1);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(400, RestContext.response.statusCode);
        System.assertEquals('VALIDATION_ERROR', resp.errorCode);
        System.assert(resp.message.contains('transactionId is required'));
    }

    // 8. Invalid status
    @IsTest
    static void testSaveTransactionAudit_InvalidStatus() {
        String jsonBody = createSamplePayloadJson('TX-STATUS-008', 'UNKNOWN_STATUS_VALUE', 1, 1);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(400, RestContext.response.statusCode);
        System.assert(resp.message.contains('Invalid status'));
    }

    // 9. Invalid Salesforce object API name
    @IsTest
    static void testSaveTransactionAudit_InvalidSObjectName() {
        DqmAuditService.AuditPayload payload = new DqmAuditService.AuditPayload();
        payload.transactionId = 'TX-OBJ-009';
        payload.sObjectType = 'Account; DROP TABLE Users; --';
        payload.status = 'SUCCESS';
        String jsonBody = JSON.serialize(payload);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(400, RestContext.response.statusCode);
        System.assert(resp.message.contains('invalid characters'));
    }

    // 10. Empty child collections
    @IsTest
    static void testSaveTransactionAudit_EmptyChildCollections() {
        String jsonBody = createSamplePayloadJson('TX-EMPTY-010', 'SUCCESS', 0, 0);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assert(resp.success);
        System.assertEquals(201, RestContext.response.statusCode);
        System.assertEquals(0, resp.fieldChangesCount);
        System.assertEquals(0, resp.relatedImpactsCount);
    }

    // 11. Maximum child record limits
    @IsTest
    static void testSaveTransactionAudit_MaxChildRecordLimits() {
        DqmAuditService.AuditPayload payload = new DqmAuditService.AuditPayload();
        payload.transactionId = 'TX-LIMIT-011';
        payload.sObjectType = 'Account';
        payload.status = 'SUCCESS';
        payload.fieldChanges = new List<DqmAuditService.FieldChangePayload>();
        for (Integer i = 0; i <= DqmAuditService.MAX_CHILD_RECORDS; i++) {
            DqmAuditService.FieldChangePayload fc = new DqmAuditService.FieldChangePayload();
            fc.fieldApiName = 'F_' + i;
            payload.fieldChanges.add(fc);
        }

        String jsonBody = JSON.serialize(payload);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(400, RestContext.response.statusCode);
        System.assert(resp.message.contains('fieldChanges count exceeds maximum limit'));
    }

    // 12. Retrieval of transaction details
    @IsTest
    static void testGetAudit_SingleTransactionDetail() {
        String jsonBody = createSamplePayloadJson('TX-GET-012', 'SUCCESS', 2, 2);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);
        DqmAuditService.saveAudit();

        // Perform GET by Transaction ID
        setupRestContext('GET', '/services/apexrest/dqm/v1/audit/TX-GET-012', null, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.getAudit();
        Test.stopTest();

        System.assert(resp.success);
        System.assertEquals(200, RestContext.response.statusCode);
        System.assertEquals('TX-GET-012', resp.transactionId);
        System.assertEquals(1, resp.transactions.size());
        System.assertEquals(2, resp.fieldChangesCount);
        System.assertEquals(2, resp.relatedImpactsCount);
    }

    // 13. Retrieval with filters
    @IsTest
    static void testGetAudit_FilterQuery() {
        // Insert two transactions
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', createSamplePayloadJson('TX-FILT-013A', 'SUCCESS', 0, 0), null);
        DqmAuditService.saveAudit();
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', createSamplePayloadJson('TX-FILT-013B', 'FAILED', 0, 0), null);
        DqmAuditService.saveAudit();

        // Query with status filter
        Map<String, String> params = new Map<String, String>{
            'status' => 'SUCCESS',
            'sObjectType' => 'Account'
        };
        setupRestContext('GET', '/services/apexrest/dqm/v1/audit', null, params);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.getAudit();
        Test.stopTest();

        System.assert(resp.success);
        System.assertEquals(200, RestContext.response.statusCode);
        System.assertNotEquals(null, resp.transactions);
        for (DQM_Merge_Transaction__c tx : resp.transactions) {
            System.assertEquals('SUCCESS', tx.Status__c);
            System.assertEquals('Account', tx.Object_API_Name__c);
        }
    }

    // 14. Unauthorized / Not Found access behavior
    @IsTest
    static void testUnauthorizedAccessBehavior() {
        // Non-existent transaction ID
        setupRestContext('GET', '/services/apexrest/dqm/v1/audit/TX-DOES-NOT-EXIST', null, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.getAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(404, RestContext.response.statusCode);
        System.assertEquals('NOT_FOUND', resp.errorCode);
    }

    // 15. Partial failure handling & rollback
    @IsTest
    static void testSaveTransactionAudit_RollbackOnFailure() {
        DqmAuditService.AuditPayload payload = new DqmAuditService.AuditPayload();
        payload.transactionId = 'TX-ROLLBACK-015';
        payload.sObjectType = 'Account';
        payload.status = 'SUCCESS';

        // Intentionally invalid field change without required Record_ID__c to trigger DML exception
        payload.fieldChanges = new List<DqmAuditService.FieldChangePayload>();
        DqmAuditService.FieldChangePayload fc = new DqmAuditService.FieldChangePayload();
        fc.recordId = null; // Required field
        fc.fieldApiName = null; // Required field
        payload.fieldChanges.add(fc);

        String jsonBody = JSON.serialize(payload);
        setupRestContext('POST', '/services/apexrest/dqm/v1/audit', jsonBody, null);

        Test.startTest();
        DqmAuditService.AuditResponse resp = DqmAuditService.saveAudit();
        Test.stopTest();

        System.assertEquals(false, resp.success);
        System.assertEquals(500, RestContext.response.statusCode);

        // Verify transaction header was rolled back
        Integer count = [SELECT COUNT() FROM DQM_Merge_Transaction__c WHERE Transaction_ID__c = 'TX-ROLLBACK-015'];
        System.assertEquals(0, count, 'Transaction header must be rolled back on child failure');
    }
}
