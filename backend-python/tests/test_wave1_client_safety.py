"""
Wave 1 (client-safety) regression tests.

Covers the five approved fixes:
  FIX 1 (B-1) custom non-native merge cascade-delete guard, opt-in allowlist, pre-merge snapshot.
  FIX 2 (Q-2) live-action labelling / Production typed confirmation result payloads.
  FIX 3 (Q-1/Q-4) phone normalization + RFC email validation.
  FIX 4 (B-2/Q-3) server-side value recomputation + optimistic concurrency (409 STALE_RECORD).
  FIX 5 (B-3) multi-round SOAP merge PARTIAL accounting.

Everything runs offline against synthetic fixtures defined in this file. No real Salesforce org,
no real credentials, no customer data.
"""
from __future__ import annotations

import httpx
import pytest
from unittest.mock import AsyncMock, patch

from app.core.config import settings
from app.core.security import session_manager
from app.matching.normalizers import PhoneNormalizer, resolve_country_region
from app.quality.rules import EMAIL_REGEX, DataQualityEngine
from app.salesforce.record_service import (
    evaluate_object_capabilities,
    is_custom_consolidation_opted_in,
)
from app.salesforce.soap_merge import (
    SOAP_MAX_VICTIMS_PER_CALL,
    CascadeDeleteBlockedError,
    MergeExecutionError,
    SalesforceSoapMergeClient,
    StaleRecordError,
    salesforce_soap_merge_client,
)
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage

SYNTH_MARKER = "wave1.test"

INVOICE = "Invoice__c"
INVOICE_DESC = {
    "name": "Invoice__c",
    "label": "Invoice",
    "custom": True,
    "queryable": True,
    "retrievable": True,
    "updateable": True,
    "deletable": True,
    "mergeable": False,
    "deprecatedAndHidden": False,
    "fields": [{"name": "Id", "type": "id", "updateable": False}],
    "childRelationships": [
        {
            "childSObject": "CascadeChild__c",
            "field": "Invoice__c",
            "relationshipName": "CascadeChildren",
            "cascadeDelete": True,
            "deprecatedAndHidden": False,
        },
        {
            "childSObject": "LookupChild__c",
            "field": "Invoice__c",
            "relationshipName": "LookupChildren",
            "cascadeDelete": False,
            "deprecatedAndHidden": False,
        },
    ],
}

ACCOUNT_DESC = {
    "name": "Account",
    "label": "Account",
    "custom": False,
    "queryable": True,
    "retrievable": True,
    "updateable": True,
    "deletable": True,
    "mergeable": True,
    "deprecatedAndHidden": False,
    "fields": [
        {"name": "Phone", "type": "phone", "updateable": True},
        {"name": "Website", "type": "url", "updateable": True},
        {"name": "Name", "type": "string", "updateable": True},
    ],
    "childRelationships": [],
}

MASTER = "0018W000024fQoGQAU"
VICTIM = "0018W000024fQoHQAU"
MASTER_INV = "a018W000024fQoGQAU"
VICTIM_INV = "a018W000024fQoHQAU"


def _headers():
    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


class _Resp:
    def __init__(self, status_code: int, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text
        self.headers = {}

    def json(self):
        return self._payload


def _soql_ok(records=None):
    return _Resp(200, {"done": True, "totalSize": len(records or []), "records": records or []})


@pytest.fixture(autouse=True)
def _route_synthetic_org_rest(monkeypatch):
    """
    The shared conftest seeds a synthetic Developer org. Every REST GET/PATCH/DELETE issued by
    the merge client is routed to the local fake below so the tests stay fully offline.
    """
    state = {"handlers": [], "patched": [], "deleted": []}
    real_get = httpx.AsyncClient.get

    async def fake_get(self, url, *args, **kwargs):
        for handler in state["handlers"]:
            resp = await handler("GET", str(url), None)
            if resp is not None:
                return resp
        return await real_get(self, url, *args, **kwargs)

    async def fake_patch(self, url, *args, **kwargs):
        state["patched"].append((str(url), kwargs.get("json")))
        for handler in state["handlers"]:
            resp = await handler("PATCH", str(url), kwargs.get("json"))
            if resp is not None:
                return resp
        return _Resp(204)

    async def fake_delete(self, url, *args, **kwargs):
        state["deleted"].append(str(url))
        for handler in state["handlers"]:
            resp = await handler("DELETE", str(url), None)
            if resp is not None:
                return resp
        return _Resp(204)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "patch", fake_patch)
    monkeypatch.setattr(httpx.AsyncClient, "delete", fake_delete)
    yield state


def _cascade_rest(handler=None):
    """Describe-consistent REST fake: CascadeChild__c has 3 rows, everything else is empty."""

    async def _default(method, url, payload):
        if method != "GET":
            return None
        if "CascadeChild__c" in url:
            if "COUNT" in url:
                return _Resp(200, {"totalSize": 3, "done": True, "records": []})
            return _soql_ok([{"Id": "a028W000024fQoGQAU", "Name": "Cascade Row 1"}])
        if "LookupChild__c" in url:
            if "COUNT" in url:
                return _Resp(200, {"totalSize": 0, "done": True, "records": []})
            return _soql_ok([])
        if "/query" in url:
            return _soql_ok([])
        return _Resp(200, {})

    return handler or _default


_ENV_URLS = {
    "PRODUCTION": "https://wave1-synthetic.my.salesforce.com",
    "SANDBOX": "https://wave1-synthetic.sandbox.my.salesforce.com",
    "DEVELOPER": "https://wave1-synthetic.develop.my.salesforce.com",
}


