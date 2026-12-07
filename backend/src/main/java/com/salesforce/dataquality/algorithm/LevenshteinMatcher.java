package com.salesforce.dataquality.algorithm;

/**
 * Standard Levenshtein edit distance metric.
 * 100% local calculation.
 */
public class LevenshteinMatcher {

    public static int distance(String s1, String s2) {
        if (s1 == null && s2 == null) return 0;
        if (s1 == null) return s2.length();
        if (s2 == null) return s1.length();

        String str1 = s1.trim().toLowerCase();
        String str2 = s2.trim().toLowerCase();

        int[] costs = new int[str2.length() + 1];
        for (int j = 0; j <= str2.length(); j++) {
            costs[j] = j;
        }

        for (int i = 1; i <= str1.length(); i++) {
            costs[0] = i;
            int nw = i - 1;
            for (int j = 1; j <= str2.length(); j++) {
                int cj = Math.min(1 + Math.min(costs[j], costs[j - 1]),
                        str1.charAt(i - 1) == str2.charAt(j - 1) ? nw : nw + 1);
                nw = costs[j];
                costs[j] = cj;
            }
        }

        return costs[str2.length()];
    }

    public static double normalizedSimilarity(String s1, String s2) {
        if (s1 == null || s2 == null) return 0.0;
        int maxLen = Math.max(s1.trim().length(), s2.trim().length());
        if (maxLen == 0) return 1.0;
        int dist = distance(s1, s2);
        return Math.round((1.0 - ((double) dist / maxLen)) * 1000.0) / 1000.0;
    }
}
