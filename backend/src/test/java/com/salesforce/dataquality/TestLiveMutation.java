package com.salesforce.dataquality;

import com.salesforce.dataquality.config.OAuthConfig;
import com.salesforce.dataquality.service.*;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;

public class TestLiveMutation {
    public static void main(String[] args) {
        try {
            OAuthTokenStorage storage = new OAuthTokenStorage();
            SalesforceOAuthService oauth = new SalesforceOAuthService(new OAuthConfig(), storage);
            if (!storage.hasValidAccessToken() && storage.hasRefreshToken()) {
                oauth.refreshAccessToken();
            }

            String accessToken = storage.getVolatileAccessToken();
            String instanceUrl = storage.getInstanceUrl();
            System.out.println("Instance URL: " + instanceUrl);
            System.out.println("Access token valid: " + (accessToken != null && !accessToken.isEmpty()));

            HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();

            // 1. Create a Controlled Test Lead A
            String leadAPayload = "{\"FirstName\":\"TestDQM_A\",\"LastName\":\"DuplicateLead1\",\"Company\":\"DigiCloud Test Corp\",\"Email\":\"testlead1@example.com\",\"Phone\":\"555-0101\"}";
            HttpRequest createLeadAReq = HttpRequest.newBuilder()
                    .uri(URI.create(instanceUrl + "/services/data/v60.0/sobjects/Lead"))
                    .header("Authorization", "Bearer " + accessToken)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(leadAPayload, StandardCharsets.UTF_8))
                    .build();
            HttpResponse<String> leadARes = client.send(createLeadAReq, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            System.out.println("Create Lead A Response: Status " + leadARes.statusCode() + " -> " + leadARes.body());

            String leadAId = SalesforceLiveRecordService.extractJsonString(leadARes.body(), "id");

            // 2. Create a Controlled Test Lead B (Duplicate) with allowSave=true header
            String leadBPayload = "{\"FirstName\":\"TestDQM_B\",\"LastName\":\"DuplicateLead1\",\"Company\":\"DigiCloud Test Corp\",\"Email\":\"testlead2@example.com\",\"Phone\":\"555-0102\"}";
            HttpRequest createLeadBReq = HttpRequest.newBuilder()
                    .uri(URI.create(instanceUrl + "/services/data/v60.0/sobjects/Lead"))
                    .header("Authorization", "Bearer " + accessToken)
                    .header("Content-Type", "application/json")
                    .header("Sforce-Duplicate-Rule-Header", "allowSave=true")
                    .POST(HttpRequest.BodyPublishers.ofString(leadBPayload, StandardCharsets.UTF_8))
                    .build();
            HttpResponse<String> leadBRes = client.send(createLeadBReq, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            System.out.println("Create Lead B Response: Status " + leadBRes.statusCode() + " -> " + leadBRes.body());

            String leadBId = SalesforceLiveRecordService.extractJsonString(leadBRes.body(), "id");

            // 3. Test Live Cleanup (PATCH Lead A Phone)
            String patchPayload = "{\"Phone\":\"+1 (555) 010-1000\",\"Title\":\"Data Quality Manager\"}";
            HttpRequest patchReq = HttpRequest.newBuilder()
                    .uri(URI.create(instanceUrl + "/services/data/v60.0/sobjects/Lead/" + leadAId))
                    .header("Authorization", "Bearer " + accessToken)
                    .header("Content-Type", "application/json")
                    .method("PATCH", HttpRequest.BodyPublishers.ofString(patchPayload, StandardCharsets.UTF_8))
                    .build();
            HttpResponse<String> patchRes = client.send(patchReq, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            System.out.println("PATCH Lead A Response: Status " + patchRes.statusCode() + " (204 expected for success)");

            // 4. Test Live SOAP Native Merge (Merge Lead B into Lead A)
            String soapMergeXml = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n" +
                    "<soapenv:Envelope xmlns:soapenv=\"http://schemas.xmlsoap.org/soap/envelope/\"\n" +
                    "                  xmlns:urn=\"urn:partner.soap.sforce.com\"\n" +
                    "                  xmlns:ens=\"urn:sobject.partner.soap.sforce.com\">\n" +
                    "    <soapenv:Header>\n" +
                    "        <urn:SessionHeader>\n" +
                    "            <urn:sessionId>" + accessToken + "</urn:sessionId>\n" +
                    "        </urn:SessionHeader>\n" +
                    "    </soapenv:Header>\n" +
                    "    <soapenv:Body>\n" +
                    "        <urn:merge>\n" +
                    "            <urn:request>\n" +
                    "                <urn:masterRecord>\n" +
                    "                    <ens:type>Lead</ens:type>\n" +
                    "                    <ens:Id>" + leadAId + "</ens:Id>\n" +
                    "                </urn:masterRecord>\n" +
                    "                <urn:recordToMergeIds>" + leadBId + "</urn:recordToMergeIds>\n" +
                    "            </urn:request>\n" +
                    "        </urn:merge>\n" +
                    "    </soapenv:Body>\n" +
                    "</soapenv:Envelope>";

            HttpRequest soapReq = HttpRequest.newBuilder()
                    .uri(URI.create(instanceUrl + "/services/Soap/u/v60.0"))
                    .header("Content-Type", "text/xml; charset=UTF-8")
                    .header("SOAPAction", "merge")
                    .POST(HttpRequest.BodyPublishers.ofString(soapMergeXml, StandardCharsets.UTF_8))
                    .build();
            HttpResponse<String> soapRes = client.send(soapReq, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            System.out.println("SOAP Merge Response: Status " + soapRes.statusCode() + " ->\n" + soapRes.body());

            // 5. Clean up Lead A
            HttpRequest deleteReq = HttpRequest.newBuilder()
                    .uri(URI.create(instanceUrl + "/services/data/v60.0/sobjects/Lead/" + leadAId))
                    .header("Authorization", "Bearer " + accessToken)
                    .DELETE()
                    .build();
            HttpResponse<String> delRes = client.send(deleteReq, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            System.out.println("Clean up Lead A Response: Status " + delRes.statusCode() + " (204 expected for success)");

        } catch (Exception e) {
            e.printStackTrace();
        }
    }
}
