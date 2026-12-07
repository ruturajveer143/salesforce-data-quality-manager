package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

public class AuditRetentionTest {

    @Test
    public void testRecordIdFormattingModes() {
        LocalSecurityProperties props = new LocalSecurityProperties();
        AuditHistoryService service = new AuditHistoryService(null, props);

        List<String> ids = List.of("0018W000024fQoGQAU", "0018W000024fQoHQAU");

        // Mode 1: HASHED (SHA-256 hex short hash, non-reversible PII protection)
        String hashed = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.HASHED);
        assertTrue(hashed.startsWith("["));
        assertFalse(hashed.contains("0018W000024fQoGQAU"), "Hashed mode must not reveal raw record ID");

        // Mode 2: PSEUDONYMIZED (Masked with last 4 characters preserved)
        String pseudo = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.PSEUDONYMIZED);
        assertTrue(pseudo.contains("REC-***-GQAU"));
        assertTrue(pseudo.contains("REC-***-HQAU"));

        // Mode 3: FULL
        String full = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.FULL);
        assertTrue(full.contains("0018W000024fQoGQAU"));

        // Mode 4: NONE
        String none = service.formatRecordIds(ids, LocalSecurityProperties.RecordIdStorageMode.NONE);
        assertEquals("[REDACTED]", none);
    }
}
