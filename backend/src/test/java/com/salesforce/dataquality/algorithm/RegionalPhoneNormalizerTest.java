package com.salesforce.dataquality.algorithm;

import org.junit.Test;
import static org.junit.Assert.*;

public class RegionalPhoneNormalizerTest {

    @Test
    public void testStrictCountryCodeEnforcementDoesNotGuess() {
        // Enforce explicit: raw number without '+' must be flagged UNRESOLVED_COUNTRY_CODE
        RegionalPhoneNormalizer.Result result = RegionalPhoneNormalizer.normalize("5550192834", "US", true);
        assertEquals(RegionalPhoneNormalizer.Status.UNRESOLVED_COUNTRY_CODE, result.getStatus());
        assertNull(result.getNormalizedValue());
        assertTrue(result.getMessage().contains("Not guessing"));
    }

    @Test
    public void testConfiguredDefaultRegionUS() {
        // Enforce explicit = false, default region = US: normalizes 10 digits
        RegionalPhoneNormalizer.Result result = RegionalPhoneNormalizer.normalize("5550192834", "US", false);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, result.getStatus());
        assertEquals("+1 (555) 019-2834", result.getNormalizedValue());
    }

    @Test
    public void testExplicitInternationalPlusRetained() {
        RegionalPhoneNormalizer.Result result = RegionalPhoneNormalizer.normalize("+44 20 7946 0991", "US", true);
        assertEquals(RegionalPhoneNormalizer.Status.NORMALIZED, result.getStatus());
        assertEquals("+44 2079460991", result.getNormalizedValue());
    }

    @Test
    public void testInvalidDigitCount() {
        RegionalPhoneNormalizer.Result result = RegionalPhoneNormalizer.normalize("123", "US", false);
        assertEquals(RegionalPhoneNormalizer.Status.INVALID_FORMAT, result.getStatus());
    }
}
