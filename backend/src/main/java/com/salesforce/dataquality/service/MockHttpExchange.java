package com.salesforce.dataquality.service;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpContext;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpPrincipal;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;

/**
 * Pure JDK mock HttpExchange for headless, socket-free testing of StandaloneLocalServer.
 * Allows exhaustive verification of routing, security rules, and payloads in restricted environments.
 */
public class MockHttpExchange extends HttpExchange {

    private final String method;
    private final URI uri;
    private final Headers requestHeaders = new Headers();
    private final Headers responseHeaders = new Headers();
    private final ByteArrayOutputStream responseBody = new ByteArrayOutputStream();
    private InputStream requestBody;
    private int responseCode = -1;
    private long responseLength = -1;
    private final InetSocketAddress remoteAddress;
    private final InetSocketAddress localAddress;

    public MockHttpExchange(String method, String path, String body) {
        this.method = method != null ? method : "GET";
        this.uri = URI.create(path);
        byte[] bytes = body != null ? body.getBytes(StandardCharsets.UTF_8) : new byte[0];
        this.requestBody = new ByteArrayInputStream(bytes);
        this.remoteAddress = new InetSocketAddress("127.0.0.1", 54321);
        this.localAddress = new InetSocketAddress("127.0.0.1", 8080);
    }

    public MockHttpExchange(String method, String path) {
        this(method, path, null);
    }

    public MockHttpExchange withHeader(String key, String value) {
        requestHeaders.set(key, value);
        return this;
    }

    @Override public Headers getRequestHeaders() { return requestHeaders; }
    @Override public Headers getResponseHeaders() { return responseHeaders; }
    @Override public URI getRequestURI() { return uri; }
    @Override public String getRequestMethod() { return method; }
    @Override public HttpContext getHttpContext() { return null; }
    @Override public void close() {}
    @Override public InputStream getRequestBody() { return requestBody; }
    @Override public OutputStream getResponseBody() { return responseBody; }

    @Override
    public void sendResponseHeaders(int rCode, long responseLength) {
        this.responseCode = rCode;
        this.responseLength = responseLength;
    }

    @Override public InetSocketAddress getRemoteAddress() { return remoteAddress; }
    @Override public int getResponseCode() { return responseCode; }
    @Override public InetSocketAddress getLocalAddress() { return localAddress; }
    @Override public String getProtocol() { return "HTTP/1.1"; }
    @Override public Object getAttribute(String name) { return null; }
    @Override public void setAttribute(String name, Object value) {}
    @Override public void setStreams(InputStream i, OutputStream o) { this.requestBody = i; }
    @Override public HttpPrincipal getPrincipal() { return null; }

    public String getResponseBodyAsString() {
        return responseBody.toString(StandardCharsets.UTF_8);
    }
}