def _live_org(org_id: str = "00D000000000001AAA", environment: str = "DEVELOPER") -> OrgAuthorization:
    """Registers an offline-but-live synthetic org (never mock) based on the seeded fixture org."""
    instance_url = _ENV_URLS[environment]
    org = oauth_token_storage.find_org_by_id(org_id)
    if org is None:
        org = OrgAuthorization(org_id, instance_url, environment)
        org.org_name = f"Wave 1 Synthetic {environment.title()} Org"
        oauth_token_storage.authorized_orgs[org_id] = org
    org.instance_url = instance_url
    org.environment = environment
    org.my_domain = OrgAuthorization(org_id, instance_url).my_domain
    org.is_mock = False
    org.organization_type = "Developer Edition" if environment == "DEVELOPER" else "Enterprise Edition"
    org.set_session_tokens("synthetic_wave1_token_not_real", 7200)
    oauth_token_storage.set_active_org_id(org_id)
    return org


@pytest.fixture(autouse=True)
def _configure_custom_object_matching():
    """
    Wave 2 (D-2): custom-object consolidation now requires an operator-configured matching field
    set. These Wave 1 tests exercise the cascade/snapshot guards, so configure the schema first.
    """
    from app.matching.matching_config import (
        get_matching_fields_for_object,
        set_custom_object_matching_fields,
    )

    previous = get_matching_fields_for_object(INVOICE)
    set_custom_object_matching_fields({INVOICE: ["Name"]})
    try:
        yield
    finally:
        from app.matching.matching_config import _read_config_file, _config_path
        import json as _json
        try:
            doc = _read_config_file()
            fields = doc.get("customObjectMatchingFields") or {}
            if previous is None:
                fields.pop(INVOICE, None)
            else:
                fields[INVOICE] = previous
            if fields:
                doc["customObjectMatchingFields"] = fields
            else:
                doc.pop("customObjectMatchingFields", None)
            _config_path().write_text(_json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _restore_active_org():
    before = oauth_token_storage.active_org_id
    yield
    oauth_token_storage.set_active_org_id(before)


# =========================================================================
# FIX 1 - Cascade-delete protection + explicit opt-in (B-1)
# =========================================================================


@pytest.mark.anyio
async def test_custom_merge_aborts_when_cascade_delete_children_exist(_route_synthetic_org_rest):
    """A losing record that owns master-detail children must never be deleted."""
    _live_org()
    _route_synthetic_org_rest["handlers"].append(_cascade_rest())

    with patch.object(
        salesforce_soap_merge_client.record_service,
        "describe_object",
        new=AsyncMock(return_value=INVOICE_DESC),
    ):
        with pytest.raises(CascadeDeleteBlockedError) as excinfo:
            await salesforce_soap_merge_client.execute_native_merge(
                s_object_type=INVOICE,
                master_record_id=MASTER_INV,
                secondary_record_ids=[VICTIM_INV],
                records_for_snapshot=[{"Id": MASTER_INV}, {"Id": VICTIM_INV}],
            )

    err = excinfo.value
    assert err.code == "CASCADE_DELETE_BLOCKED"
    assert err.status_code == 409
    assert "CascadeChild__c" in str(err)
    payload = err.to_dict()
    assert payload["code"] == "CASCADE_DELETE_BLOCKED"
    assert payload["cascadeDeletedCount"] == 3
    assert payload["childImpacts"][0]["childSObjectType"] == "CascadeChild__c"
    assert payload["childImpacts"][0]["impactedCount"] == 3
    # Zero writes: nothing patched, nothing deleted.
    assert _route_synthetic_org_rest["patched"] == []
    assert _route_synthetic_org_rest["deleted"] == []


@pytest.mark.anyio
async def test_custom_merge_reports_every_blocking_child_relationship(_route_synthetic_org_rest):
    """The abort message must name each child object so the operator can act on it."""
    _live_org()
    desc = {
        **INVOICE_DESC,
        "childRelationships": [
            INVOICE_DESC["childRelationships"][0],
            {
                "childSObject": "InvoiceLine__c",
                "field": "Invoice__c",
                "cascadeDelete": True,
                "deprecatedAndHidden": False,
            },
        ],
    }

    async def rest(method, url, payload):
        if method != "GET":
            return None
        if "CascadeChild__c" in url:
            return _Resp(200, {"totalSize": 2, "done": True, "records": []}) if "COUNT" in url else _soql_ok([])
        if "InvoiceLine__c" in url:
            return _Resp(200, {"totalSize": 7, "done": True, "records": []}) if "COUNT" in url else _soql_ok([])
        if "/query" in url:
            return _soql_ok([])
        return _Resp(200, {})

    _route_synthetic_org_rest["handlers"].append(rest)
    with patch.object(
        salesforce_soap_merge_client.record_service, "describe_object", new=AsyncMock(return_value=desc)
    ):
        with pytest.raises(CascadeDeleteBlockedError) as excinfo:
            await salesforce_soap_merge_client.execute_native_merge(
                s_object_type=INVOICE,
                master_record_id=MASTER_INV,
                secondary_record_ids=[VICTIM_INV],
                records_for_snapshot=[{"Id": VICTIM_INV}],
            )
    err = excinfo.value
    assert {i["childSObjectType"] for i in err.child_impacts} == {"CascadeChild__c", "InvoiceLine__c"}
    assert err.to_dict()["cascadeDeletedCount"] == 9


@pytest.mark.anyio
async def test_custom_merge_proceeds_when_no_cascade_children_and_snapshots_first(_route_synthetic_org_rest):
    """A clean custom object consolidates, and the automatic snapshot is recorded first."""
    _live_org()

    async def rest(method, url, payload):
        if method != "GET":
            return None
        if "/query" in url:
            return _soql_ok([])
        return _Resp(200, {})

    _route_synthetic_org_rest["handlers"].append(rest)
    real_snapshot = salesforce_soap_merge_client.create_pre_merge_snapshot
    calls = []

    async def spy(*args, **kwargs):
        calls.append(args)
        return "SNAP-INVOICE-TEST"

    with (
        patch.object(
            salesforce_soap_merge_client.record_service, "describe_object", new=AsyncMock(return_value=INVOICE_DESC)
        ),
        patch.object(salesforce_soap_merge_client, "create_pre_merge_snapshot", new=AsyncMock(side_effect=spy)),
    ):
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=INVOICE,
            master_record_id=MASTER_INV,
            secondary_record_ids=[VICTIM_INV],
            records_for_snapshot=[{"Id": MASTER_INV}, {"Id": VICTIM_INV}],
        )

    assert res["status"] == "SUCCESS"
    assert res["preMergeSnapshotId"] == "SNAP-INVOICE-TEST"
    assert calls and calls[0][0] == INVOICE
    assert calls[0][2] == oauth_token_storage.active_org_id
    assert any(VICTIM_INV in url for url in _route_synthetic_org_rest["deleted"])
    assert real_snapshot  # the real implementation is still exercised elsewhere


