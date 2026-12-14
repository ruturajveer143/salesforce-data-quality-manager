from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest
from app.api.duplicates import SCAN_CLUSTERS_CACHE
from app.core.config import settings
from app.core.security import session_manager
from app.main import app
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.field_eligibility import (
    get_eligible_matching_fields_from_describe,
    is_matching_eligible_field,
    is_survivorship_eligible_field,
)
from app.matching.rapid_matcher import MatchClassification, RapidIdentityMatcher
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.record_service import (
    SalesforceLiveRecordService,
    evaluate_object_capabilities,
    salesforce_record_service,
)
from app.salesforce.soap_merge import salesforce_soap_merge_client
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage


def _headers():
    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


def test_system_auto_number_and_calculated_fields_never_contribute_to_score():
    describe_custom = {
        "name": "Audit_Log_Entry__c",
        "custom": True,
        "queryable": True,
        "updateable": True,
        "deletable": True,
        "fields": [
            {"name": "Id", "type": "id", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "Name", "type": "string", "autoNumber": True, "calculated": False, "updateable": False, "createable": False},
            {"name": "CreatedDate", "type": "datetime", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "LastModifiedDate", "type": "datetime", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "SystemModstamp", "type": "datetime", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "CreatedById", "type": "reference", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "LastModifiedById", "type": "reference", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "IsDeleted", "type": "boolean", "autoNumber": False, "calculated": False, "updateable": False, "createable": False},
            {"name": "Score_Formula__c", "type": "string", "autoNumber": False, "calculated": True, "updateable": False, "createable": False},
        ],
    }

    # Verify eligibility helpers reject ALL of those fields
    for fname in (
        "Id", "Name", "CreatedDate", "LastModifiedDate", "SystemModstamp",
        "CreatedById", "LastModifiedById", "IsDeleted", "Score_Formula__c",
    ):
        meta = next(f for f in describe_custom["fields"] if f["name"] == fname)
        assert is_matching_eligible_field(fname, meta) is False, f"{fname} leaked into matching"
        assert is_survivorship_eligible_field(fname, meta) is False, f"{fname} leaked into survivorship"

    assert get_eligible_matching_fields_from_describe(describe_custom) == []

    # Two distinct records sharing identical timestamps, CreatedById, formula string, and similar 18-char IDs / Auto-Numbers
    r1 = {
        "Id": "a01ak000000001AAA",
        "Name": "AUD-00001",
        "CreatedDate": "2026-12-01T10:00:00.000Z",
        "LastModifiedDate": "2026-12-01T10:00:00.000Z",
        "SystemModstamp": "2026-12-01T10:00:00.000Z",
        "CreatedById": "005ak000001XYZAA0",
        "LastModifiedById": "005ak000001XYZAA0",
        "IsDeleted": False,
        "Score_Formula__c": "IDENTICAL_FORMULA_TAG",
    }
    r2 = {
        "Id": "a01ak000000001AAB",
        "Name": "AUD-00002",
        "CreatedDate": "2026-12-01T10:00:00.000Z",
        "LastModifiedDate": "2026-12-01T10:00:00.000Z",
        "SystemModstamp": "2026-12-01T10:00:00.000Z",
        "CreatedById": "005ak000001XYZAA0",
        "LastModifiedById": "005ak000001XYZAA0",
        "IsDeleted": False,
        "Score_Formula__c": "IDENTICAL_FORMULA_TAG",
    }

    match = RapidIdentityMatcher.evaluate(r1, r2, describe_meta=describe_custom)
    assert match.confidence_score == 0
    assert match.classification == MatchClassification.NOT_DUPLICATE
    assert match.matching_signals == []

    # Even without describe metadata, Id and system fields must NEVER match two blank/system-only records
    r_sys_a = {"Id": "001ak000000100AAA", "CreatedDate": "2026-12-01T10:00:00Z", "LastModifiedDate": "2026-12-01T10:00:00Z"}
    r_sys_b = {"Id": "001ak000000100AAB", "CreatedDate": "2026-12-01T10:00:00Z", "LastModifiedDate": "2026-12-01T10:00:00Z"}
    sys_match = RapidIdentityMatcher.evaluate(r_sys_a, r_sys_b)
    assert sys_match.confidence_score == 0
    assert sys_match.classification == MatchClassification.NOT_DUPLICATE
    assert DuplicateClusteringEngine.cluster_records([r_sys_a, r_sys_b], "Custom_Empty__c") == []


