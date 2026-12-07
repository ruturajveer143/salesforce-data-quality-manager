import pytest
from httpx import ASGITransport, AsyncClient
from app.core.config import settings
from app.core.security import session_manager
from app.main import app
from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.field_eligibility import get_eligible_field_descriptors
from app.matching.rapid_matcher import MatchClassification, RapidIdentityMatcher
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage


def _headers():
    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


LEAD_DESCRIBE = {
    "name": "Lead",
    "label": "Lead",
    "custom": False,
    "queryable": True,
    "fields": [
        {"name": "Id", "label": "Lead ID", "type": "id", "updateable": False, "createable": False},
        {"name": "FirstName", "label": "First Name", "type": "string", "updateable": True, "createable": True},
        {"name": "LastName", "label": "Last Name", "type": "string", "updateable": True, "createable": True},
        {"name": "Name", "label": "Full Name", "type": "string", "updateable": False, "createable": False},
        {"name": "Title", "label": "Title", "type": "string", "updateable": True, "createable": True},
        {"name": "Company", "label": "Company", "type": "string", "updateable": True, "createable": True},
        {"name": "Email", "label": "Email", "type": "email", "updateable": True, "createable": True},
        {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True},
        {"name": "CurrentGenerators__c", "label": "Current Generator(s)", "type": "string", "custom": True, "updateable": True, "createable": True},
        {"name": "SICCode__c", "label": "SIC Code", "type": "string", "custom": True, "updateable": True, "createable": True},
        {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False},
        {"name": "LastModifiedDate", "label": "Last Modified Date", "type": "datetime", "updateable": False, "createable": False},
        {"name": "SystemModstamp", "label": "System Modstamp", "type": "datetime", "updateable": False, "createable": False},
    ],
}


def test_eligible_fields_exclude_system_and_expose_friendly_labels():
    fields = get_eligible_field_descriptors(LEAD_DESCRIBE)
    names = [f["name"] for f in fields]
    for excluded in ("Id", "CreatedDate", "LastModifiedDate", "SystemModstamp"):
        assert excluded not in names
    assert "Email" in names
    assert "Phone" in names
    assert "Company" in names
    assert "Name" in names
    assert "FirstName" in names
    assert "LastName" in names
    email_desc = next(f for f in fields if f["name"] == "Email")
    assert email_desc["label"] == "Email"


def test_lead_title_and_boilerplate_never_produce_false_100_match():
    lead_a = {
        "Id": "00Q000000000001AAA",
        "FirstName": "Patricia",
        "LastName": "Feager",
        "Name": "Patricia Feager",
        "Title": "CEO",
        "Company": "International Shipping Co.",
        "Email": "patricia_feager@is.com",
        "Phone": "+1 (336) 777-1970",
        "CurrentGenerators__c": "All",
        "SICCode__c": "2768",
    }
    lead_b = {
        "Id": "00Q000000000002AAA",
        "FirstName": "Eugena",
        "LastName": "Luce",
        "Name": "Eugena Luce",
        "Title": "CEO",
        "Company": "Pacific Retail Group",
        "Email": "eluce@pacificretail.com",
        "Phone": "+1 (781) 270-6500",
        "CurrentGenerators__c": "All",
        "SICCode__c": "2768",
    }

    res, exp = RapidIdentityMatcher.evaluate_detailed(lead_a, lead_b, describe_meta=LEAD_DESCRIBE)
    assert res.classification == MatchClassification.NOT_DUPLICATE
    assert res.confidence_score < 45
    assert any("name" in cf.lower() for cf in exp["conflictingFields"])
    assert "Company" in exp["conflictingFields"]
    assert "Email" in exp["conflictingFields"]


def test_different_contacts_at_same_company_office_phone_not_100_confirmed():
    rose = {
        "Id": "003000000000001AAA",
        "FirstName": "Rose",
        "LastName": "Gonzalez",
        "Name": "Rose Gonzalez",
        "Title": "SVP, Procurement",
        "Email": "rose@edge.com",
        "Phone": "(512) 757-6000",
    }
    sean = {
        "Id": "003000000000002AAA",
        "FirstName": "Sean",
        "LastName": "Forbes",
        "Name": "Sean Forbes",
        "Title": "CFO",
        "Email": "sean@edge.com",
        "Phone": "(512) 757-6000",
    }

    res, exp = RapidIdentityMatcher.evaluate_detailed(rose, sean, describe_meta=LEAD_DESCRIBE)
    assert res.classification == MatchClassification.NOT_DUPLICATE
    assert res.confidence_score < 45
    assert len(exp["conflictingFields"]) >= 2


