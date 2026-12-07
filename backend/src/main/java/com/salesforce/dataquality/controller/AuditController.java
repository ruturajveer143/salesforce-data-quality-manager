package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.entity.AuditEntry;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.*;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.time.Instant;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/audit")
public class AuditController {

    private final AuditHistoryService auditHistoryService;
    private final CompensatingActionService compensatingActionService;
    private final TransientRecordCache transientRecordCache;

    public AuditController(AuditHistoryService auditHistoryService,
                           CompensatingActionService compensatingActionService,
                           TransientRecordCache transientRecordCache) {
        this.auditHistoryService = auditHistoryService;
        this.compensatingActionService = compensatingActionService;
        this.transientRecordCache = transientRecordCache;
    }

    @GetMapping("/logs")
    public ResponseEntity<List<AuditEntry>> getLogs(@RequestParam(required = false) String sObjectType) {
        return ResponseEntity.ok(auditHistoryService.getAuditHistory(sObjectType));
    }

    @PostMapping("/purge")
    public ResponseEntity<Map<String, Object>> purgeExpired() {
        int deletedCount = auditHistoryService.purgeExpiredAuditLogs();
        return ResponseEntity.ok(Map.of(
                "deletedCount", deletedCount,
                "status", "PURGE_COMPLETE"
        ));
    }

    /**
     * Pre-flight revalidation for compensating actions.
     */
    @PostMapping("/reversal-preflight")
    public ResponseEntity<CompensatingActionService.ReversalPreflightResult> preflightReversal(
            @RequestParam String sObjectType,
            @RequestParam String recordId,
            @RequestParam String operationTimestampIso) {

        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        SalesforceRecord target = records.stream().filter(r -> r.getId().equals(recordId)).findFirst().orElse(null);

        Instant opTime = Instant.parse(operationTimestampIso);
        CompensatingActionService.ReversalPreflightResult result =
                compensatingActionService.validateForReversal(target, opTime);

        return ResponseEntity.ok(result);
    }
}
