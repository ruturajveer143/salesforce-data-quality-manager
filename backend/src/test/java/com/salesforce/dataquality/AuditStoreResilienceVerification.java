package com.salesforce.dataquality;

import com.salesforce.dataquality.model.transaction.MergeTransaction;
import com.salesforce.dataquality.model.transaction.TransactionStatus;
import com.salesforce.dataquality.service.PersistentAuditStore;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.*;

public class AuditStoreResilienceVerification {

    public static void main(String[] args) throws Exception {
        System.out.println("--- RUNNING PERSISTENT AUDIT STORE RESILIENCE VERIFICATION ---");

        // 1. Corrupted file handling: Completely malformed JSON
        Path corruptFile = Files.createTempFile("corrupt-audit-", ".json");
        try {
            Files.writeString(corruptFile, "{ totally invalid json: [[[ broken");
            PersistentAuditStore store = new PersistentAuditStore(corruptFile);
            if (store.getAllTransactions().isEmpty()) {
                System.out.println("[PASS] Corrupted file safely handled without crashing (0 records loaded)");
            } else {
                System.err.println("[FAIL] Unexpected records loaded from corrupt file");
                System.exit(1);
            }
        } finally {
            Files.deleteIfExists(corruptFile);
        }

        // 2. Corrupted file handling: Partial/truncated JSON array
        Path truncatedFile = Files.createTempFile("truncated-audit-", ".json");
        try {
            Files.writeString(truncatedFile, "[{\"transactionId\":\"TX-VALID-1\",\"status\":\"SUCCESS\"}, {\"transactionId\":\"TX-BROKEN");
            PersistentAuditStore store2 = new PersistentAuditStore(truncatedFile);
            if (store2.getTransaction("TX-VALID-1") != null) {
                System.out.println("[PASS] Truncated file recovered valid transaction TX-VALID-1");
            } else {
                System.err.println("[FAIL] Valid transaction not recovered from truncated array");
                System.exit(1);
            }
        } finally {
            Files.deleteIfExists(truncatedFile);
        }

        // 3. Concurrency verification: 20 concurrent threads writing transactions
        Path concurrentFile = Files.createTempFile("concurrent-audit-", ".json");
        try {
            PersistentAuditStore concurrentStore = new PersistentAuditStore(concurrentFile);
            int threadCount = 20;
            ExecutorService pool = Executors.newFixedThreadPool(threadCount);
            CountDownLatch latch = new CountDownLatch(threadCount);
            List<Future<?>> futures = new ArrayList<>();

            for (int i = 0; i < threadCount; i++) {
                final int idx = i;
                futures.add(pool.submit(() -> {
                    try {
                        MergeTransaction tx = new MergeTransaction("TX-CONCURRENT-" + idx, "Account", "001M" + idx, List.of("001D" + idx));
                        tx.setStatus(TransactionStatus.SUCCESS);
                        concurrentStore.saveTransaction(tx);
                    } finally {
                        latch.countDown();
                    }
                }));
            }

            latch.await(5, TimeUnit.SECONDS);
            pool.shutdown();

            for (Future<?> f : futures) {
                f.get(); // Check for exceptions
            }

            if (concurrentStore.countTransactions(null, null) == threadCount) {
                System.out.printf("[PASS] Concurrent transactions verification passed (%d/%d transactions saved)%n",
                        concurrentStore.countTransactions(null, null), threadCount);
            } else {
                System.err.printf("[FAIL] Concurrent count mismatch: expected %d, got %d%n",
                        threadCount, concurrentStore.countTransactions(null, null));
                System.exit(1);
            }

            // Verify persistence after restart
            PersistentAuditStore reloadedStore = new PersistentAuditStore(concurrentFile);
            if (reloadedStore.countTransactions(null, null) == threadCount) {
                System.out.printf("[PASS] Post-restart persistence verified (%d/%d transactions survived)%n",
                        reloadedStore.countTransactions(null, null), threadCount);
            } else {
                System.err.printf("[FAIL] Reloaded count mismatch: expected %d, got %d%n",
                        threadCount, reloadedStore.countTransactions(null, null));
                System.exit(1);
            }

        } finally {
            Files.deleteIfExists(concurrentFile);
        }

        System.out.println("--- ALL AUDIT STORE RESILIENCE CHECKS PASSED ---");
    }
}
