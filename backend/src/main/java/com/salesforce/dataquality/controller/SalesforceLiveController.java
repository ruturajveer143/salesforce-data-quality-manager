package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.service.SalesforceLiveRecordService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * Spring Boot REST Controller handling dynamic object exploration,
 * describe metadata inspection, and read-only paginated record retrieval.
 * Guarded by LocalSecurityFilter (strict Origin check & 256-bit session token).
 * Strictly READ-ONLY: Never updates, deletes, or modifies Salesforce data.
 */
@RestController
@RequestMapping("/api/salesforce")
public class SalesforceLiveController {

    private final SalesforceLiveRecordService liveRecordService;

    public SalesforceLiveController(SalesforceLiveRecordService liveRecordService) {
        this.liveRecordService = liveRecordService;
    }

    @GetMapping("/objects")
    public ResponseEntity<List<Map<String, Object>>> getObjects(
            @RequestParam(required = false) String q,
            @RequestParam(required = false, defaultValue = "false") boolean refresh) {
        if (refresh) {
            liveRecordService.fetchDescribeGlobal(true);
        }
        return ResponseEntity.ok(liveRecordService.searchObjects(q, 100));
    }

    @GetMapping("/describe/{objectName}")
    public ResponseEntity<Map<String, Object>> describeObject(@PathVariable String objectName) {
        try {
            return ResponseEntity.ok(liveRecordService.describeObject(objectName));
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        } catch (IllegalStateException e) {
            return ResponseEntity.status(401).body(Map.of("error", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.status(502).body(Map.of("error", e.getMessage()));
        }
    }

    @PostMapping("/records/query")
    public ResponseEntity<Map<String, Object>> queryRecords(@RequestBody(required = false) Map<String, Object> body) {
        String sObjectType = body != null ? String.valueOf(body.get("sObjectType")) : null;
        String action = body != null && body.get("action") != null ? String.valueOf(body.get("action")) : "FIRST";
        int page = 1;
        if (body != null && body.containsKey("page")) {
            try {
                page = Integer.parseInt(String.valueOf(body.get("page")));
            } catch (NumberFormatException ignored) {}
        }
        int pageSize = 20;
        if (body != null && body.containsKey("pageSize")) {
            try {
                pageSize = Integer.parseInt(String.valueOf(body.get("pageSize")));
            } catch (NumberFormatException ignored) {}
        } else if (body != null && body.containsKey("limit")) {
            try {
                pageSize = Integer.parseInt(String.valueOf(body.get("limit")));
            } catch (NumberFormatException ignored) {}
        }

        try {
            return ResponseEntity.ok(liveRecordService.queryRecordsPage(sObjectType, page, action, pageSize));
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(Map.of("error", e.getMessage()));
        } catch (IllegalStateException e) {
            return ResponseEntity.status(401).body(Map.of("error", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.status(502).body(Map.of("error", e.getMessage()));
        }
    }
}