def test_survivorship_excludes_read_only_calculated_and_system_fields():
    describe_pm = {
        "name": "Project_Milestone__c",
        "custom": True,
        "fields": [
            {"name": "Id", "type": "id", "updateable": False, "createable": False},
            {"name": "Milestone_Code__c", "type": "string", "autoNumber": True, "calculated": False, "updateable": False, "createable": False},
            {"name": "Computed_Health__c", "type": "string", "autoNumber": False, "calculated": True, "updateable": False, "createable": False},
            {"name": "ReadOnly_External__c", "type": "string", "autoNumber": False, "calculated": False, "updateable": False, "createable": True},
            {"name": "Title__c", "type": "string", "autoNumber": False, "calculated": False, "updateable": True, "createable": True},
            {"name": "Owner_Email__c", "type": "email", "autoNumber": False, "calculated": False, "updateable": True, "createable": True},
            {"name": "Contact_Phone__c", "type": "phone", "autoNumber": False, "calculated": False, "updateable": True, "createable": True},
            {"name": "CreatedDate", "type": "datetime", "updateable": False, "createable": False},
        ],
    }

    records = [
        {
            "Id": "a02000000000001AAA",
            "Milestone_Code__c": "PM-001",
            "Computed_Health__c": "GREEN",
            "ReadOnly_External__c": "EXT-1",
            "Title__c": "Phase 1 Rollout",
            "Owner_Email__c": "",
            "Contact_Phone__c": "415-555-0100",
            "CreatedDate": "2026-01-01T00:00:00Z",
        },
        {
            "Id": "a02000000000002AAA",
            "Milestone_Code__c": "PM-002",
            "Computed_Health__c": "YELLOW",
            "ReadOnly_External__c": "EXT-2",
            "Title__c": "Phase 1 Rollout",
            "Owner_Email__c": "pm@enterprise.org",
            "Contact_Phone__c": "(415) 555-0100",
            "CreatedDate": "2026-01-02T00:00:00Z",
        },
    ]

    # Wave 2 (D-2): Milestone_Code__c is an autoNumber identifier and the two records carry
    # different values (PM-001 vs PM-002), so they can never be the same record. The pair must
    # NOT cluster as a confirmed duplicate even though every business field agrees.
    clusters = DuplicateClusteringEngine.cluster_records(records, "Project_Milestone__c", describe_meta=describe_pm)
    assert clusters == []

    # Business fields on a custom object still match accurately when the identifiers agree.
    same_identifier_records = [
        {**records[0], "Milestone_Code__c": "PM-001"},
        {**records[1], "Milestone_Code__c": "PM-001"},
    ]
    clusters = DuplicateClusteringEngine.cluster_records(
        same_identifier_records, "Project_Milestone__c", describe_meta=describe_pm
    )
    assert len(clusters) == 1
    assert clusters[0]["confidenceScore"] >= 85

    plan = FieldSurvivorshipEngine.build_survivorship_plan(
        records,
        master_id="a02000000000001AAA",
        describe_meta=describe_pm,
    )
    surviving = plan["survivingFields"]
    for excluded in ("Id", "Milestone_Code__c", "Computed_Health__c", "ReadOnly_External__c", "CreatedDate"):
        assert excluded not in surviving
    assert surviving["Title__c"] == "Phase 1 Rollout"
    assert surviving["Owner_Email__c"] == "pm@enterprise.org"


