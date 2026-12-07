package com.salesforce.dataquality.algorithm;

import org.junit.Test;
import static org.junit.Assert.*;

public class EmailDomainAdvisorTest {

    @Test
    public void testTypoDomainSuggestion() {
        EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect("sarah.connor@gmai.com");
        assertTrue(advice.isTypoDetected());
        assertEquals("sarah.connor@gmail.com", advice.getSuggestedEmail());
        assertEquals("gmail.com", advice.getSuggestedDomain());
        assertTrue(advice.getAdvisoryNote().contains("Suggested domain correction"));
    }

    @Test
    public void testValidEmailNoTypo() {
        EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect("sarah.connor@gmail.com");
        assertFalse(advice.isTypoDetected());
        assertNull(advice.getSuggestedEmail());
    }

    @Test
    public void testHotmailTypo() {
        EmailDomainAdvisor.Advice advice = EmailDomainAdvisor.inspect("user@hotmial.com");
        assertTrue(advice.isTypoDetected());
        assertEquals("user@hotmail.com", advice.getSuggestedEmail());
    }
}