def test_email_tiers_and_public_domain_guard():
    # Different local parts on gmail.com MUST NOT match on domain and must NOT form a block
    g1 = {"Id": "00Q001", "Email": "alice.smith@gmail.com"}
    g2 = {"Id": "00Q002", "Email": "bob.jones@gmail.com"}
    res_pub, exp_pub = RapidIdentityMatcher.evaluate_detailed(g1, g2)
    assert res_pub.classification == MatchClassification.NOT_DUPLICATE
    assert res_pub.confidence_score == 0
    assert CandidateBlockingEngine.generate_candidates([g1, g2], BlockingConfig.from_list(["EMAIL", "DOMAIN"]))[0] == []

    # Fuzzy initial+lastname on corporate domain MUST yield positive partial email match
    c1 = {"Id": "00Q003", "FirstName": "David", "LastName": "Miller", "Email": "dmiller@zenithcloud.io", "Phone": "555-012-3456"}
    c2 = {"Id": "00Q004", "FirstName": "Dave", "LastName": "Miller", "Email": "dave.miller@zenithcloud.io", "Phone": "5550123456"}
    res_corp, exp_corp = RapidIdentityMatcher.evaluate_detailed(c1, c2, describe_meta=LEAD_DESCRIBE)
    assert res_corp.is_duplicate_or_review_candidate
    assert res_corp.confidence_score >= 85
    assert "Fuzzy Email Match" in res_corp.matching_signals

    # Exact email with different person names flags conflict and caps score below confirmed/100
    r1 = {"Id": "00Q005", "FirstName": "Ruturaj", "LastName": "Veer", "Name": "Ruturaj Veer", "Email": "vruturaj633@gmail.com"}
    r2 = {"Id": "00Q006", "FirstName": "Rahul", "LastName": "Sharma", "Name": "Rahul Sharma", "Email": "vruturaj633@gmail.com"}
    res_shared, exp_shared = RapidIdentityMatcher.evaluate_detailed(r1, r2, describe_meta=LEAD_DESCRIBE)
    assert res_shared.classification == MatchClassification.REVIEW_REQUIRED
    assert res_shared.confidence_score <= 69
    assert len(exp_shared["conflictingFields"]) >= 1


def test_selected_fields_strictly_control_matching_and_no_100_on_single_field():
    rec_a = {
        "Id": "001A",
        "Name": "Alpha Holdings",
        "Email": "contact@shared.org",
        "Phone": "415-555-1111",
    }
    rec_b = {
        "Id": "001B",
        "Name": "Completely Unrelated",
        "Email": "contact@shared.org",
        "Phone": "999-888-7777",
    }

    # Matching ONLY by Email must find them and must cap < 80 (never 100 from 1 field)
    res_email_only, exp_email = RapidIdentityMatcher.evaluate_detailed(
        rec_a, rec_b, selected_fields=["Email"]
    )
    assert res_email_only.is_duplicate_or_review_candidate is True
    assert 65 <= res_email_only.confidence_score < 80
    assert [c["fieldName"] for c in exp_email["comparedFields"]] == ["Email"]

    # Matching ONLY by Phone must find NO duplicate because phones differ (even though emails match!)
    res_phone_only, exp_phone = RapidIdentityMatcher.evaluate_detailed(
        rec_a, rec_b, selected_fields=["Phone"]
    )
    assert res_phone_only.classification == MatchClassification.NOT_DUPLICATE
    assert [c["fieldName"] for c in exp_phone["comparedFields"]] == ["Phone"]