def test_capability_classification_standard_custom_managed_and_unsupported():
    caps_acct = evaluate_object_capabilities({
        "name": "Account", "label": "Account", "custom": False,
        "queryable": True, "retrieveable": True, "createable": True,
        "updateable": True, "deletable": True, "mergeable": True,
    })
    assert caps_acct["mergeStrategy"] == "NATIVE_SOAP"
    assert caps_acct["duplicateDetectionSupported"] is True
    assert caps_acct["mergeSupported"] is True

    caps_managed = evaluate_object_capabilities({
        "name": "FSL__Polygon__c", "label": "Map Polygon", "custom": True,
        "queryable": True, "retrieveable": True, "createable": True,
        "updateable": True, "deletable": True, "mergeable": False,
    })
    assert caps_managed["managed"] is True
    assert caps_managed["namespacePrefix"] == "FSL"
    assert caps_managed["mergeStrategy"] == "CUSTOM_CONSOLIDATION"
    assert caps_managed["duplicateDetectionSupported"] is True
    assert caps_managed["mergeSupported"] is True

    caps_mdt = evaluate_object_capabilities({
        "name": "FSL__O2_Settings__mdt", "label": "O2 Settings", "custom": True,
        "queryable": True, "retrieveable": True, "createable": False,
        "updateable": False, "deletable": False, "mergeable": False,
    })
    assert caps_mdt["queryable"] is True
    assert caps_mdt["duplicateDetectionSupported"] is False
    assert caps_mdt["mergeSupported"] is False
    assert caps_mdt["mergeStrategy"] == "UNSUPPORTED"
    assert "Custom Metadata" in (caps_mdt["unsupportedReason"] or "")

    caps_evt = evaluate_object_capabilities({
        "name": "FSL__Bundle_Event__e", "label": "Bundle Event", "custom": True,
        "queryable": False, "retrieveable": False, "createable": True,
        "updateable": False, "deletable": False, "mergeable": False,
    })
    assert caps_evt["queryable"] is False
    assert caps_evt["mergeSupported"] is False
    assert "Platform Event" in (caps_evt["unsupportedReason"] or "")


@pytest.mark.anyio
async def test_dynamic_cross_org_discovery_and_strict_metadata_isolation():
    orig_active = oauth_token_storage.active_org_id
    org_a = OrgAuthorization("00D_CROSS_ORG_A", "https://org-a.sandbox.my.salesforce.com", "SANDBOX")
    org_a.org_name = "Org Schema A"
    org_a.set_session_tokens("tok_a", 7200)
    org_a.is_mock = False

    org_b = OrgAuthorization("00D_CROSS_ORG_B", "https://org-b.sandbox.my.salesforce.com", "SANDBOX")
    org_b.org_name = "Org Schema B"
    org_b.set_session_tokens("tok_b", 7200)
    org_b.is_mock = False

    oauth_token_storage.authorized_orgs["00D_CROSS_ORG_A"] = org_a
    oauth_token_storage.authorized_orgs["00D_CROSS_ORG_B"] = org_b

    sobjects_a = {
        "sobjects": [
            {"name": "Account", "label": "Account", "custom": False, "queryable": True, "retrieveable": True, "updateable": True, "deletable": True, "mergeable": True},
            {"name": "Project_Milestone__c", "label": "Project Milestone", "custom": True, "queryable": True, "retrieveable": True, "updateable": True, "deletable": True, "mergeable": False},
        ]
    }
    sobjects_b = {
        "sobjects": [
            {"name": "Account", "label": "Account", "custom": False, "queryable": True, "retrieveable": True, "updateable": True, "deletable": True, "mergeable": True},
            {"name": "Bundle_Product__c", "label": "Bundle Product", "custom": True, "queryable": True, "retrieveable": True, "updateable": True, "deletable": True, "mergeable": False},
            {"name": "FSL__O2_Settings__mdt", "label": "O2 Settings", "custom": True, "queryable": True, "retrieveable": True, "updateable": False, "deletable": False, "mergeable": False},
        ]
    }

    async def fake_http_get(self, url, headers=None):
        auth_hdr = (headers or {}).get("Authorization", "")
        if url.endswith("/sobjects/"):
            payload = sobjects_a if "tok_a" in auth_hdr else sobjects_b
            return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": "not found"})

    try:
        with patch.object(httpx.AsyncClient, "get", new=fake_http_get):
            oauth_token_storage.set_active_org_id("00D_CROSS_ORG_A")
            salesforce_record_service.clear_cache(org_id="00D_CROSS_ORG_A")
            objs_a = await salesforce_record_service.list_global_objects(refresh=True)
            names_a = {o["name"] for o in objs_a}
            assert "Project_Milestone__c" in names_a
            assert "Bundle_Product__c" not in names_a

            # Switch to Org B -> Org B must NEVER inherit Org A's objects
            oauth_token_storage.set_active_org_id("00D_CROSS_ORG_B")
            salesforce_record_service.clear_cache(org_id="00D_CROSS_ORG_B")
            objs_b = await salesforce_record_service.list_global_objects(refresh=True)
            names_b = {o["name"] for o in objs_b}
            assert "Bundle_Product__c" in names_b
            assert "FSL__O2_Settings__mdt" in names_b
            assert "Project_Milestone__c" not in names_b
    finally:
        oauth_token_storage.authorized_orgs.pop("00D_CROSS_ORG_A", None)
        oauth_token_storage.authorized_orgs.pop("00D_CROSS_ORG_B", None)
        salesforce_record_service.clear_cache(org_id="00D_CROSS_ORG_A")
        salesforce_record_service.clear_cache(org_id="00D_CROSS_ORG_B")
        oauth_token_storage.set_active_org_id(orig_active or "00D000000000001AAA")


