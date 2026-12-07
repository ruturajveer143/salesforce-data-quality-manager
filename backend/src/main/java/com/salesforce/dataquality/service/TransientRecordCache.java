package com.salesforce.dataquality.service;

import com.salesforce.dataquality.config.LocalSecurityProperties;
import com.salesforce.dataquality.model.salesforce.SalesforceRecord;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Ephemeral in-memory customer record cache.
 * Resides exclusively in JVM RAM with a sliding 30-minute TTL.
 * Strictly adheres to Customer Data Privacy: ZERO disk persistence.
 */
@Component
public class TransientRecordCache {

    private final LocalSecurityProperties properties;

    private static class CacheEntry {
        final List<SalesforceRecord> records;
        final Instant expiresAt;

        CacheEntry(List<SalesforceRecord> records, Instant expiresAt) {
            this.records = records;
            this.expiresAt = expiresAt;
        }
    }

    private final ConcurrentHashMap<String, CacheEntry> cache = new ConcurrentHashMap<>();

    public TransientRecordCache(LocalSecurityProperties properties) {
        this.properties = properties;
    }

    public void put(String sObjectType, List<SalesforceRecord> records) {
        if (sObjectType == null || records == null) return;
        int ttlMinutes = properties.getCache().getTtlMinutes();
        Instant expiry = Instant.now().plusSeconds((long) ttlMinutes * 60);
        cache.put(sObjectType.toUpperCase(), new CacheEntry(new ArrayList<>(records), expiry));
    }

    public List<SalesforceRecord> get(String sObjectType) {
        if (sObjectType == null) return Collections.emptyList();
        CacheEntry entry = cache.get(sObjectType.toUpperCase());
        if (entry == null) return Collections.emptyList();

        if (Instant.now().isAfter(entry.expiresAt)) {
            cache.remove(sObjectType.toUpperCase());
            return Collections.emptyList();
        }
        return Collections.unmodifiableList(entry.records);
    }

    public void clear(String sObjectType) {
        if (sObjectType != null) {
            cache.remove(sObjectType.toUpperCase());
        }
    }

    public void clearAll() {
        cache.clear();
    }
}