@pytest.mark.anyio
async def test_scan_and_eligible_fields_api_single_source_of_truth():
    orig_active = oauth_token_storage.active_org_id
    test_org = OrgAuthorization("00D_SIMPLIFIED_TEST", "https://simplified-test.my.salesforce.com", "DEVELOPER")
    test_org.is_mock = True
    test_org.set_session_tokens("tok_test", 3600)
    oauth_token_storage.authorized_orgs["00D_SIMPLIFIED_TEST"] = test_org
    oauth_token_storage.set_active_org_id("00D_SIMPLIFIED_TEST")
    salesforce_record_service.describe_cache["00D_SIMPLIFIED_TEST:Lead"] = LEAD_DESCRIBE

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8080") as client:
            rf = await client.get("/api/salesforce/objects/Lead/eligible-fields", headers=_headers())
            assert rf.status_code == 200
            fields_data = rf.json()
            assert any(f["name"] == "Email" for f in fields_data["fields"])
            assert all(f["name"] not in ("Id", "CreatedDate", "SystemModstamp") for f in fields_data["fields"])

            # Scan default (empty selectedFields = all eligible business fields)
            rs = await client.post(
                "/api/scan",
                json={"sObjectType": "Lead", "selectedFields": [], "forceRefresh": True},
                headers=_headers(),
            )
            assert rs.status_code == 200
            body = rs.json()
            assert body["clustersCount"] == body["duplicateClusterCount"] == len(body["clusters"])
            assert body["qualityIssuesCount"] == body["qualityIssueCount"] == len(body["issues"])
            assert body["clustersCount"] >= 1

            # Scan selecting ONLY Title (no two mock leads match on differing/absent Title -> 0 clusters)
            rs2 = await client.post(
                "/api/scan",
                json={"sObjectType": "Lead", "selectedFields": ["Phone"], "forceRefresh": False},
                headers=_headers(),
            )
            assert rs2.status_code == 200
            b2 = rs2.json()
            assert b2["selectedFieldsUsed"] == ["Phone"]
            assert b2["clustersCount"] == len(b2["clusters"]) >= 1
    finally:
        oauth_token_storage.authorized_orgs.pop("00D_SIMPLIFIED_TEST", None)
        salesforce_record_service.clear_cache(org_id="00D_SIMPLIFIED_TEST")
        oauth_token_storage.set_active_org_id(orig_active or "00Dak000018GKPAEA4")


def test_custom_object_numeric_picklist_date_and_percent_discovery_and_matching():
    custom_desc = {
        "name": "Lubrication_Assessment__c",
        "label": "Lubrication Assessment",
        "custom": True,
        "queryable": True,
        "fields": [
            {"name": "Id", "label": "Record ID", "type": "id", "updateable": False, "createable": False},
            {"name": "Name", "label": "Assessment Number", "type": "string", "autoNumber": True, "updateable": False, "createable": False},
            {"name": "CurrencyIsoCode", "label": "Currency ISO Code", "type": "picklist", "updateable": True, "createable": True},
            {"name": "Lubricant_Suppliers__c", "label": "Lubricant Suppliers", "type": "percent", "custom": True, "updateable": True, "createable": True},
            {"name": "Assessment_Date__c", "label": "Assessment Date", "type": "date", "custom": True, "updateable": True, "createable": True},
            {"name": "Facility_Region__c", "label": "Facility Region", "type": "picklist", "custom": True, "updateable": True, "createable": True},
            {"name": "Units_Count__c", "label": "Units Count", "type": "double", "custom": True, "updateable": True, "createable": True},
            {"name": "Computed_Index__c", "label": "Computed Index", "type": "double", "custom": True, "calculated": True, "updateable": False, "createable": False},
            {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False},
        ],
    }

    fields = get_eligible_field_descriptors(custom_desc)
    names = [f["name"] for f in fields]
    assert set(names) == {
        "CurrencyIsoCode",
        "Lubricant_Suppliers__c",
        "Assessment_Date__c",
        "Facility_Region__c",
        "Units_Count__c",
    }
    assert "Name" not in names
    assert "Computed_Index__c" not in names
    assert "CreatedDate" not in names

    soql_fields = salesforce_record_service._select_soql_fields_from_describe("Lubrication_Assessment__c", custom_desc)
    for expected in ("Lubricant_Suppliers__c", "Assessment_Date__c", "Facility_Region__c", "Units_Count__c"):
        assert expected in soql_fields

    r1 = {
        "Id": "a05000000000001AAA",
        "Name": "LA-0001",
        "Lubricant_Suppliers__c": 85.0,
        "Assessment_Date__c": "2026-10-01",
        "Facility_Region__c": "EMEA",
        "Units_Count__c": 12,
    }
    r2 = {
        "Id": "a05000000000002AAA",
        "Name": "LA-0002",
        "Lubricant_Suppliers__c": 85,
        "Assessment_Date__c": "2026-10-01",
        "Facility_Region__c": "EMEA",
        "Units_Count__c": 12.0,
    }
    res, exp = RapidIdentityMatcher.evaluate_detailed(
        r1,
        r2,
        describe_meta=custom_desc,
        selected_fields=["Lubricant_Suppliers__c", "Assessment_Date__c", "Facility_Region__c", "Units_Count__c"],
    )
    assert res.is_duplicate_or_review_candidate is True
    assert res.confidence_score >= 85
    assert len(exp["comparedFields"]) == 4

    clusters = DuplicateClusteringEngine.cluster_records(
        [r1, r2],
        "Lubrication_Assessment__c",
        describe_meta=custom_desc,
        selected_fields=["Lubricant_Suppliers__c", "Assessment_Date__c"],
    )
    assert len(clusters) == 1

