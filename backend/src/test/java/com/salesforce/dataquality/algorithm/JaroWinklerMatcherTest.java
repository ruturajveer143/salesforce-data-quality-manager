package com.salesforce.dataquality.algorithm;

import org.junit.Test;
import static org.junit.Assert.*;

public class JaroWinklerMatcherTest {

    @Test
    public void testExactMatch() {
        assertEquals(1.0, JaroWinklerMatcher.similarity("Acme Corp", "Acme Corp"), 0.001);
        assertEquals(1.0, JaroWinklerMatcher.similarity("ACME CORP", "acme corp"), 0.001);
    }

    @Test
    public void testFuzzyMatch() {
        double sim = JaroWinklerMatcher.similarity("Acme Global Solutions Inc", "ACME Global Solutions");
        assertTrue("Expected similarity >= 0.85, got: " + sim, sim >= 0.85);
    }

    @Test
    public void testCompletelyDissimilar() {
        double sim = JaroWinklerMatcher.similarity("Apple Computer", "Zebra Logistics");
        assertTrue("Expected low similarity, got: " + sim, sim < 0.50);
    }

    @Test
    public void testNullAndEmpty() {
        assertEquals(0.0, JaroWinklerMatcher.similarity(null, "Acme"), 0.001);
        assertEquals(0.0, JaroWinklerMatcher.similarity("", "Acme"), 0.001);
    }
}
