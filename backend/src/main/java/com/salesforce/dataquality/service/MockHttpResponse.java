package com.salesforce.dataquality.service;

import javax.net.ssl.SSLSession;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Pure JDK mock HttpResponse for unit tests.
 */
public class MockHttpResponse implements HttpResponse<String> {

    private final int statusCode;
    private final String body;
    private final HttpRequest request;

    public MockHttpResponse(int statusCode, String body, HttpRequest request) {
        this.statusCode = statusCode;
        this.body = body != null ? body : "";
        this.request = request;
    }

    public MockHttpResponse(int statusCode, String body) {
        this(statusCode, body, null);
    }

    @Override public int statusCode() { return statusCode; }
    @Override public String body() { return body; }
    @Override public HttpRequest request() { return request; }
    @Override public Optional<HttpResponse<String>> previousResponse() { return Optional.empty(); }
    @Override public HttpHeaders headers() {
        return HttpHeaders.of(Collections.emptyMap(), (a, b) -> true);
    }
    @Override public Optional<SSLSession> sslSession() { return Optional.empty(); }
    @Override public URI uri() { return request != null ? request.uri() : URI.create("http://localhost"); }
    @Override public HttpClient.Version version() { return HttpClient.Version.HTTP_2; }
}
