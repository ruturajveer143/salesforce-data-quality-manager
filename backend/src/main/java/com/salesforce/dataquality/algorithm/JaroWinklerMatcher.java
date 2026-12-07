package com.salesforce.dataquality.algorithm;

/**
 * Deterministic Jaro-Winkler string distance metric optimized for short enterprise strings
 * (names, company titles, addresses) and typo detection.
 * 100% local calculation - zero external network or AI dependencies.
 */
public class JaroWinklerMatcher {

    private static final double DEFAULT_THRESHOLD = 0.7;
    private static final double PREFIX_SCALE = 0.1;
    private static final int MAX_PREFIX_LENGTH = 4;

    /**
     * Calculates the Jaro-Winkler similarity score between two strings.
     * @return similarity score between 0.0 (completely dissimilar) and 1.0 (exact match)
     */
    public static double similarity(String s1, String s2) {
        if (s1 == null || s2 == null) {
            return 0.0;
        }

        String str1 = s1.trim().toLowerCase();
        String str2 = s2.trim().toLowerCase();

        if (str1.equals(str2)) {
            return 1.0;
        }
        if (str1.isEmpty() || str2.isEmpty()) {
            return 0.0;
        }

        int matchDistance = Math.max(str1.length(), str2.length()) / 2 - 1;
        if (matchDistance < 0) {
            matchDistance = 0;
        }

        boolean[] s1Matches = new boolean[str1.length()];
        boolean[] s2Matches = new boolean[str2.length()];

        int matches = 0;
        for (int i = 0; i < str1.length(); i++) {
            int start = Math.max(0, i - matchDistance);
            int end = Math.min(i + matchDistance + 1, str2.length());

            for (int j = start; j < end; j++) {
                if (s2Matches[j]) continue;
                if (str1.charAt(i) != str2.charAt(j)) continue;

                s1Matches[i] = true;
                s2Matches[j] = true;
                matches++;
                break;
            }
        }

        if (matches == 0) {
            return 0.0;
        }

        int transpositions = 0;
        int k = 0;
        for (int i = 0; i < str1.length(); i++) {
            if (!s1Matches[i]) continue;
            while (!s2Matches[k]) {
                k++;
            }
            if (str1.charAt(i) != str2.charAt(k)) {
                transpositions++;
            }
            k++;
        }

        double jaro = ((double) matches / str1.length()
                + (double) matches / str2.length()
                + (double) (matches - transpositions / 2.0) / matches) / 3.0;

        if (jaro < DEFAULT_THRESHOLD) {
            return Math.round(jaro * 1000.0) / 1000.0;
        }

        int prefix = 0;
        int maxPrefix = Math.min(MAX_PREFIX_LENGTH, Math.min(str1.length(), str2.length()));
        for (int i = 0; i < maxPrefix; i++) {
            if (str1.charAt(i) == str2.charAt(i)) {
                prefix++;
            } else {
                break;
            }
        }

        double jaroWinkler = jaro + prefix * PREFIX_SCALE * (1.0 - jaro);
        return Math.round(Math.min(1.0, jaroWinkler) * 1000.0) / 1000.0;
    }
}