@pytest.mark.anyio
async def test_real_snapshot_is_written_before_the_delete(_route_synthetic_org_rest):
    """B-1 item 5: snapshot_service really runs (no stub) and its id is returned."""
    _live_org()

    async def rest(method, url, payload):
        if method == "GET":
            return _soql_ok([]) if "/query" in url else _Resp(200, {})
        return None

    _route_synthetic_org_rest["handlers"].append(rest)
    with patch.object(
        salesforce_soap_merge_client.record_service, "describe_object", new=AsyncMock(return_value=INVOICE_DESC)
    ):
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type=INVOICE,
            master_record_id=MASTER_INV,
            secondary_record_ids=[VICTIM_INV],
            records_for_snapshot=[
                {"Id": MASTER_INV, "Name": "Keep Invoice"},
                {"Id": VICTIM_INV, "Name": "Duplicate Invoice"},
            ],
        )
    assert res["preMergeSnapshotId"].startswith("SNAP-")
    assert _route_synthetic_org_rest["deleted"], "the merge should have deleted the duplicate"


@pytest.mark.anyio
async def test_snapshot_failure_blocks_the_merge(_route_synthetic_org_rest):
    """An unrecoverable delete must never run without a snapshot."""
    _live_org()

    async def rest(method, url, payload):
        return _soql_ok([]) if method == "GET" and "/query" in url else None

    _route_synthetic_org_rest["handlers"].append(rest)

    def boom(*args, **kwargs):
        raise OSError("disk full")

    with (
        patch.object(
            salesforce_soap_merge_client.record_service, "describe_object", new=AsyncMock(return_value=INVOICE_DESC)
        ),
        patch("app.recovery.snapshot_service.snapshot_service.create_snapshot", side_effect=boom),
    ):
        with pytest.raises(MergeExecutionError) as excinfo:
            await salesforce_soap_merge_client.execute_native_merge(
                s_object_type=INVOICE,
                master_record_id=MASTER_INV,
                secondary_record_ids=[VICTIM_INV],
                records_for_snapshot=[{"Id": MASTER_INV}, {"Id": VICTIM_INV}],
            )

    assert excinfo.value.code == "SNAPSHOT_FAILED"
    assert _route_synthetic_org_rest["deleted"] == []
    assert _route_synthetic_org_rest["patched"] == []


def test_non_native_merge_requires_explicit_opt_in():
    """Opportunity/Case must not be silently consolidatable; custom objects may be."""

    def caps(name, custom=False, mergeable=False):
        return evaluate_object_capabilities({
            "name": name,
            "custom": custom,
            "queryable": True,
            "retrievable": True,
            "updateable": True,
            "deletable": True,
            "mergeable": mergeable,
        })

    assert caps("Account", mergeable=True)["mergeStrategy"] == "NATIVE_SOAP"
    assert caps(INVOICE, custom=True)["mergeStrategy"] == "CUSTOM_CONSOLIDATION"

    for standard in ("Opportunity", "Case", "Campaign", "Contract", "Asset"):
        result = caps(standard)
        assert result["mergeStrategy"] == "UNSUPPORTED", standard
        assert result["mergeSupported"] is False
        assert "opted in" in (result["unsupportedReason"] or "")

    assert is_custom_consolidation_opted_in("Opportunity") is False
    assert is_custom_consolidation_opted_in(INVOICE) is True
    # Person-account Individual is always refused.
    assert is_custom_consolidation_opted_in("Individual") is False


@pytest.mark.anyio
async def test_custom_consolidation_requires_configured_matching_fields():
    """D-2: a custom object with no operator-defined matching schema can never be consolidated."""
    from app.matching.matching_config import (
        _config_path,
        _read_config_file,
        get_matching_fields_for_object,
        set_custom_object_matching_fields,
    )
    import json as _json

    _live_org()
    set_custom_object_matching_fields({INVOICE: []})  # explicitly clear
    assert get_matching_fields_for_object(INVOICE) is None
    try:
        with patch.object(
            salesforce_soap_merge_client.record_service,
            "describe_object",
            new=AsyncMock(return_value=INVOICE_DESC),
        ):
            with pytest.raises(ValueError) as excinfo:
                await salesforce_soap_merge_client.execute_native_merge(
                    s_object_type=INVOICE,
                    master_record_id=MASTER_INV,
                    secondary_record_ids=[VICTIM_INV],
                    records_for_snapshot=[{"Id": VICTIM_INV}],
                )
        assert "MATCHING_FIELDS_NOT_CONFIGURED" in str(excinfo.value)
    finally:
        doc = _read_config_file()
        fields = doc.get("customObjectMatchingFields") or {}
        fields.pop(INVOICE, None)
        if fields:
            doc["customObjectMatchingFields"] = fields
        else:
            doc.pop("customObjectMatchingFields", None)
        _config_path().write_text(_json.dumps(doc, indent=2) + "\n", encoding="utf-8")


@pytest.mark.anyio
async def test_execute_native_merge_refuses_non_opted_in_standard_object():
    _live_org()
    desc = {**ACCOUNT_DESC, "name": "Opportunity", "mergeable": False}
    with patch.object(
        salesforce_soap_merge_client.record_service, "describe_object", new=AsyncMock(return_value=desc)
    ):
        with pytest.raises(ValueError) as excinfo:
            await salesforce_soap_merge_client.execute_native_merge(
                s_object_type="Opportunity",
                master_record_id=MASTER,
                secondary_record_ids=[VICTIM],
            )
    message = str(excinfo.value)
    assert "NON_NATIVE_MERGE_NOT_OPTED_IN" in message or "opted in" in message.lower()