@pytest.mark.anyio
async def test_custom_object_consolidation_reparents_children_and_filters_readonly_fields():
    orig_active = oauth_token_storage.active_org_id
    sandbox_org = OrgAuthorization("00D_SANDBOX_CUST", "https://cust-test.sandbox.my.salesforce.com", "SANDBOX")
    sandbox_org.org_name = "Sandbox Custom Merge Org"
    sandbox_org.set_session_tokens("tok_cust", 7200)
    sandbox_org.is_mock = False

    oauth_token_storage.authorized_orgs["00D_SANDBOX_CUST"] = sandbox_org
    oauth_token_storage.set_active_org_id("00D_SANDBOX_CUST")

    describe_pm = {
        "name": "Project_Milestone__c",
        "label": "Project Milestone",
        "custom": True,
        "queryable": True,
        "retrieveable": True,
        "updateable": True,
        "deletable": True,
        "mergeable": False,
        "childRelationships": [
            {"childSObject": "Milestone_Task__c", "field": "Milestone__c", "relationshipName": "Milestone_Tasks__r", "deprecatedAndHidden": False},
        ],
        "fields": [
            {"name": "Id", "type": "id", "updateable": False, "createable": False},
            {"name": "Name", "type": "string", "updateable": True, "createable": True},
            {"name": "Contact_Email__c", "type": "email", "updateable": True, "createable": True},
            {"name": "Computed_Status__c", "type": "string", "calculated": True, "updateable": False, "createable": False},
        ],
    }

    patch_calls = []
    delete_calls = []

    async def fake_get(self, url, headers=None):
        if "Milestone_Task__c" in url:
            return httpx.Response(200, json={"totalSize": 1, "records": [{"Id": "a03000000000099AAA"}]})
        return httpx.Response(200, json={"totalSize": 0, "records": []})

    async def fake_patch(self, url, json=None, headers=None):
        patch_calls.append((url, json))
        return httpx.Response(204)

    async def fake_delete(self, url, headers=None):
        delete_calls.append(url)
        return httpx.Response(204)

    # Wave 2 (D-2): custom consolidation now requires an operator-configured matching field set.
    from app.matching.matching_config import set_custom_object_matching_fields

    set_custom_object_matching_fields({"Project_Milestone__c": ["Name", "Contact_Email__c"]})

    try:
        salesforce_record_service.describe_cache["00D_SANDBOX_CUST:Project_Milestone__c"] = describe_pm
        with patch.object(httpx.AsyncClient, "get", new=fake_get), \
             patch.object(httpx.AsyncClient, "patch", new=fake_patch), \
             patch.object(httpx.AsyncClient, "delete", new=fake_delete):
            res = await salesforce_soap_merge_client.execute_native_merge(
                s_object_type="Project_Milestone__c",
                master_record_id="a02000000000001AAA",
                secondary_record_ids=["a02000000000002AAA"],
                surviving_fields={
                    "Id": "SHOULD_BE_STRIPPED",
                    "Computed_Status__c": "SHOULD_BE_STRIPPED",
                    "Contact_Email__c": "lead@milestone.org",
                },
            )
        assert res["status"] == "SUCCESS"
        assert res["operationType"] == "CUSTOM_OBJECT_CONSOLIDATION"
        assert res["reparentedChildCount"] == 1
        assert res["mergedRecordIds"] == ["a02000000000002AAA"]

        # Master PATCH included ONLY updateable business field, never Id or Computed_Status__c
        master_patch = next(body for url, body in patch_calls if "Project_Milestone__c/a02000000000001AAA" in url)
        assert master_patch == {"Contact_Email__c": "lead@milestone.org"}

        # Child lookup PATCH reparented child record to master
        child_patch = next(body for url, body in patch_calls if "Milestone_Task__c/a03000000000099AAA" in url)
        assert child_patch == {"Milestone__c": "a02000000000001AAA"}

        # Secondary record soft-deleted via REST DELETE
        assert any("Project_Milestone__c/a02000000000002AAA" in u for u in delete_calls)
    finally:
        oauth_token_storage.authorized_orgs.pop("00D_SANDBOX_CUST", None)
        salesforce_record_service.clear_cache(org_id="00D_SANDBOX_CUST")
        oauth_token_storage.set_active_org_id(orig_active or "00D000000000001AAA")


