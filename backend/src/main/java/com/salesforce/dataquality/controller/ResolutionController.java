package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.dto.CleanupPreviewDTO;
import com.salesforce.dataquality.model.dto.MergeProposalDTO;
import com.salesforce.dataquality.model.entity.AuditEntry;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.*;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/resolution")
public class ResolutionController {

    private final MergeResolutionService mergeResolutionService;
    private final TransientRecordCache transientRecordCache;
    private final SalesforceClientService salesforceClientService;
    private final AuditHistoryService auditHistoryService;

    public ResolutionController(MergeResolutionService mergeResolutionService,
                                TransientRecordCache transientRecordCache,
                                SalesforceClientService salesforceClientService,
                                AuditHistoryService auditHistoryService) {
        this.mergeResolutionService = mergeResolutionService;
        this.transientRecordCache = transientRecordCache;
        this.salesforceClientService = salesforceClientService;
        this.auditHistoryService = auditHistoryService;
    }

    /**
     * Previews a merge proposal. Strictly does NOT execute a merge.
     */
    @PostMapping("/merge-proposal")
    public ResponseEntity<MergeProposalDTO> previewMergeProposal(
            @RequestParam String sObjectType,
            @RequestParam String masterRecordId) {

        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        if (records.isEmpty()) {
            records = salesforceClientService.queryRecords(sObjectType);
            transientRecordCache.put(sObjectType, records);
        }

        MergeProposalDTO proposal = mergeResolutionService.createMergeProposal(sObjectType, masterRecordId, records);
        return ResponseEntity.ok(proposal);
    }

    /**
     * Applies user-approved field cleanups in-memory and logs an operational audit entry.
     */
    @PostMapping("/apply-cleanup")
    public ResponseEntity<Map<String, Object>> applyApprovedCleanup(
            @RequestParam String sObjectType,
            @RequestBody List<CleanupPreviewDTO> approvedCleanups) {

        List<CleanupPreviewDTO> approved = approvedCleanups.stream().filter(CleanupPreviewDTO::isApproved).toList();
        if (approved.isEmpty()) {
            return ResponseEntity.badRequest().body(Map.of("error", "No cleanups were approved by user"));
        }

        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        List<String> recordIdsModified = approved.stream().map(CleanupPreviewDTO::getRecordId).distinct().toList();
        List<String> fieldsModified = approved.stream().map(CleanupPreviewDTO::getFieldName).distinct().toList();

        // Apply in-memory (Phase 1 local simulation)
        for (CleanupPreviewDTO diff : approved) {
            for (SalesforceRecord rec : records) {
                if (rec.getId().equals(diff.getRecordId())) {
                    rec.setField(diff.getFieldName(), diff.getProposedValue());
                }
            }
        }
        transientRecordCache.put(sObjectType, records);

        // Log non-PII operational audit record (Condition 1)
        AuditEntry auditEntry = auditHistoryService.logOperation(
                sObjectType,
                "BULK_CLEANUP",
                recordIdsModified,
                fieldsModified,
                "SUCCESS",
                null
        );

        return ResponseEntity.ok(Map.of(
                "status", "APPLIED_IN_MEMORY",
                "operationId", auditEntry.getOperationId(),
                "recordsModifiedCount", recordIdsModified.size(),
                "fieldsModified", fieldsModified,
                "auditLogged", true
        ));
    }
}
