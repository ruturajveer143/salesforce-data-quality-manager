package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.dto.CleanupPreviewDTO;
import com.salesforce.dataquality.model.dto.QualityIssueDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.DataQualityService;
import com.salesforce.dataquality.service.SalesforceClientService;
import com.salesforce.dataquality.service.TransientRecordCache;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/quality-issues")
public class QualityIssueController {

    private final DataQualityService dataQualityService;
    private final TransientRecordCache transientRecordCache;
    private final SalesforceClientService salesforceClientService;

    public QualityIssueController(DataQualityService dataQualityService,
                                  TransientRecordCache transientRecordCache,
                                  SalesforceClientService salesforceClientService) {
        this.dataQualityService = dataQualityService;
        this.transientRecordCache = transientRecordCache;
        this.salesforceClientService = salesforceClientService;
    }

    @GetMapping("/{sObjectType}")
    public ResponseEntity<List<QualityIssueDTO>> getQualityIssues(
            @PathVariable String sObjectType,
            @RequestParam(required = false) String defaultRegion,
            @RequestParam(required = false) Boolean enforceExplicitCountryCode) {

        List<SalesforceRecord> records = getOrLoadRecords(sObjectType);
        List<QualityIssueDTO> issues = dataQualityService.analyzeRecords(records, defaultRegion, enforceExplicitCountryCode);
        return ResponseEntity.ok(issues);
    }

    @GetMapping("/{sObjectType}/previews")
    public ResponseEntity<List<CleanupPreviewDTO>> getCleanupPreviews(
            @PathVariable String sObjectType,
            @RequestParam(required = false) String defaultRegion,
            @RequestParam(required = false) Boolean enforceExplicitCountryCode) {

        List<SalesforceRecord> records = getOrLoadRecords(sObjectType);
        List<CleanupPreviewDTO> previews = dataQualityService.generateCleanupPreviews(records, defaultRegion, enforceExplicitCountryCode);
        return ResponseEntity.ok(previews);
    }

    private List<SalesforceRecord> getOrLoadRecords(String sObjectType) {
        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        if (records.isEmpty()) {
            records = salesforceClientService.queryRecords(sObjectType);
            transientRecordCache.put(sObjectType, records);
        }
        return records;
    }
}