def test_audit_conversion_and_history_fields_excluded():
    from app.matching.field_eligibility import is_system_or_technical_field
    for fname in (
        "Id", "CreatedDate", "LastModifiedDate", "LastActivityDate", "SystemModstamp",
        "CreatedById", "LastModifiedById", "ConvertedAccountId", "OldValue", "NewValue",
        "LastCURequestDate", "IsLocked", "MayEdit",
    ):
        assert is_system_or_technical_field(fname) is True
    assert is_system_or_technical_field("AccountId", {"name": "AccountId", "type": "reference", "updateable": True}) is False
    assert is_system_or_technical_field("ParentId", {"name": "ParentId", "type": "reference", "updateable": True}) is False


@pytest.mark.anyio
async def test_resolve_lookup_names_batches_soql_and_uses_nested_and_cache():
    orig_active = oauth_token_storage.active_org_id
    test_org = OrgAuthorization("00D_LOOKUP_TEST", "https://lookup-test.sandbox.my.salesforce.com", "SANDBOX")
    test_org.org_name = "Lookup Test Org"
    test_org.set_session_tokens("tok_lookup", 7200)
    test_org.is_mock = False
    oauth_token_storage.authorized_orgs["00D_LOOKUP_TEST"] = test_org
    oauth_token_storage.set_active_org_id("00D_LOOKUP_TEST")

    contact_desc = {
        "name": "Contact",
        "fields": [
            {"name": "Id", "type": "id", "updateable": False, "createable": False},
            {"name": "AccountId", "type": "reference", "relationshipName": "Account", "referenceTo": ["Account"], "updateable": True, "createable": True},
            {"name": "ReportsToId", "type": "reference", "relationshipName": "ReportsTo", "referenceTo": ["Contact"], "updateable": True, "createable": True},
            {"name": "CreatedById", "type": "reference", "relationshipName": "CreatedBy", "referenceTo": ["User"], "updateable": False, "createable": False},
        ],
    }
    acct_desc = {
        "name": "Account",
        "fields": [
            {"name": "Id", "type": "id", "nameField": False},
            {"name": "Name", "type": "string", "nameField": True},
        ],
    }
    soql_queries = []

    async def fake_get(self, url, headers=None):
        soql_queries.append(url)
        if "FROM+Account+" in url or "FROM%20Account%20" in url:
            return httpx.Response(200, json={"records": [{"Id": "001000000000001AAA", "Name": "Acme Parent Corp"}]})
        return httpx.Response(200, json={"records": []})

    try:
        salesforce_record_service.describe_cache["00D_LOOKUP_TEST:Contact"] = contact_desc
        salesforce_record_service.describe_cache["00D_LOOKUP_TEST:Account"] = acct_desc
        records = [
            {
                "Id": "003000000000010AAA",
                "AccountId": "001000000000001AAA",
                "ReportsToId": "003000000000020AAA",
                "ReportsTo": {"Name": "Jane Manager"},
                "CreatedById": "005000000000099AAA",
            }
        ]
        with patch.object(httpx.AsyncClient, "get", new=fake_get):
            names = await salesforce_record_service.resolve_lookup_names("Contact", records, desc=contact_desc)
        assert names.get("001000000000001AAA") == "Acme Parent Corp"
        assert names.get("003000000000020AAA") == "Jane Manager"
        # System CreatedById is never queried or resolved
        assert "005000000000099AAA" not in names
        assert len(soql_queries) == 1
    finally:
        oauth_token_storage.authorized_orgs.pop("00D_LOOKUP_TEST", None)
        salesforce_record_service.clear_cache(org_id="00D_LOOKUP_TEST")
        oauth_token_storage.set_active_org_id(orig_active or "00D000000000001AAA")


