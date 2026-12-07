package com.salesforce.dataquality.service;

import org.junit.runner.JUnitCore;
import org.junit.runner.Result;
import org.junit.runner.RunWith;
import org.junit.runner.notification.Failure;
import org.junit.runners.Suite;

/**
 * Test Suite grouping all core standalone service layer unit tests:
 * - LocalPairingSecretManagerTest (SEC-07: One-Time Pairing OTP, TTL, Client Secret, Replay Protection)
 * - AuditSecretManagerTest (SEC-11: Dynamic Keystore, HMAC-SHA-256 Stability, Versioning, Rotation)
 */
@RunWith(Suite.class)
@Suite.SuiteClasses({
    LocalPairingSecretManagerTest.class,
    AuditSecretManagerTest.class,
    DataQualityIntelligenceTest.class
})
public class ServiceUnitTestSuite {

    public static void main(String[] args) {
        System.out.println("==========================================================================");
        System.out.println("  RUNNING SERVICE LAYER UNIT TESTS");
        System.out.println("==========================================================================");

        Result result = JUnitCore.runClasses(ServiceUnitTestSuite.class);

        System.out.printf("Service Unit Tests: Ran %d tests, %d failed in %d ms%n",
                result.getRunCount(), result.getFailureCount(), result.getRunTime());

        for (Failure failure : result.getFailures()) {
            System.err.println("  [FAIL] " + failure.getTestHeader() + ": " + failure.getMessage());
            if (failure.getException() != null) {
                failure.getException().printStackTrace();
            }
        }
        System.out.println("==========================================================================");

        if (result.wasSuccessful()) {
            System.out.println("  ALL SERVICE LAYER UNIT TESTS PASSED");
            System.exit(0);
        } else {
            System.err.println("  SOME SERVICE LAYER UNIT TESTS FAILED");
            System.exit(1);
        }
    }
}
