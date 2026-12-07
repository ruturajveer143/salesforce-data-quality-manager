from __future__ import annotations

import io
import json
import struct
import sys
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import unquote
import pytest
from httpx import ASGITransport, AsyncClient

from app.core import lifecycle
from app.core.config import settings
from app.core.security import bootstrap_manager, session_manager
from app.main import app
from app.matching import matching_config
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.normalizers import AddressNormalizer
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.soap_merge import SalesforceSoapMergeClient


def test_address_normalization_and_matching_weight_reconciliation(tmp_path, monkeypatch):
    monkeypatch.setattr(matching_config, "_config_path", lambda: tmp_path / "matching-config.json")
    matching_config.reset_matching_config()

    a1, lbl1 = AddressNormalizer.build_address_profile(
        {"BillingStreet": "123 Main St. Suite 400", "BillingCity": "San Francisco", "BillingState": "CA", "BillingPostalCode": "94105-1234", "BillingCountry": "USA"}
    )
    a2, lbl2 = AddressNormalizer.build_address_profile(
        {"BillingStreet": "123 Main Street Ste 400", "BillingCity": "San Francisco", "BillingState": "CA", "BillingPostalCode": "94105", "BillingCountry": "USA"}
    )
    assert lbl1 == "Billing Address" and lbl2 == "Billing Address"
    assert a1 == a2
    assert AddressNormalizer.normalize_postal("94105-1234") == "94105"

    rec_a = {
        "Id": "001000000000001AAA",
        "Name": "Acme Logistics Corp.",
        "Phone": "(415) 555-0199",
        "Website": "https://www.acmelogistics.com/home",
        "BillingStreet": "123 Main St. Suite 400",
        "BillingCity": "San Francisco",
        "BillingState": "CA",
        "BillingPostalCode": "94105-1234",
        "BillingCountry": "USA",
        "Industry": "Logistics",
    }
    rec_b = {
        "Id": "001000000000002AAA",
        "Name": "Acme Logistics, Corp",
        "Phone": "+1 415-555-0199",
        "Website": "acmelogistics.com",
        "BillingStreet": "123 Main Street Ste 400",
        "BillingCity": "San Francisco",
        "BillingState": "CA",
        "BillingPostalCode": "94105",
        "BillingCountry": "USA",
        "Industry": "logistics!",
    }

    res, explain = RapidIdentityMatcher.evaluate_detailed(rec_a, rec_b)
    assert explain["scoringModel"].startswith("Rule-Based Match Score")
    compared = explain["comparedFields"]
    sum_pos = sum(f["positiveContribution"] for f in compared)
    sum_pen = sum(f["negativePenalty"] for f in compared)
    calc = explain["scoreCalculation"]
    assert sum_pos == calc["positiveTotal"]
    assert sum_pen == calc["penaltyTotal"]
    assert res.confidence_score == calc["finalScore"]
    assert res.confidence_score >= 85
    # Verify normalized address matched
    addr_entries = [f for f in compared if "Address" in (f.get("fieldLabel") or f.get("fieldName") or "")]
    assert len(addr_entries) >= 1 and any(a["positiveContribution"] > 0 for a in addr_entries)
    # Verify no system fields contributed to match score
    assert all(f["fieldName"] not in ("Id", "CreatedDate", "SystemModstamp") for f in compared)


@pytest.mark.anyio
async def test_configurable_matching_weights_api_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(matching_config, "_config_path", lambda: tmp_path / "matching-config.json")
    matching_config.reset_matching_config()

    headers = {"X-Extension-Session-Token": session_manager.active_token, "Origin": settings.ALLOWED_ORIGIN}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8080") as client:
        r0 = await client.get("/api/matching/config", headers=headers)
        assert r0.status_code == 200
        assert r0.json()["weights"]["addressWeight"] == 25

        r1 = await client.post("/api/matching/config", json={"addressWeight": 40, "nameWeight": 60}, headers=headers)
        assert r1.status_code == 200
        assert r1.json()["weights"]["addressWeight"] == 40
        assert r1.json()["weights"]["nameWeight"] == 60

        r2 = await client.post("/api/matching/config/reset", headers=headers)
        assert r2.status_code == 200
        assert r2.json()["weights"]["addressWeight"] == 25
        assert r2.json()["weights"]["nameWeight"] == 50