def test_dynamic_pair_completeness_excludes_system_calculated_and_uses_describe_schema():
    from app.matching.survivorship import FieldSurvivorshipEngine

    describe = {
        "name": "Arbitrary_Object__c",
        "fields": [
            {"name": "Id", "type": "id", "updateable": False, "createable": False},
            {"name": "CreatedDate", "type": "datetime", "updateable": False, "createable": False},
            {"name": "LastActivityDate", "type": "date", "updateable": False, "createable": False},
            {"name": "SystemModstamp", "type": "datetime", "updateable": False, "createable": False},
            {"name": "Seq__c", "type": "string", "autoNumber": True, "updateable": False, "createable": False},
            {"name": "Calc_Score__c", "type": "double", "calculated": True, "updateable": False, "createable": False},
            {"name": "ReadOnly_Flag__c", "type": "string", "updateable": False, "createable": False},
            {"name": "Custom_Code__c", "type": "string", "updateable": True, "createable": True},
            {"name": "Region__c", "type": "picklist", "updateable": True, "createable": True},
            {"name": "Tier__c", "type": "string", "updateable": True, "createable": True},
            {"name": "Notes__c", "type": "textarea", "updateable": True, "createable": True},
            {"name": "Active_Flag__c", "type": "boolean", "updateable": True, "createable": True},
        ],
    }
    master = {
        "Id": "a01000000000001AAA",
        "CreatedDate": "2026-01-01T00:00:00Z",
        "LastActivityDate": "2026-01-02",
        "SystemModstamp": "2026-01-03T00:00:00Z",
        "Seq__c": "SEQ-01",
        "Calc_Score__c": 99,
        "ReadOnly_Flag__c": "LOCKED",
        "Custom_Code__c": "C-100",
        "Region__c": "EMEA",
        "Tier__c": None,
        "Notes__c": "",
        "Active_Flag__c": False,
    }
    dup = {
        "Id": "a01000000000002AAA",
        "CreatedDate": "2026-01-01T00:00:00Z",
        "Seq__c": "SEQ-02",
        "Calc_Score__c": 50,
        "Custom_Code__c": "C-100",
        "Region__c": "APAC",
        "Tier__c": "Gold",
        "Notes__c": "-",
        "Active_Flag__c": False,
    }
    res = FieldSurvivorshipEngine.analyze_pair_completeness(master, dup, describe_meta=describe)
    assert res["totalEligibleFields"] == 5
    assert set(res["eligibleFields"]) == {"Custom_Code__c", "Region__c", "Tier__c", "Notes__c", "Active_Flag__c"}
    # Master: Custom_Code__c, Region__c, Active_Flag__c populated (3/5 = 60%, missing 2)
    assert res["master"]["populatedFields"] == 3
    assert res["master"]["missingFields"] == 2
    assert res["master"]["completenessPct"] == 60
    # Duplicate: Custom_Code__c, Region__c, Tier__c, Active_Flag__c populated (4/5 = 80%, missing 1)
    assert res["duplicate"]["populatedFields"] == 4
    assert res["duplicate"]["missingFields"] == 1
    assert res["duplicate"]["completenessPct"] == 80
    # Comparison breakdown: Matching=2 (Custom_Code__c, Active_Flag__c), Conflicting=1 (Region__c), OnlyOne=1 (Tier__c), EmptyBoth=1 (Notes__c)
    assert res["matching"] == 2
    assert res["conflicting"] == 1
    assert res["populatedInOnlyOne"] == 1
    assert res["emptyInBoth"] == 1
    assert res["differencesCount"] == 2
    assert res["missingDataCount"] == 2