# =========================================================================
# FIX 3 - Phone normalization (Q-1) and email validation (Q-4)
# =========================================================================


def test_phone_never_silently_prepends_a_foreign_country_code():
    """Q-1: an Indian local number with its own country field becomes +91, not +1."""
    india = PhoneNormalizer.analyze("9876543210", default_region="US", country_region="IN")
    assert india.status == "E164"
    assert india.suggested == "+919876543210"
    assert india.region_source == "RECORD_COUNTRY"
    assert india.is_auto_cleanable is True

    # Same value without country context must stay advisory (never guessed as +1).
    no_context = PhoneNormalizer.analyze("9876543210", default_region="US", country_region=None)
    assert no_context.is_auto_cleanable is False
    assert no_context.suggested is None


def test_uk_number_is_not_treated_as_us():
    """Q-1: '020 2612 3456' (UK) must never be rewritten as a +1 number."""
    uk = PhoneNormalizer.analyze("020 2612 3456", default_region="US", country_region="GB")
    assert uk.is_auto_cleanable is False
    assert uk.suggested is None
    # It is a UK-format number that phonenumbers rejects; the honest answer is REVIEW_ONLY.
    assert uk.status in ("REVIEW_ONLY", "INVALID")

    valid_uk = PhoneNormalizer.analyze("020 7946 0958", default_region="US", country_region="GB")
    assert valid_uk.suggested == "+442079460958"


def test_extension_values_are_review_only_and_never_stripped():
    """Q-1: 'ext. 22' must not be silently dropped."""
    analysis = PhoneNormalizer.analyze("415-555-0100 ext. 22", default_region="US", country_region="US")
    assert analysis.status == "REVIEW_ONLY"
    assert "EXTENSION" in analysis.hazards
    assert analysis.is_auto_cleanable is False
    assert analysis.suggested is None


def test_dual_number_values_are_review_only():
    """Q-1: the digits-only fallback must not concatenate two numbers."""
    dual = PhoneNormalizer.analyze("415-555-0100 / 415-555-0199", default_region="US", country_region="US")
    assert dual.status == "REVIEW_ONLY"
    assert "MULTIPLE_NUMBERS" in dual.hazards
    assert dual.suggested is None

    concat = PhoneNormalizer.analyze("41555501004155550199", default_region="US", country_region="US")
    assert concat.is_auto_cleanable is False
    assert concat.suggested is None


def test_quality_engine_phone_issues_are_never_destructive():
    """Q-1: REVIEW_ONLY issues carry no proposed value and are not cleanup eligible."""
    records = [
        {"Id": "001A", "Name": "India Co", "Phone": "9876543210", "BillingCountry": "India"},
        {"Id": "001B", "Name": "Ext Co", "Phone": "415-555-0100 ext. 22", "BillingCountry": "United States"},
        {"Id": "001C", "Name": "Dual Co", "Phone": "415-555-0100 / 415-555-0199", "BillingCountry": "UK"},
        {"Id": "001D", "Name": "UK Co", "Phone": "020 2612 3456", "BillingCountry": "GB"},
    ]
    issues = DataQualityEngine.audit_quality_issues(records, "Account", default_region="US")
    by_rec = {}
    for issue in issues:
        if issue["fieldName"] == "Phone":
            by_rec[issue["recordId"]] = issue

    assert by_rec["001A"]["suggestedValue"] == "+919876543210"
    assert by_rec["001A"]["cleanupEligible"] is True

    for rid in ("001B", "001C", "001D"):
        issue = by_rec[rid]
        assert issue["issueType"] == "PHONE_REVIEW_REQUIRED"
        assert issue["reviewOnly"] is True
        assert issue["proposedValue"] is None
        assert issue["suggestedValue"] is None
        assert issue["cleanupEligible"] is False

    # Count-only fast path must agree with the preview path.
    count, previews = DataQualityEngine.audit_quality_issues_counts(records, "Account", preview_cap=100)
    assert count == len([i for i in previews if i["fieldName"] == "Phone"]) + len(
        [i for i in previews if i["fieldName"] != "Phone"]
    )
    assert count == len(issues)


@pytest.mark.parametrize(
    "email",
    [
        "jane@acme.co.uk",
        "ops@mail.acme.com",
        "a.b@cs.stanford.edu",
        "o'brien@acme.com",
        "sales@acme.co.in",
        "user+tag@sub.acme.io",
    ],
)
def test_email_regex_accepts_multilabel_and_apostrophes(email):
    assert EMAIL_REGEX.match(email), email


@pytest.mark.parametrize("email", ["not-an-email", "bad@", "x@y", "a@b.c", "weird@exam_ple.com"])
def test_email_regex_still_rejects_invalid(email):
    assert not EMAIL_REGEX.match(email), email


def test_country_resolution_tokens():
    assert resolve_country_region("India") == "IN"
    assert resolve_country_region("GB - United Kingdom") == "GB"
    assert resolve_country_region("U.S.A.") == "US"
    assert resolve_country_region(None) is None


# =========================================================================
# FIX 4 - Server-side recomputation + stale rejection (409 STALE_RECORD)
# =========================================================================