def test_multi_factor_master_recommendation_ignores_id_and_createddate():
    # Record 1 has lexicographically larger Id & older CreatedDate plus dummy text fields,
    # Record 2 has verified email, verified phone, relationship AccountId, and key business fields.
    rec_weak = {
        "Id": "003000000000001AAA",
        "CreatedDate": "2020-01-01T00:00:00Z",
        "Name": "Alex Rivera",
        "Email": "not-an-email",
        "Phone": "123",
        "CustomNote1__c": "temp",
        "CustomNote2__c": "temp2",
    }
    rec_strong = {
        "Id": "003999999999999ZZZ",
        "CreatedDate": "2026-12-01T00:00:00Z",
        "FirstName": "Alex",
        "LastName": "Rivera",
        "Name": "Alex Rivera",
        "Email": "alex.rivera@acme.com",
        "Phone": "+1 (415) 555-8200",
        "AccountId": "001000000000010AAA",
        "Title": "VP of Operations",
    }
    rec_id, summary_reason, reasons, evals = FieldSurvivorshipEngine.select_suggested_master_detailed(
        [rec_weak, rec_strong], s_object_type="Contact"
    )
    assert rec_id == "003999999999999ZZZ"
    assert "highest field completeness" in summary_reason.lower()
    assert any("email" in r.lower() for r in reasons)
    assert all("createddate" not in r.lower() and "id tie" not in r.lower() for r in reasons)
    assert evals[rec_strong["Id"]]["verifiedEmail"] is True
    assert evals[rec_strong["Id"]]["verifiedPhone"] is True

    # Ensure DuplicateClusteringEngine surfaces point-wise reasons and candidate scores
    clusters = DuplicateClusteringEngine.cluster_records([rec_weak, rec_strong], s_object_type="Contact")
    assert len(clusters) == 1
    assert "masterSelectionReasons" in clusters[0]
    assert "candidateMasterScores" in clusters[0]
    assert clusters[0]["suggestedMasterId"] == "003999999999999ZZZ"


@pytest.mark.anyio
async def test_analyze_child_impact_classifies_supported_and_cascade_and_sample_names():
    mock_storage = MagicMock()
    mock_auth = MagicMock(is_mock=False, instance_url="https://example.my.salesforce.com")
    mock_storage.get_active_authorization.return_value = mock_auth

    mock_oauth = MagicMock()
    mock_oauth.ensure_valid_access_token = AsyncMock(return_value="dummy-token")

    mock_records = MagicMock()
    mock_records.canonicalize_object.return_value = "Project__c"
    mock_records.describe_object = AsyncMock(return_value={
        "name": "Project__c",
        "childRelationships": [
            {"childSObject": "Project_Task__c", "field": "Project__c", "relationshipName": "Project_Tasks__r", "cascadeDelete": False, "deprecatedAndHidden": False},
            {"childSObject": "Milestone__c", "field": "Project__c", "relationshipName": "Milestones__r", "cascadeDelete": True, "deprecatedAndHidden": False},
        ],
    })

    def fake_get(url, headers=None):
        decoded = unquote(url)
        resp = MagicMock()
        resp.status_code = 200
        if "SELECT COUNT()" in decoded and "Project_Task__c" in decoded:
            resp.json.return_value = {"totalSize": 1}
        elif "Project_Task__c" in decoded:
            resp.json.return_value = {"records": [{"Id": "a01000000000001AAA", "Name": "Kickoff Call", "Project__c": "a00000000000002AAA"}]}
        elif "SELECT COUNT()" in decoded and "Milestone__c" in decoded:
            resp.json.return_value = {"totalSize": 1}
        elif "Milestone__c" in decoded:
            resp.json.return_value = {"records": [{"Id": "a02000000000001AAA", "Name": "Phase 1 Signoff", "Project__c": "a00000000000002AAA"}]}
        else:
            resp.json.return_value = {"totalSize": 0, "records": []}
        return resp

    client_inst = SalesforceSoapMergeClient(oauth_service=mock_oauth, token_storage=mock_storage, record_service=mock_records)

    with patch("app.salesforce.soap_merge.httpx.AsyncClient") as async_cls:
        async_ctx = async_cls.return_value.__aenter__.return_value
        async_ctx.get = AsyncMock(side_effect=lambda u, headers=None: fake_get(u, headers=headers))
        results = await client_inst.analyze_child_impact("Project__c", "a00000000000001AAA", ["a00000000000002AAA"])

    by_obj = {r["childSObjectType"]: r for r in results}
    assert by_obj["Project_Task__c"]["supported"] is True
    assert by_obj["Project_Task__c"]["impactedCount"] == 1
    assert by_obj["Project_Task__c"]["sampleRecords"][0]["recordName"] == "Kickoff Call"

    assert by_obj["Milestone__c"]["supported"] is False
    assert "Cannot Automatically Preserve" in by_obj["Milestone__c"]["actionSummary"]
    assert by_obj["Milestone__c"]["warningReason"] is not None
    assert by_obj["Milestone__c"]["sampleRecords"][0]["recordName"] == "Phase 1 Signoff"