@pytest.mark.anyio
async def test_match_explain_reconciles_score_and_excludes_system_fields():
    from app.api.duplicates import explain_duplicate_match
    from starlette.requests import Request
    import json

    describe = {
        "name": "Account",
        "fields": [
            {"name": "Id", "label": "Account ID", "type": "id", "updateable": False, "createable": False},
            {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False},
            {"name": "SystemModstamp", "label": "System Modstamp", "type": "datetime", "updateable": False, "createable": False},
            {"name": "Name", "label": "Account Name", "type": "string", "updateable": True, "createable": True},
            {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True},
            {"name": "Website", "label": "Website", "type": "url", "updateable": True, "createable": True},
            {"name": "Industry", "label": "Industry", "type": "picklist", "updateable": True, "createable": True},
        ],
    }
    r1 = {
        "Id": "001000000000001AAA",
        "CreatedDate": "2026-01-01T00:00:00Z",
        "SystemModstamp": "2026-01-01T00:00:00Z",
        "Name": "Global Robotics Inc",
        "Phone": "(415) 555-0199",
        "Website": "https://globalrobotics.com",
        "Industry": "Manufacturing",
    }
    r2 = {
        "Id": "001000000000001AAA",
        "CreatedDate": "2026-01-01T00:00:00Z",
        "SystemModstamp": "2026-01-01T00:00:00Z",
        "Name": "Global Robotics LLC",
        "Phone": "415-555-0199",
        "Website": "www.globalrobotics.com",
        "Industry": "Manufacturing",
    }
    res, exp = RapidIdentityMatcher.evaluate_detailed(r1, r2, describe_meta=describe)

    # Exact score reconciliation: positive(50 + 45 + 20 = 115) - penalty(25 legal suffix) = 90 -> 90/100
    comp = exp["comparedFields"]
    pos_sum = sum(f["positiveContribution"] for f in comp)
    pen_sum = sum(f["negativePenalty"] for f in comp)
    calc = exp["scoreCalculation"]
    assert pos_sum == calc["positiveTotal"] == 115
    assert pen_sum == calc["penaltyTotal"] == 25
    assert calc["rawScore"] == 90
    assert calc["finalScore"] == res.confidence_score == 90
    assert exp["isCalibratedProbability"] is False

    # System fields must NEVER appear in comparedFields or matchingSignals or negativeEvidence
    compared_names = {f["fieldName"].lower() for f in comp}
    assert compared_names.isdisjoint({"id", "createddate", "systemmodstamp"})
    neg_names = {n["fieldName"].lower() for n in exp["negativeEvidence"]}
    assert neg_names.isdisjoint({"id", "createddate", "systemmodstamp"})
    assert any("suffix" in n["reason"].lower() and n["penaltyPoints"] == 25 for n in exp["negativeEvidence"])
    ignored_map = {ig["fieldName"]: ig for ig in exp["ignoredFields"]}
    assert "Industry" in ignored_map

    # Verify /api/duplicates/explain returns exact reconciled payload in an isolated org context
    orig_active = oauth_token_storage.active_org_id
    explain_org = OrgAuthorization("00D_EXPLAIN_TEST", "https://explain-test.sandbox.my.salesforce.com", "SANDBOX")
    explain_org.org_name = "Explain Test Org"
    explain_org.set_session_tokens("tok_explain", 7200)
    explain_org.is_mock = False
    oauth_token_storage.authorized_orgs["00D_EXPLAIN_TEST"] = explain_org
    oauth_token_storage.set_active_org_id("00D_EXPLAIN_TEST")
    try:
        salesforce_record_service.describe_cache["00D_EXPLAIN_TEST:Account"] = describe
        payload_bytes = json.dumps({"sObjectType": "Account", "masterRecord": r1, "secondaryRecord": r2}).encode("utf-8")

        async def receive():
            return {"type": "http.request", "body": payload_bytes, "more_body": False}

        req = Request({"type": "http", "method": "POST", "path": "/api/duplicates/explain", "headers": []}, receive=receive)
        api_res = await explain_duplicate_match(req)
        assert api_res["backendConfidenceScore"] == api_res["scoreCalculation"]["finalScore"] == 90
        assert api_res["isCalibratedProbability"] is False
    finally:
        oauth_token_storage.authorized_orgs.pop("00D_EXPLAIN_TEST", None)
        salesforce_record_service.clear_cache(org_id="00D_EXPLAIN_TEST")
        oauth_token_storage.set_active_org_id(orig_active or "00D000000000001AAA")
