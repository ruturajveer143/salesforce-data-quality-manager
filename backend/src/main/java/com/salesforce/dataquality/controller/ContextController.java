package com.salesforce.dataquality.controller;

import com.salesforce.dataquality.model.salesforce.SObjectMetadata;
import com.salesforce.dataquality.service.SalesforceClientService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/context")
public class ContextController {

    private final SalesforceClientService salesforceClientService;

    public ContextController(SalesforceClientService salesforceClientService) {
        this.salesforceClientService = salesforceClientService;
    }

    @GetMapping("/org")
    public ResponseEntity<Map<String, Object>> getOrgContext() {
        // Mock Org Context in Phase 1 (No real credentials or demo org connection)
        return ResponseEntity.ok(Map.of(
                "orgId", "00D000000000001AAA",
                "orgName", "Local Development Sandbox",
                "isSandbox", true,
                "instanceUrl", "https://local-dev-mock.salesforce.com",
                "authMode", "MOCK_SYNTHETIC"
        ));
    }

    @GetMapping("/supported-objects")
    public ResponseEntity<List<String>> getSupportedObjects() {
        return ResponseEntity.ok(salesforceClientService.getSupportedObjects());
    }

    @GetMapping("/metadata/{sObjectType}")
    public ResponseEntity<SObjectMetadata> getMetadata(@PathVariable String sObjectType) {
        SObjectMetadata metadata = salesforceClientService.getMetadata(sObjectType);
        if (metadata == null) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok(metadata);
    }
}
