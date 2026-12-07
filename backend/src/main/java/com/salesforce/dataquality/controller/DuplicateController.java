package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.dto.DuplicateGroupDTO;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import com.salesforce.dataquality.service.DuplicateDetectionService;
import com.salesforce.dataquality.service.SalesforceClientService;
import com.salesforce.dataquality.service.TransientRecordCache;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/duplicates")
public class DuplicateController {

    private final DuplicateDetectionService duplicateDetectionService;
    private final TransientRecordCache transientRecordCache;
    private final SalesforceClientService salesforceClientService;

    public DuplicateController(DuplicateDetectionService duplicateDetectionService,
                               TransientRecordCache transientRecordCache,
                               SalesforceClientService salesforceClientService) {
        this.duplicateDetectionService = duplicateDetectionService;
        this.transientRecordCache = transientRecordCache;
        this.salesforceClientService = salesforceClientService;
    }

    @GetMapping("/{sObjectType}")
    public ResponseEntity<List<DuplicateGroupDTO>> getDuplicates(@PathVariable String sObjectType) {
        List<SalesforceRecord> records = transientRecordCache.get(sObjectType);
        if (records.isEmpty()) {
            records = salesforceClientService.queryRecords(sObjectType);
            transientRecordCache.put(sObjectType, records);
        }

        List<DuplicateGroupDTO> duplicates = duplicateDetectionService.detectDuplicates(records);
        return ResponseEntity.ok(duplicates);
    }
}
