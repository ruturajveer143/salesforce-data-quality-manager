package com.salesforce.dataquality;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * Salesforce Data Quality Manager - Backend Application.
 * Bound to 127.0.0.1 (local loopback).
 */
@SpringBootApplication
public class SalesforceDataQualityApplication {

    public static void main(String[] args) {
        SpringApplication.run(SalesforceDataQualityApplication.class, args);
    }
}
