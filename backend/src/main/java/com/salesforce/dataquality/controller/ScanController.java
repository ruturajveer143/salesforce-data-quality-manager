package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.dto.QualityIssueDTO;
import com.salesforce.dataquality.model.dto.ScanRequestDTO;
import com.salesforce.dataquality.model.dto.ScanSummaryDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.*;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.time.Instant;
import java.util.List;

@RestController
@RequestMapping("/api/scan")
public class ScanController {

    private final SalesforceClientService salesforceClientService;
    private final DuplicateDetectionService duplicateDetectionService;
    private final DataQualityService dataQualityService;
    private final TransientRecordCache transientRecordCache;

    public ScanController(SalesforceClientService salesforceClientService,
                          DuplicateDetectionService duplicateDetectionService,
                          DataQualityService dataQualityService,
                          TransientRecordCache transientRecordCache) {
        this.salesforceClientService = salesforceClientService;
        this.duplicateDetectionService = duplicateDetectionService;
        this.dataQualityService = dataQualityService;
        this.transientRecordCache = transientRecordCache;
    }

    @PostMapping
    public ResponseEntity<ScanSummaryDTO> executeScan(@RequestBody ScanRequestDTO request) {
        long startTime = System.currentTimeMillis();
        String sObjectType = request.getSObjectType() != null ? request.getSObjectType() : "Account";

        // 1. Query records from adapter (Mock in Phase 1)
        List<SalesforceRecord> records = salesforceClientService.queryRecords(sObjectType);

        // 2. Cache in volatile RAM memory (Zero disk persistence)
        transientRecordCache.put(sObjectType, records);

        // 3. Detect duplicates and quality issues
        int dupCount = duplicateDetectionService.detectDuplicates(records).size();
        List<QualityIssueDTO> issues = dataQualityService.analyzeRecords(records, request.getDefaultRegion(), request.getEnforceExplicitCountryCode());

        long duration = System.currentTimeMillis() - startTime;

        ScanSummaryDTO summary = new ScanSummaryDTO(
                sObjectType,
                records.size(),
                dupCount,
                issues.size(),
                duration,
                Instant.now()
        );

        return ResponseEntity.ok(summary);
    }
}