def test_lifecycle_port_conflict_safety_and_process_verification(tmp_path, monkeypatch):
    # Verify _is_dqm_image_path strictly accepts DQM / python and rejects unrelated apps
    assert lifecycle._is_dqm_image_path(r"C:\Program Files\Notepad++\notepad++.exe") is False
    assert lifecycle._is_dqm_image_path(r"C:\Program Files\Google\Chrome\Application\chrome.exe") is False
    assert lifecycle._is_dqm_image_path(r"C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\SalesforceDataQualityManager.exe") is True

    # Mock PORT_OCCUPIED_OTHER on 8080: lifecycle must report Error and refuse termination
    monkeypatch.setattr(lifecycle, "_process_file", lambda: tmp_path / "backend-process.json")
    monkeypatch.setattr(lifecycle, "_tray_file", lambda: tmp_path / "tray-process.json")
    monkeypatch.setattr(lifecycle, "probe_backend_port", lambda *a, **kw: ("PORT_OCCUPIED_OTHER", None))
    monkeypatch.setattr(lifecycle, "get_login_startup", lambda: False)

    status = lifecycle.get_backend_status()
    assert status["state"] == "Error"
    assert "unrelated application" in (status["error"] or "").lower()

    stop_res = lifecycle.stop_backend()
    assert stop_res["ok"] is False
    assert stop_res["state"] == "Error"


def _encode_native_frame(payload: dict) -> bytes:
    raw = json.dumps(payload).encode("utf-8")
    return struct.pack("<I", len(raw)) + raw


def _decode_native_frame(raw_bytes: bytes) -> dict:
    ln = struct.unpack("<I", raw_bytes[:4])[0]
    return json.loads(raw_bytes[4:4 + ln].decode("utf-8"))


@pytest.mark.anyio
async def test_native_host_and_system_lifecycle_endpoints(monkeypatch):
    from app import native_host
    from app.api import system as system_api

    fake_status = {
        "state": "Running",
        "managedPid": 4242,
        "port": 8080,
        "health": {"status": "HEALTHY"},
        "error": None,
        "loginStartup": True,
        "trayRunning": True,
    }
    monkeypatch.setattr(lifecycle, "get_backend_status", lambda: fake_status)
    monkeypatch.setattr(system_api, "get_backend_status", lambda: fake_status)

    class FakeIO:
        def __init__(self, initial: bytes = b""):
            self.buffer = io.BytesIO(initial)
        def fileno(self):
            raise RuntimeError("no fd")

    # 1. Unknown extension origin rejected for lifecycle actions
    monkeypatch.setattr(sys, "argv", ["native_host.exe", "chrome-extension://invalidext/"])
    monkeypatch.setattr(sys, "stdin", FakeIO(_encode_native_frame({"action": "BACKEND_STATUS"})))
    out_denied = FakeIO()
    monkeypatch.setattr(sys, "stdout", out_denied)
    rc_denied = native_host.main()
    assert rc_denied == 1
    denied = _decode_native_frame(out_denied.buffer.getvalue())
    assert denied["ok"] is False and "UNAUTHORIZED" in denied["error"]

    # 2. Authorized extension origin returns lifecycle snapshot cleanly
    monkeypatch.setattr(sys, "argv", ["native_host.exe", f"{settings.ALLOWED_ORIGIN}/"])
    monkeypatch.setattr(sys, "stdin", FakeIO(_encode_native_frame({"action": "BACKEND_STATUS"})))
    out_ok = FakeIO()
    monkeypatch.setattr(sys, "stdout", out_ok)
    rc_ok = native_host.main()
    assert rc_ok == 0
    allowed = _decode_native_frame(out_ok.buffer.getvalue())
    assert allowed["ok"] is True and allowed["state"] == "Running" and allowed["trayRunning"] is True

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8080") as client:
        resp = await client.get(
            "/api/system/lifecycle",
            headers={"X-Extension-Session-Token": session_manager.active_token, "Origin": settings.ALLOWED_ORIGIN},
        )
        assert resp.status_code == 200
        assert resp.json()["state"] == "Running"