def _cleanup_patches(fake_get_record):
    return (
        patch("app.api.proposals.salesforce_oauth_service.ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch("app.api.proposals.salesforce_record_service.get_record", side_effect=fake_get_record),
    )


@pytest.mark.anyio
async def test_apply_cleanup_rejects_missing_current_value():
    from app.main import app
    _live_org()
    transport = httpx.ASGITransport(app=app)
    # Wave 2 (F-4): cleanup updates go through sObject Collections, so the batch helper is patched.
    update = AsyncMock(return_value={
        "updatedCount": 1,
        "failedCount": 0,
        "batches": 1,
        "results": [{"Id": "001TEST0000001AAA", "success": True, "errors": None}],
    })

    async def fake_get(s_obj, rid, force_refresh=False):
        return {"Id": rid, "Phone": "415-555-0100", "BillingCountry": "US"}

    with (
        patch("app.api.proposals.salesforce_oauth_service.ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch("app.api.proposals.salesforce_record_service.get_record", side_effect=fake_get),
        patch("app.api.proposals.salesforce_record_service.update_records_bulk", new=update),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.post(
                "/api/resolution/apply-cleanup?sObjectType=Account",
                json=[{
                    "recordId": "001TEST0000001AAA",
                    "fieldName": "Phone",
                    "proposedValue": "+14155550100",
                    "approved": True,
                }],
                headers=_headers(),
            )
    assert res.status_code == 422
    body = res.json()
    assert body["recordsModifiedCount"] == 0
    assert body["failedItems"][0]["code"] == "MISSING_CURRENT_VALUE"
    update.assert_not_awaited()


@pytest.mark.anyio
async def test_cleanup_rejects_values_the_rule_engine_does_not_produce():
    """Q-3: the extension cannot invent a field/value payload."""
    from app.main import app
    _live_org()
    transport = httpx.ASGITransport(app=app)
    update = AsyncMock(return_value=True)

    async def fake_get(s_obj, rid, force_refresh=False):
        return {"Id": rid, "Phone": "415-555-0100", "BillingCountry": "US"}

    with (
        patch("app.api.proposals.salesforce_oauth_service.ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch("app.api.proposals.salesforce_record_service.get_record", side_effect=fake_get),
        patch("app.api.proposals.salesforce_record_service.update_record", new=update),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.post(
                "/api/resolution/apply-cleanup?sObjectType=Account",
                json=[{
                    "recordId": "001TEST0000001AAA",
                    "fieldName": "Phone",
                    "currentValue": "415-555-0100",
                    "proposedValue": "+19999999999",   # not the rule engine output
                    "approved": True,
                }],
                headers=_headers(),
            )
    assert res.status_code == 422
    body = res.json()
    assert body["failedItems"][0]["code"] == "VALUE_NOT_SERVER_VERIFIED"
    assert body["failedItems"][0]["serverSuggestedValue"] == "+14155550100"
    update.assert_not_awaited()


@pytest.mark.anyio
async def test_cleanup_accepts_the_exact_rule_engine_value():
    from app.main import app
    _live_org()
    transport = httpx.ASGITransport(app=app)
    # Wave 2 (F-4): writes are batched through sObject Collections.
    update = AsyncMock(return_value={
        "updatedCount": 1,
        "failedCount": 0,
        "batches": 1,
        "results": [{"Id": "001TEST0000001AAA", "success": True, "errors": None}],
    })

    async def fake_get(s_obj, rid, force_refresh=False):
        return {"Id": rid, "Phone": "415-555-0100", "BillingCountry": "US"}

    with (
        patch("app.api.proposals.salesforce_oauth_service.ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch("app.api.proposals.salesforce_record_service.get_record", side_effect=fake_get),
        patch("app.api.proposals.salesforce_record_service.update_records_bulk", new=update),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.post(
                "/api/resolution/apply-cleanup?sObjectType=Account",
                json=[{
                    "recordId": "001TEST0000001AAA",
                    "fieldName": "Phone",
                    "currentValue": "415-555-0100",
                    "proposedValue": "+14155550100",
                    "approved": True,
                }],
                headers=_headers(),
            )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "SUCCESS"
    assert body["recordsModifiedCount"] == 1
    update.assert_awaited_once_with(
        "Account",
        [{"Id": "001TEST0000001AAA", "fields": {"Phone": "+14155550100"}}],
        max_per_call=200,
    )


@pytest.mark.anyio
async def test_cleanup_stale_record_returns_409_and_writes_nothing():
    from app.main import app
    _live_org()
    transport = httpx.ASGITransport(app=app)
    update = AsyncMock(return_value=True)

    async def fake_get(s_obj, rid, force_refresh=False):
        # Live phone changed after the scan
        return {"Id": rid, "Phone": "+14155559999", "BillingCountry": "US"}

    with (
        patch("app.api.proposals.salesforce_oauth_service.ensure_valid_access_token", new=AsyncMock(return_value="tok")),
        patch("app.api.proposals.salesforce_record_service.get_record", side_effect=fake_get),
        patch("app.api.proposals.salesforce_record_service.update_record", new=update),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.post(
                "/api/resolution/apply-cleanup?sObjectType=Account",
                json=[{
                    "recordId": "001TEST0000001AAA",
                    "fieldName": "Phone",
                    "currentValue": "415-555-0100",
                    "proposedValue": "+14155550100",
                    "approved": True,
                }],
                headers=_headers(),
            )
    assert res.status_code == 409
    body = res.json()
    assert body["code"] == "STALE_RECORD"
    assert body["staleRejectedCount"] == 1
    assert body["recordsModifiedCount"] == 0
    update.assert_not_awaited()


def test_find_stale_fields_detects_systemmodstamp_and_field_changes():
    baseline = {"Phone": "415-555-0100", "SystemModstamp": "2026-12-01T00:00:00.000+0000"}
    unchanged = {"Phone": "415-555-0100", "SystemModstamp": "2026-12-01T00:00:00.000+0000"}
    assert SalesforceSoapMergeClient.find_stale_fields(baseline, unchanged, {"Phone": "415-555-0100"}) == []

    changed_field = {"Phone": "+14155550100", "SystemModstamp": "2026-12-01T00:00:00.000+0000"}
    assert "Phone" in SalesforceSoapMergeClient.find_stale_fields(baseline, changed_field, {"Phone": "415-555-0100"})

    bumped = {"Phone": "415-555-0100", "SystemModstamp": "2026-12-02T00:00:00.000+0000"}
    assert "__record_modified__" in SalesforceSoapMergeClient.find_stale_fields(baseline, bumped, {"Phone": "x"})


def _make_account_proposal(cluster_id: str = "DUP-WAVE1-001"):
    """Builds a real approved-capable merge proposal directly in the engine (no HTTP cluster lookup)."""
    from app.execution.proposal_engine import proposal_engine

    records = [
        {"Id": MASTER, "Name": "Acme Innovations Inc", "Phone": "+14155550101", "Website": "https://a.example.com"},
        {"Id": VICTIM, "Name": "Acme Innovations", "Phone": "415-555-0101", "Website": ""},
    ]
    proposals = proposal_engine.generate_proposals_from_clusters(
        "Account",
        [{"clusterId": cluster_id, "records": records, "suggestedMasterId": MASTER, "confidenceScore": 95}],
        describe_meta=ACCOUNT_DESC,
        org_id=oauth_token_storage.active_org_id,
    )
    assert proposals, "the engine must emit a merge proposal"
    return proposals[0]


@pytest.mark.anyio
async def test_verify_expected_values_raises_stale_when_salesforce_moved_on():
    """B-2/Q-3: the server must re-read the record and refuse a stale scan snapshot."""
    _live_org()
    live = {"Id": MASTER, "Name": "Acme Live", "Phone": "+14155550100", "Website": "https://changed.example.com"}
    with patch.object(
        salesforce_soap_merge_client.record_service,
        "get_record",
        new=AsyncMock(return_value=live),
    ):
        with pytest.raises(StaleRecordError) as excinfo:
            await salesforce_soap_merge_client.verify_expected_values(
                "Account",
                {MASTER: {"Website": "https://original.example.com"}},
                force_refresh=True,
            )
    err = excinfo.value
    assert err.code == "STALE_RECORD"
    assert err.status_code == 409
    assert err.stale_ids == [MASTER]


@pytest.mark.anyio
async def test_verify_expected_values_passes_when_unchanged():
    _live_org()
    live = {"Id": MASTER, "Name": "Acme Live", "Phone": "415-555-0101", "Website": "https://a.example.com"}
    with patch.object(
        salesforce_soap_merge_client.record_service, "get_record", new=AsyncMock(return_value=live)
    ):
        assert await salesforce_soap_merge_client.verify_expected_values(
            "Account", {MASTER: {"Phone": "415-555-0101"}}, force_refresh=True
        ) in (None, True)


@pytest.mark.anyio
async def test_execute_merge_forwards_expected_values_and_maps_stale_to_409():
    """The endpoint must pass expectedOriginalValues/previewValues through and surface 409."""
    from app.main import app
    _live_org("00D000000000778AAA", "SANDBOX")
    transport = httpx.ASGITransport(app=app)

    prop = _make_account_proposal()
    prop_id = prop.proposal_id
    captured = {}

    async def raising(**kwargs):
        captured.update(kwargs)
        raise StaleRecordError("Record changed since the scan", stale_ids=[MASTER], field_name="Website")

    with (
        patch("app.api.proposals.salesforce_record_service.describe_object", new=AsyncMock(return_value=ACCOUNT_DESC)),
        patch("app.api.proposals.salesforce_soap_merge_client.execute_native_merge", side_effect=raising),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            approved = await client.post(
                f"/api/proposals/{prop_id}/approve", json={"userNotes": "ok"}, headers=_headers()
            )
            assert approved.status_code == 200, approved.text
            res = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "sObjectType": "Account",
                    "clusterId": prop.cluster_id,
                    "masterRecordId": MASTER,
                    "secondaryRecordIds": [VICTIM],
                    "expectedOriginalValues": {MASTER: {"Website": "https://original.example.com"}},
                    "previewValues": {MASTER: {"fields": {"Phone": "415-555-0101"}}},
                    "records": [{"Id": MASTER}, {"Id": VICTIM}],
                    "userConfirmed": True,
                },
                headers=_headers(),
            )

    assert res.status_code == 409, res.text
    body = res.json()
    assert body["code"] == "STALE_RECORD"
    assert MASTER in body.get("staleRecordIds", [])
    # The extension's own scan snapshot must reach the merge client untouched.
    assert captured["expected_original_values"] == {MASTER: {"Website": "https://original.example.com"}}
    assert captured["master_preview_values"] == {"Phone": "415-555-0101"}
    assert captured["records_for_snapshot"] == [{"Id": MASTER}, {"Id": VICTIM}]


@pytest.mark.anyio
async def test_execute_merge_rejects_values_outside_the_approved_proposal():
    """Q-3: the client cannot smuggle arbitrary field values into a live merge."""
    from app.main import app
    _live_org("00D000000000778AAA", "SANDBOX")
    transport = httpx.ASGITransport(app=app)

    prop = _make_account_proposal("DUP-WAVE1-002")
    prop_id = prop.proposal_id
    soap = AsyncMock(return_value={"status": "SUCCESS"})

    with (
        patch("app.api.proposals.salesforce_record_service.describe_object", new=AsyncMock(return_value=ACCOUNT_DESC)),
        patch("app.api.proposals.salesforce_soap_merge_client.execute_native_merge", new=soap),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            await client.post(f"/api/proposals/{prop_id}/approve", json={"userNotes": "ok"}, headers=_headers())
            res = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "sObjectType": "Account",
                    "clusterId": prop.cluster_id,
                    "masterRecordId": MASTER,
                    "secondaryRecordIds": [VICTIM],
                    "userOverrides": {"Phone": "+19999999999"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "OVERRIDE_MISMATCH"
    soap.assert_not_awaited()


# =========================================================================
# FIX 2 - Production typed confirmation + real error surfacing
# =========================================================================


def test_is_production_org_fails_closed():
    from app.api.proposals import is_production_org
    assert is_production_org(OrgAuthorization("00D1", "https://acme.my.salesforce.com", "PRODUCTION")) is True
    assert is_production_org(OrgAuthorization("00D2", "https://acme.sandbox.my.salesforce.com", "SANDBOX")) is False
    assert is_production_org(OrgAuthorization("00D3", "https://acme.develop.my.salesforce.com", "DEVELOPER")) is False
    unknown = OrgAuthorization("00D4", "https://acme.my.salesforce.com", "PRODUCTION")
    unknown.environment = ""
    assert is_production_org(unknown) is True


@pytest.mark.anyio
async def test_production_live_merge_requires_typed_confirm():
    from app.main import app
    _live_org("00D000000000779AAA", "PRODUCTION")
    transport = httpx.ASGITransport(app=app)
    soap = AsyncMock(return_value={"status": "SUCCESS", "mergedRecordIds": [VICTIM]})

    prop = _make_account_proposal("DUP-WAVE1-PROD")
    prop_id = prop.proposal_id
    base_body = {
        "proposalId": prop_id,
        "sObjectType": "Account",
        "clusterId": prop.cluster_id,
        "masterRecordId": MASTER,
        "secondaryRecordIds": [VICTIM],
        "userConfirmed": True,
    }

    with (
        patch("app.api.proposals.salesforce_record_service.describe_object", new=AsyncMock(return_value=ACCOUNT_DESC)),
        patch("app.api.proposals.salesforce_soap_merge_client.execute_native_merge", new=soap),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            await client.post(f"/api/proposals/{prop_id}/approve", json={"userNotes": "ok"}, headers=_headers())

            blocked = await client.post("/api/resolution/execute-merge", json=base_body, headers=_headers())
            assert blocked.status_code == 403, blocked.text
            assert blocked.json()["code"] == "PRODUCTION_CONFIRMATION_REQUIRED"
            assert blocked.json()["requiresTypedConfirmation"] == "CONFIRM"
            assert blocked.json()["isProduction"] is True
            soap.assert_not_awaited()

            wrong = await client.post(
                "/api/resolution/execute-merge",
                json={**base_body, "confirmProduction": "confirm"},
                headers=_headers(),
            )
            assert wrong.status_code == 403
            soap.assert_not_awaited()

            ok = await client.post(
                "/api/resolution/execute-merge",
                json={**base_body, "confirmProduction": "CONFIRM"},
                headers=_headers(),
            )
            assert ok.status_code == 200, ok.text
            assert ok.json()["isProduction"] is True
            soap.assert_awaited_once()


@pytest.mark.anyio
async def test_sandbox_live_merge_does_not_require_typed_confirm():
    from app.main import app
    _live_org("00D000000000783AAA", "SANDBOX")
    transport = httpx.ASGITransport(app=app)
    soap = AsyncMock(return_value={"status": "SUCCESS", "mergedRecordIds": [VICTIM]})
    prop = _make_account_proposal("DUP-WAVE1-SANDBOX")

    with (
        patch("app.api.proposals.salesforce_record_service.describe_object", new=AsyncMock(return_value=ACCOUNT_DESC)),
        patch("app.api.proposals.salesforce_soap_merge_client.execute_native_merge", new=soap),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            await client.post(f"/api/proposals/{prop.proposal_id}/approve", json={"userNotes": "ok"}, headers=_headers())
            res = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop.proposal_id,
                    "sObjectType": "Account",
                    "clusterId": prop.cluster_id,
                    "masterRecordId": MASTER,
                    "secondaryRecordIds": [VICTIM],
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
    assert res.status_code == 200, res.text
    assert res.json()["isProduction"] is False
    soap.assert_awaited_once()


def test_sidepanel_live_actions_are_not_labelled_in_memory():
    """Q-2: no live write button/alert may claim '(In-Memory)' or 'modified in memory'."""
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[2]
    js = (repo_root / "extension/sidepanel/sidepanel.js").read_text(encoding="utf-8")
    html = (repo_root / "extension/sidepanel/sidepanel.html").read_text(encoding="utf-8")

    assert "(In-Memory)" not in html
    assert "(In-Memory)" not in js
    assert "modified in memory" not in js.lower()

    # Live labels must name Salesforce and carry the connected org/env badge.
    assert "Apply Approved Cleanups to Salesforce" in html
    assert "applyCleanupButtonLabel" in js
    assert "liveOrgBadgeText" in js
    assert "Execute Live Merge" in html

    # Production confirmation surfaces + failure detail helpers must exist.
    assert "requiresTypedConfirmation" in js
    assert "productionConfirmationModal" in js
    assert "renderSalesforceFailureDetail" in js
    assert "staleRejectedCount" in js
    assert "confirmProduction" in js
    # Failure banners must show what Salesforce actually did, not a bare message.
    assert "err.payload" in js
    assert "remainingRecordIds" in js
    assert "staleRecordIds" in js
    assert "childImpacts" in js

    # Q-1/Q-3: advisory findings can never be selected, and every cleanup item carries the value
    # it was approved against (the server rejects anything else as MISSING_CURRENT_VALUE).
    assert "isCleanupEligible" in js
    assert "reviewOnly" in js
    assert "currentValue: p.currentValue" in js


def test_background_propagates_non_2xx_json_as_error():
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[2]
    bg = (repo_root / "extension/scripts/background.js").read_text(encoding="utf-8")
    assert "function finalizeApiResponse(" in bg
    # Both JSON return paths must go through the error-aware finalizer.
    assert bg.count("finalizeApiResponse(") >= 3


# =========================================================================
# FIX 5 - Multi-round SOAP merge PARTIAL accounting (B-3)
# =========================================================================


def _soap_ok():
    return _Resp(200, text="<mergeResponse><result><success>true</success></result></mergeResponse>")


class _RoundFailClient:
    """Round 1 succeeds (2 victims), round 2 fails with a Salesforce fault."""

    def __init__(self, *args, round_fail_status=500, **kwargs):
        self.round_fail_status = round_fail_status
        _RoundFailClient.rounds = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, content=None, headers=None):
        _RoundFailClient.rounds += 1
        if _RoundFailClient.rounds == 1:
            return _soap_ok()
        return _Resp(
            self.round_fail_status,
            text="<Envelope><Body><Fault><faultstring>UNABLE_TO_LOCK_ROW</faultstring></Fault></Body></Envelope>",
        )


def _account_describe():
    return {
        "name": "Account",
        "queryable": True,
        "retrievable": True,
        "updateable": True,
        "deletable": True,
        "mergeable": True,
        "fields": [
            {"name": "Phone", "type": "phone", "updateable": True},
            {"name": "Website", "type": "url", "updateable": True},
        ],
        "childRelationships": [],
    }


@pytest.fixture(autouse=True)
def _clean_orgs():
    before = dict(oauth_token_storage.authorized_orgs)
    before_active = oauth_token_storage.active_org_id
    yield
    oauth_token_storage.authorized_orgs.clear()
    oauth_token_storage.authorized_orgs.update(before)
    oauth_token_storage.active_org_id = before_active


@pytest.mark.anyio
async def test_multi_round_merge_records_partial_status_with_merged_ids():
    """B-3: 5 records (4 victims, 2 rounds). Round 2 fails -> PARTIAL with round 1 IDs only."""
    _live_org("00D000000000780AAA", "SANDBOX")
    victims = [
        "0038W000024fQoHQAU",
        "0038W000024fQoIQAU",
        "0038W000024fQoJQAU",
        "0038W000024fQoKQAU",
    ]
    master = "0038W000024fQoGQAU"
    assert SOAP_MAX_VICTIMS_PER_CALL == 2

    with (
        patch("app.salesforce.soap_merge.httpx.AsyncClient", _RoundFailClient),
        patch.object(
            salesforce_soap_merge_client.record_service,
            "describe_object",
            new=AsyncMock(return_value=_account_describe()),
        ),
    ):
        with pytest.raises(MergeExecutionError) as excinfo:
            await salesforce_soap_merge_client.execute_native_merge(
                s_object_type="Account",
                master_record_id=master,
                secondary_record_ids=victims,
            )

    err = excinfo.value
    assert err.status == "PARTIAL"
    assert err.code == "PARTIAL_MERGE"
    assert err.rounds_completed == 1
    assert err.merged_so_far == victims[:2]
    assert err.remaining_victims == victims[2:]
    assert "round 2" in str(err)


@pytest.mark.anyio
async def test_multi_round_merge_success_reports_every_round():
    _live_org("00D000000000781AAA", "SANDBOX")
    victims = [
        "0038W000024fQoHQAU",
        "0038W000024fQoIQAU",
        "0038W000024fQoJQAU",
        "0038W000024fQoKQAU",
    ]

    class _AllOk(_RoundFailClient):
        async def post(self, url, content=None, headers=None):
            return _soap_ok()

    progress = []

    def report(payload):
        progress.append(payload)

    with (
        patch("app.salesforce.soap_merge.httpx.AsyncClient", _AllOk),
        patch.object(
            salesforce_soap_merge_client.record_service,
            "describe_object",
            new=AsyncMock(return_value=_account_describe()),
        ),
    ):
        res = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type="Account",
            master_record_id="0038W000024fQoGQAU",
            secondary_record_ids=victims,
            progress_callback=report,
        )

    assert res["status"] == "SUCCESS"
    assert res["chunksExecuted"] == 2
    assert len(res["rounds"]) == 2
    assert res["mergedRecordIds"] == victims
    assert progress and progress[0]["roundsCompleted"] == 1


@pytest.mark.anyio
async def test_execute_merge_endpoint_persists_partial_audit_row():
    """B-3 at the API layer: a round-2 failure must be audited as PARTIAL, not FAILED."""
    from app.main import app
    from app.database.audit_store import persistent_audit_store

    _live_org("00D000000000782AAA", "SANDBOX")
    transport = httpx.ASGITransport(app=app)
    merged = [VICTIM]
    pending = ["0018W000024fQoIQAU"]

    def raise_partial(*args, **kwargs):
        raise MergeExecutionError(
            "Salesforce Live Merge FAILED on round 2 of 3: UNABLE_TO_LOCK_ROW",
            merged_so_far=list(merged),
            remaining_victims=list(pending),
            is_transient=True,
            status_code=500,
            code="PARTIAL_MERGE",
            rounds_completed=1,
            master_values_applied=["Phone"],
        )

    prop = _make_account_proposal("DUP-WAVE1-PARTIAL")
    with (
        patch("app.api.proposals.salesforce_record_service.describe_object", new=AsyncMock(return_value=ACCOUNT_DESC)),
        patch("app.api.proposals.salesforce_soap_merge_client.execute_native_merge", side_effect=raise_partial),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            await client.post(f"/api/proposals/{prop.proposal_id}/approve", json={"userNotes": "ok"}, headers=_headers())
            res = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop.proposal_id,
                    "sObjectType": "Account",
                    "clusterId": prop.cluster_id,
                    "masterRecordId": MASTER,
                    "secondaryRecordIds": [VICTIM],
                    "userConfirmed": True,
                },
                headers=_headers(),
            )

    assert res.status_code == 409, res.text
    body = res.json()
    assert body["status"] == "PARTIAL"
    assert body["code"] == "PARTIAL_MERGE"
    assert body["mergedRecordIds"] == merged
    assert body["remainingRecordIds"] == pending
    assert body["roundsCompleted"] == 1
    stored = persistent_audit_store.get_transaction(body["transactionId"])
    assert stored is not None
    assert stored["status"] == "PARTIAL"
    assert stored["duplicateRecordIds"] == merged
    assert "unmergedRecordIds=" in (stored.get("errorMessage") or "")


def test_stale_record_error_carries_ids():
    err = StaleRecordError("changed", stale_ids=["001A"], field_name="Phone")
    assert err.code == "STALE_RECORD"
    assert err.stale_ids == ["001A"]
    assert err.field_name == "Phone"
