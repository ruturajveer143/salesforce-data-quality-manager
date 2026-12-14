"""
Comprehensive regression & security tests for Phase 1 Critical Bug Fixes
and Phase 2 Critical Security Hardening.

Uses strictly synthetic org IDs (00D000000000001AAA etc.) and mocked HTTP clients —
zero real Salesforce credentials or customer data.
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.audit.pseudonymizer import AuditSecretManager
from app.core.config import settings
from app.core.security import bootstrap_manager, session_manager
from app.database.audit_store import persistent_audit_store, sanitize_csv_cell
from app.database.connection import SessionLocal
from app.execution.bulk_merge_orchestrator import BulkMergeOrchestrator
from app.execution.dev_testing import DeveloperTestingModeManager, dev_testing_manager
from app.execution.proposal_engine import ApprovalGatedExecutionEngine, proposal_engine
from app.main import app
from app.matching.matching_config import (
    DEFAULT_MATCHING_CONFIG,
    get_matching_config,
    reset_matching_config,
    update_matching_config,
)
from app.matching.survivorship import _get_survivorship_schema_plan
from app.quality.rules import DataQualityEngine
from app.recovery.restore_service import data_recovery_service
from app.recovery.snapshot_service import SnapshotService, snapshot_service
from app.salesforce.domain_util import (
    SalesforceDomainUtil,
    validate_sf_id,
    validate_sobject_name,
)
from app.salesforce.oauth import OAuthConfig, SalesforceOAuthService, salesforce_oauth_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.soap_merge import MergeExecutionError, salesforce_soap_merge_client
from app.salesforce.token_storage import OAuthTokenStorage, OrgAuthorization, oauth_token_storage


def _headers():
    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


# =========================================================================
# 1. Domain Classification & Developer Testing Mode Guardrails
# =========================================================================


def test_domain_classification_never_misclassifies_production_with_developer_word():
    # Production orgs whose MyDomain contains "developer", "sandbox", or "trailblaze"
    assert SalesforceDomainUtil.classify_environment("https://developertools.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://my-developer-corp.lightning.force.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://acme.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://sandboxcorp.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://trailblazecorp.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment(None) == "PRODUCTION"

    # Bare '-dev-ed' without Enhanced Domain '.develop.' MUST fail closed to PRODUCTION (C-2)
    assert SalesforceDomainUtil.classify_environment("https://acme-dev-ed.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://acme.dev-ed.my.salesforce.com") == "PRODUCTION"

    # Authoritative Enhanced Domain Developer Edition / Trailhead Playground hosts
    assert SalesforceDomainUtil.classify_environment("https://acme-dev-ed.develop.my.salesforce.com") == "DEVELOPER"
    assert SalesforceDomainUtil.classify_environment("https://acme.develop.my.salesforce.com") == "DEVELOPER"
    assert SalesforceDomainUtil.classify_environment("https://acme.develop.lightning.force.com") == "DEVELOPER"
    assert SalesforceDomainUtil.classify_environment("https://brave-fox-12.trailblaze.my.salesforce.com") == "DEVELOPER"

    # True Sandbox / Scratch hosts (evaluated BEFORE Developer Edition!)
    assert SalesforceDomainUtil.classify_environment("https://test.salesforce.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://acme--qa.sandbox.my.salesforce.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://acme--dev-ed.sandbox.my.salesforce.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://acme--dev-ed.sandbox.lightning.force.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://acme--dev-ed.my.salesforce.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://acme.scratch.my.salesforce.com") == "SANDBOX"
    assert SalesforceDomainUtil.classify_environment("https://cs42.salesforce.com") == "SANDBOX"

    # Malicious / non-HTTPS / userinfo / non-Salesforce hosts MUST fail closed to PRODUCTION
    assert SalesforceDomainUtil.classify_environment("http://acme.develop.my.salesforce.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://evil.develop.attacker.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://acme.develop.my.salesforce.com.evil.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://acme.my.salesforce.com@evil.develop.com") == "PRODUCTION"
    assert SalesforceDomainUtil.classify_environment("https://evil-dev-ed.attacker.com") == "PRODUCTION"


def test_dev_testing_mode_defaults_off_and_rejects_disconnected_and_production(tmp_path):
    store = OAuthTokenStorage(
        keystore_path=tmp_path / "oauth-ks.properties",
        token_storage_path=tmp_path / "oauth-tok.properties",
    )
    mgr = DeveloperTestingModeManager(token_storage=store)

    # Disconnected: OFF, cannot enable, no hardcoded orgId
    assert mgr.is_enabled() is False
    assert mgr.can_enable() is False
    st = mgr.get_status()
    assert st["enabled"] is False
    assert st["canEnable"] is False
    assert st["orgId"] is None
    assert st["environment"] == "DISCONNECTED"
    with pytest.raises(ValueError):
        mgr.toggle(True)

    # Production org containing "developer" in MyDomain — even with tampered environment="DEVELOPER"!
    prod_spoofed = OrgAuthorization(
        "00D000000000002AAA",
        "https://developertools.my.salesforce.com",
        environment="DEVELOPER",
    )
    store.store_org_authorization(prod_spoofed)
    store.set_active_org_id(prod_spoofed.org_id)
    assert mgr.can_enable() is False
    assert mgr.is_enabled() is False
    with pytest.raises(ValueError):
        mgr.toggle(True)

    # Mock org fixture claiming DEVELOPER must also be denied
    mock_dev = OrgAuthorization(
        "00D000000000003AAA",
        "https://mock-dev-ed.develop.my.salesforce.com",
        environment="DEVELOPER",
    )
    mock_dev.is_mock = True
    store.store_org_authorization(mock_dev)
    store.set_active_org_id(mock_dev.org_id)
    assert mgr.can_enable() is False


@pytest.mark.anyio
async def test_dev_testing_mode_resets_automatically_on_org_switch():
    prod_id = "00D000000000009AAA"
    prod_org = OrgAuthorization(prod_id, "https://enterprise-prod.my.salesforce.com", "PRODUCTION")
    prod_org.set_session_tokens("synthetic_prod_tok", 3600)
    oauth_token_storage.authorized_orgs[prod_id] = prod_org

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            # Default is OFF on verified dev org
            st0 = (await client.get("/api/dev-testing/status", headers=_headers())).json()
            assert st0["enabled"] is False
            assert st0["canEnable"] is True

            # Turn ON for Developer Edition org
            on_res = await client.post("/api/dev-testing/toggle", json={"enabled": True}, headers=_headers())
            assert on_res.status_code == 200
            assert on_res.json()["enabled"] is True

            # Switch to Production org -> MUST reset to OFF and block re-enabling with 403
            sw_res = await client.post("/api/oauth/switch-org", json={"orgId": prod_id}, headers=_headers())
            assert sw_res.status_code == 200
            assert dev_testing_manager.is_enabled() is False

            block_res = await client.post("/api/dev-testing/toggle", json={"enabled": True}, headers=_headers())
            assert block_res.status_code == 403
            assert dev_testing_manager.is_enabled() is False

            # Even switching back to Dev org must keep it OFF until user explicitly re-enables
            await client.post("/api/oauth/switch-org", json={"orgId": "00D000000000001AAA"}, headers=_headers())
            assert dev_testing_manager.is_enabled() is False
    finally:
        oauth_token_storage.authorized_orgs.pop(prod_id, None)


# =========================================================================
# 2. Merge Safety Wizard Cluster Selection (NO silent clusters[0] fallback!)
# =========================================================================


@pytest.mark.anyio
async def test_merge_proposal_requires_explicit_cluster_id_and_never_falls_back_to_cluster_0():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # Missing clusterId -> 400 CLUSTER_ID_REQUIRED (never defaults to clusters[0])
        r_missing = await client.post(
            "/api/resolution/merge-proposal?sObjectType=Account",
            json={"sObjectType": "Account"},
            headers=_headers(),
        )
        assert r_missing.status_code == 400
        assert r_missing.json()["code"] == "CLUSTER_ID_REQUIRED"

        # Non-existent clusterId -> 404 CLUSTER_NOT_FOUND (never defaults to clusters[0])
        r_unknown = await client.post(
            "/api/resolution/merge-proposal?sObjectType=Account&clusterId=DUP-CLUSTER-999",
            headers=_headers(),
        )
        assert r_unknown.status_code == 404
        assert r_unknown.json()["code"] == "CLUSTER_NOT_FOUND"

        # Query-string-only clusterId for 2nd cluster (no JSON body) -> loads exact cluster!
        dups = (await client.get("/api/duplicates/Account", headers=_headers())).json()
        assert len(dups) >= 2
        second = dups[1]
        second_cid = second["clusterId"]
        second_ids = {r["Id"] for r in second["records"]}

        r_query_only = await client.post(
            f"/api/resolution/merge-proposal?sObjectType=Account&clusterId={second_cid}",
            headers=_headers(),
        )
        assert r_query_only.status_code == 200
        p_data = r_query_only.json()
        assert p_data["clusterId"] == second_cid
        assert p_data["masterRecordId"] in second_ids

        # Unrelated masterRecordId rejected with 400 INVALID_MASTER_RECORD
        r_bad_master = await client.post(
            "/api/resolution/merge-proposal",
            json={
                "sObjectType": "Account",
                "clusterId": second_cid,
                "masterRecordId": "0018W000024fZZZZZZ",
            },
            headers=_headers(),
        )
        assert r_bad_master.status_code == 400
        assert r_bad_master.json()["code"] == "INVALID_MASTER_RECORD"

        # userConfirmed=false on execute-merge blocked with 403 APPROVAL_REQUIRED
        r_unconf = await client.post(
            "/api/resolution/execute-merge",
            json={
                "sObjectType": "Account",
                "masterRecordId": "0018W000024fQoGQAU",
                "secondaryRecordIds": ["0018W000024fQoHQAU"],
                "userConfirmed": False,
            },
            headers=_headers(),
        )
        assert r_unconf.status_code == 403
        assert r_unconf.json()["code"] == "APPROVAL_REQUIRED"


# =========================================================================
# 3. Persistent Audit Logging Across ALL Data-Changing Operations
# =========================================================================


@pytest.mark.anyio
async def test_all_mutation_paths_create_persistent_audit_records():
    transport = httpx.ASGITransport(app=app)
    fake_merge_res = {
        "status": "SUCCESS",
        "sObjectType": "Account",
        "masterRecordId": "0018W000024fQoGQAU",
        "secondaryRecordIds": ["0018W000024fQoHQAU"],
        "mergedRecordIds": ["0018W000024fQoHQAU"],
        "operationType": "SALESFORCE_SOAP_MERGE",
        "source": "SALESFORCE_LIVE",
        "isMock": False,
        "durationMs": 42,
        "executedAt": "2026-12-07T00:00:00+00:00",
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # (a) Wizard execute-merge (approved proposal)
        dups = (await client.get("/api/duplicates/Account", headers=_headers())).json()
        c0 = dups[0]
        prop_res = await client.post(
            "/api/resolution/merge-proposal",
            json={
                "sObjectType": "Account",
                "clusterId": c0["clusterId"],
                "userOverrides": {"Website": "https://audited.example.com"},
            },
            headers=_headers(),
        )
        prop_id = prop_res.json()["proposalId"]
        master_id = prop_res.json()["masterRecordId"]
        victims = prop_res.json()["secondaryRecordIds"]

        # Unapproved fails 403
        r_block = await client.post(
            "/api/resolution/execute-merge",
            json={
                "proposalId": prop_id,
                "clusterId": c0["clusterId"],
                "sObjectType": "Account",
                "masterRecordId": master_id,
                "secondaryRecordIds": victims,
                "userConfirmed": True,
            },
            headers=_headers(),
        )
        assert r_block.status_code == 403

        # Approve with approvalNotes alias (UI payload format)
        r_app = await client.post(
            f"/api/proposals/{prop_id}/approve",
            json={"approvedBy": "Tester", "approvalNotes": "Looks good"},
            headers=_headers(),
        )
        assert r_app.status_code == 200
        assert r_app.json()["proposal"]["userNotes"] == "Looks good"

        with patch.object(salesforce_soap_merge_client, "execute_native_merge", new=AsyncMock(return_value=fake_merge_res)):
            r_exec = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://audited.example.com"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_exec.status_code == 200
            wizard_tx = r_exec.json()["transactionId"]
            assert r_exec.json()["auditLogged"] is True
            stored = persistent_audit_store.get_transaction(wizard_tx)
            assert stored is not None
            assert stored["status"] == "SUCCESS"
            assert any(fc["fieldName"] == "Website" for fc in stored["fieldChanges"])

        # (b) Failure in wizard execute-merge also persists FAILED audit row
        prop2 = await client.post(
            "/api/resolution/merge-proposal",
            json={"sObjectType": "Account", "clusterId": c0["clusterId"]},
            headers=_headers(),
        )
        p2_id = prop2.json()["proposalId"]
        assert p2_id != prop_id  # H-5: never overwrites already-EXECUTED proposal!
        await client.post(f"/api/proposals/{p2_id}/approve", json={"userNotes": "retry"}, headers=_headers())
        with patch.object(salesforce_soap_merge_client, "execute_native_merge", new=AsyncMock(side_effect=RuntimeError("SOAP fault"))):
            r_fail = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": p2_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_fail.status_code == 500
            fail_tx = r_fail.json()["transactionId"]
            stored_fail = persistent_audit_store.get_transaction(fail_tx)
            assert stored_fail is not None and stored_fail["status"] == "FAILED"

        # (c) proposal_engine.execute_proposal
        eng = ApprovalGatedExecutionEngine(
            soap_merge_client=MagicMock(execute_native_merge=AsyncMock(return_value=fake_merge_res)),
            audit_store=persistent_audit_store,
        )
        props = eng.generate_proposals_from_clusters("Account", [c0])
        eng.approve_proposal(props[0].proposal_id, "unit-approved")
        with pytest.raises(PermissionError):
            await eng.execute_proposal(props[0].proposal_id, user_confirmed=False)
        res_p = await eng.execute_proposal(props[0].proposal_id, user_confirmed=True)
        assert persistent_audit_store.get_transaction(res_p["transactionId"]) is not None

        # (d) dev_testing direct merge & direct update (after explicit toggle ON, with clusterId + userConfirmed=true)
        await client.post("/api/dev-testing/toggle", json={"enabled": True}, headers=_headers())
        with patch.object(salesforce_soap_merge_client, "execute_native_merge", new=AsyncMock(return_value=fake_merge_res)):
            r_dm = await client.post(
                "/api/dev-testing/merge",
                json={
                    "sObjectType": "Account",
                    "clusterId": c0["clusterId"],
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_dm.status_code == 200
            assert persistent_audit_store.get_transaction(r_dm.json()["transactionId"]) is not None

        with patch.object(salesforce_record_service, "update_record", new=AsyncMock(return_value=True)):
            r_du = await client.post(
                "/api/dev-testing/update-record",
                json={
                    "sObjectType": "Account",
                    "recordId": master_id,
                    "fields": {"Phone": "+14155559999"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_du.status_code == 200
            tx_du = persistent_audit_store.get_transaction(r_du.json()["transactionId"])
            assert tx_du is not None
            assert tx_du["fieldChanges"][0]["oldValue"] == "+14155550101"


# =========================================================================
# 4. Recovery Safety (Data-Wipe Fix, userConfirmed, Mock Guard, Contract)
# =========================================================================


@pytest.mark.anyio
async def test_recovery_uses_authoritative_snapshot_values_never_wipes_null_and_audits():
    org_id = "00D000000000001AAA"
    snap = snapshot_service.create_snapshot(
        org_id=org_id,
        s_object_type="Account",
        name="Pre-Merge Test Snap",
        records=[
            {"Id": "0018W000024fQoGQAU", "Name": "Acme Original", "Phone": "+14155550101", "Website": "https://original.example.com"},
            {"Id": "0018W000024fQoHQAU", "Name": "Acme Deleted", "Phone": "+14155550102", "Website": ""},
        ],
    )
    snap_id = snap["snapshotId"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # Compare contract fields
        live_rows = [
            {"Id": "0018W000024fQoGQAU", "Name": "Acme Modified", "Phone": "", "Website": "https://original.example.com"},
        ]
        with patch.object(
            data_recovery_service.record_service,
            "query_records",
            new=AsyncMock(return_value={"records": live_rows}),
        ):
            r_cmp = await client.post("/api/recovery/compare", json={"snapshotId": snap_id}, headers=_headers())
            assert r_cmp.status_code == 200
            cmp_data = r_cmp.json()
            assert cmp_data["recordsWithDifferences"] == 2
            assert cmp_data["matchingRecords"] == 0
            assert cmp_data["clearedFieldsCount"] == 1
            by_key = {(d["recordId"], d["fieldName"]): d for d in cmp_data["diffs"]}
            assert by_key[("0018W000024fQoGQAU", "Phone")]["diffType"] == "CLEARED"
            assert by_key[("0018W000024fQoGQAU", "Phone")]["canRestore"] is True
            assert by_key[("0018W000024fQoGQAU", "Name")]["diffType"] == "MODIFIED"
            assert by_key[("0018W000024fQoGQAU", "Name")]["currentValue"] == "Acme Modified"
            assert by_key[("0018W000024fQoHQAU", "RECORD_STATUS")]["diffType"] == "MISSING_RECORD"
            assert by_key[("0018W000024fQoHQAU", "RECORD_STATUS")]["canRestore"] is False

        # Preview with UI payload shape ({ recordId, fieldName } without snapshotValue)
        r_prev = await client.post(
            "/api/recovery/preview",
            json={
                "snapshotId": snap_id,
                "selectedRestorations": [
                    {"recordId": "0018W000024fQoGQAU", "fieldName": "Phone"},
                    {"recordId": "0018W000024fQoGQAU", "fieldName": "Id"},
                ],
            },
            headers=_headers(),
        )
        assert r_prev.status_code == 200
        prev = r_prev.json()
        assert len(prev["eligibleRestorations"]) == 1
        assert prev["eligibleRestorations"][0]["snapshotValue"] == "+14155550101"
        assert len(prev["unsupportedRestorations"]) == 1

        # Execute without userConfirmed -> 403 APPROVAL_REQUIRED
        r_no_conf = await client.post(
            "/api/recovery/execute",
            json={"snapshotId": snap_id, "selectedRestorations": [{"recordId": "0018W000024fQoGQAU", "fieldName": "Phone"}]},
            headers=_headers(),
        )
        assert r_no_conf.status_code == 403

        # Execute with OMITTED snapshotValue AND tampered snapshotValue -> MUST patch authoritative value from snapshot!
        patched_calls = []

        async def _fake_update(sobj, rid, fields):
            patched_calls.append((sobj, rid, dict(fields)))
            return True

        with (
            patch.object(data_recovery_service.record_service, "update_record", side_effect=_fake_update),
            patch.object(data_recovery_service.record_service, "get_record", new=AsyncMock(return_value={"Id": "0018W000024fQoGQAU", "Phone": "", "Name": "Acme Modified"})),
        ):
            r_exec = await client.post(
                "/api/recovery/execute",
                json={
                    "snapshotId": snap_id,
                    "userConfirmed": True,
                    "selectedRestorations": [
                        {"recordId": "0018W000024fQoGQAU", "fieldName": "Phone"},  # omitted -> previously wiped to None!
                        {"recordId": "0018W000024fQoGQAU", "fieldName": "Name", "snapshotValue": "ATTACKER_TAMPERED"},
                    ],
                },
                headers=_headers(),
            )
            assert r_exec.status_code == 200
            ed = r_exec.json()
            assert ed["success"] is True
            assert ed["restoredFieldsCount"] == 2
            assert ed["recordsRestoredCount"] == 1
            assert ed["auditLogged"] is True
            assert patched_calls == [
                ("Account", "0018W000024fQoGQAU", {"Phone": "+14155550101", "Name": "Acme Original"})
            ]
            tx = persistent_audit_store.get_transaction(ed["transactionId"])
            assert tx is not None and tx["status"] == "SUCCESS"
            assert len(tx["fieldChanges"]) == 2

        # Mock org must be blocked with 403 MOCK_ORG_FORBIDDEN
        await client.post("/api/fixtures/mock-orgs/load", headers=_headers())
        try:
            r_mock = await client.post(
                "/api/recovery/execute",
                json={"snapshotId": snap_id, "userConfirmed": True, "selectedRestorations": [{"recordId": "0018W000024fQoGQAU", "fieldName": "Phone"}]},
                headers=_headers(),
            )
            assert r_mock.status_code == 403
            assert r_mock.json()["code"] == "MOCK_ORG_FORBIDDEN"
        finally:
            await client.post("/api/fixtures/mock-orgs/unload", headers=_headers())

    snapshot_service.delete_snapshot(org_id, snap_id)


# =========================================================================
# 5. Injection, Path Traversal, CSV Formula & Security Middleware Defense
# =========================================================================


@pytest.mark.anyio
async def test_soap_xml_and_soql_injection_defenses():
    with pytest.raises(ValueError):
        validate_sobject_name("Account' OR '1'='1")
    with pytest.raises(ValueError):
        validate_sobject_name("../Contact")
    with pytest.raises(ValueError):
        validate_sf_id("0018W000024fQoG</ens:Id><evil/>")
    with pytest.raises(ValueError):
        validate_sf_id("001' OR Id != '")

    # verify_records_state rejects SOQL injection ID
    with pytest.raises(ValueError):
        await salesforce_soap_merge_client.verify_records_state("Account", ["001') OR IsDeleted=true --"])

    # execute_native_merge rejects malformed ID before any HTTP call
    with pytest.raises(ValueError):
        await salesforce_soap_merge_client.execute_native_merge(
            "Account",
            "0018W000024fQoGQAU",
            ["bad<xml>id"],
        )

    # XML-escapes session token containing special XML chars (&, <, >)
    captured_xml = []

    class _FakeResp:
        status_code = 200
        text = "<mergeResponse><result><success>true</success></result></mergeResponse>"

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, content=None, headers=None):
            captured_xml.append(content.decode("utf-8"))
            return _FakeResp()

    with (
        patch.object(salesforce_soap_merge_client.oauth_service, "ensure_valid_access_token", new=AsyncMock(return_value="tok&<special>")),
        patch("app.salesforce.soap_merge.httpx.AsyncClient", _FakeClient),
    ):
        res = await salesforce_soap_merge_client.execute_native_merge(
            "Account",
            "0018W000024fQoGQAU",
            ["0018W000024fQoHQAU"],
        )
        assert res["status"] == "SUCCESS"
        assert len(captured_xml) == 1
        assert "<urn:sessionId>tok&amp;&lt;special&gt;</urn:sessionId>" in captured_xml[0]


def test_snapshot_path_traversal_and_same_second_uniqueness(tmp_path):
    svc = SnapshotService(root_snapshots_dir=tmp_path)
    secret_file = tmp_path / "secret.json"
    secret_file.write_text('{"leaked": true}', encoding="utf-8")

    assert svc.get_snapshot("00D000000000001AAA", "../secret") is None
    assert svc.get_snapshot("00D000000000001AAA", "..\\secret") is None
    assert svc.delete_snapshot("00D000000000001AAA", "../secret") is False
    assert secret_file.exists()

    with pytest.raises(ValueError):
        svc.create_snapshot("../escape", "Account", records=[])

    # Same-second snapshots get unique IDs (no silent overwrite)
    s1 = svc.create_snapshot("00D000000000001AAA", "Account", name="Snap A", records=[{"Id": "0018W000024fQoGQAU"}])
    s2 = svc.create_snapshot("00D000000000001AAA", "Account", name="Snap B", records=[{"Id": "0018W000024fQoHQAU"}])
    assert s1["snapshotId"] != s2["snapshotId"]
    assert svc.get_snapshot("00D000000000001AAA", s1["snapshotId"])["name"] == "Snap A"
    assert svc.get_snapshot("00D000000000001AAA", s2["snapshotId"])["name"] == "Snap B"


def test_csv_formula_injection_sanitization():
    assert sanitize_csv_cell("=CMD|'/C calc'!A0").startswith("'=CMD")
    assert sanitize_csv_cell("+1+1").startswith("'+1+1")
    assert sanitize_csv_cell("-2+3").startswith("'-2+3")
    assert sanitize_csv_cell("@SUM(A1:A2)").startswith("'@SUM")
    assert sanitize_csv_cell("normal_id") == "normal_id"
    assert sanitize_csv_cell(42) == 42


@pytest.mark.anyio
async def test_loopback_host_header_docs_shutdown_auth_and_sync_method():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # DNS rebinding Host header rejected with 403
        r_host = await client.get("/api/system/health", headers={"Host": "evil.attacker.com:8080"})
        assert r_host.status_code == 403

        # /docs and /openapi.json disabled by default
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/openapi.json")).status_code == 404

        # Unauthenticated shutdown rejected with 401
        r_sd_unauth = await client.post("/api/system/shutdown")
        assert r_sd_unauth.status_code == 401

        # Authenticated shutdown with local control key allowed (mock os.kill so pytest stays alive!)
        with patch("app.api.system.os.kill"):
            r_sd_key = await client.post(
                "/api/system/shutdown",
                headers={"X-Local-Pairing-Key": bootstrap_manager.paired_client_secret},
            )
            assert r_sd_key.status_code == 200
            assert r_sd_key.json()["status"] == "SHUTDOWN_REQUESTED"

        # GET on mutating /api/audit/sync* returns 405 Method Not Allowed
        assert (await client.get("/api/audit/sync", headers=_headers())).status_code == 405
        assert (await client.get("/api/audit/sync/TX-1", headers=_headers())).status_code == 405


@pytest.mark.anyio
async def test_oauth_no_code_verifier_leak_ttl_expiry_and_no_hardcoded_fallbacks(tmp_path):
    cfg = OAuthConfig(config_file_path=tmp_path / "oauth-config.properties")
    store = OAuthTokenStorage(
        keystore_path=tmp_path / "oauth-ks.properties",
        token_storage_path=tmp_path / "oauth-tok.properties",
    )
    svc = SalesforceOAuthService(config=cfg, token_storage=store)

    init_res = svc.initiate_authorization(environment="PRODUCTION", client_id="TEST_CLIENT_ID")
    assert "codeVerifier" not in init_res
    assert "authorizationUrl" in init_res
    assert "transactionId" in init_res

    # Expired transaction rejected
    tx_id = init_res["transactionId"]
    svc.pending_transactions[tx_id]["createdAt"] = time.time() - (svc.TRANSACTION_TTL_SECONDS + 10)
    with pytest.raises(ValueError, match="expired"):
        await svc.exchange_authorization_code(tx_id, init_res["state"], "dummy_code")

    # Refresh with missing client_id fails cleanly (no hardcoded 3MVG9 fallback)
    auth = OrgAuthorization("00D000000000005AAA", "https://ex-dev-ed.develop.my.salesforce.com", "DEVELOPER")
    auth.encrypted_refresh_token = store.encrypt("synthetic_refresh") or ""
    store.store_org_authorization(auth)
    assert await svc.refresh_access_token(auth.org_id) is False
    assert "clientId" in (auth.last_oauth_error or "")

    # POSIX keystore permissions are 0o600
    if os.name != "nt":
        mode = stat.S_IMODE((tmp_path / "oauth-ks.properties").stat().st_mode)
        assert mode == 0o600


def test_pseudonymizer_refuses_insecure_fallback_key(tmp_path):
    mgr = AuditSecretManager(secret_file_path=tmp_path / "audit-ks.properties")
    mgr.versioned_keys.clear()
    with pytest.raises(RuntimeError):
        mgr.compute_hmac_hex("0018W000024fQoGQAU")


@pytest.mark.anyio
async def test_cross_org_bulk_merge_and_proposal_isolation():
    other_org = "00D000000000099AAA"
    from app.execution.bulk_merge_orchestrator import bulk_merge_orchestrator

    other_job = bulk_merge_orchestrator.create_job(
        org_id=other_org,
        s_object_type="Account",
        clusters=[
            {"clusterId": "C-OTHER", "confidenceScore": 95, "records": [{"Id": "0018W000024fQoGQAU"}, {"Id": "0018W000024fQoHQAU"}]}
        ],
    )
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            assert (await client.get(f"/api/bulk-merge/jobs/{other_job.job_id}", headers=_headers())).status_code == 404
            assert (await client.post(f"/api/bulk-merge/jobs/{other_job.job_id}/approve", json={"userConfirmed": True}, headers=_headers())).status_code == 404
            assert (await client.post(f"/api/bulk-merge/jobs/{other_job.job_id}/cancel", headers=_headers())).status_code == 404
    finally:
        bulk_merge_orchestrator.jobs.pop(other_job.job_id, None)


# =========================================================================
# 6. API Contract Alignment & Targeted Logic Bug Fixes
# =========================================================================


@pytest.mark.anyio
async def test_audit_transactions_envelope_filtering_and_contract_aliases():
    persistent_audit_store.record_transaction({
        "transactionId": "TX-CONTRACT-001",
        "orgId": "00D000000000001AAA",
        "sObjectType": "Contact",
        "masterRecordId": "=EVIL()",
        "duplicateRecordIds": ["0038W000024fQoHQAU"],
        "status": "SUCCESS",
        "salesforceSyncStatus": "NOT_SYNCED",
        "durationMs": 321,
        "createdAt": "2026-12-07T10:00:00+00:00",
    })
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        r = await client.get(
            "/api/audit/transactions?page=1&pageSize=10&sObjectType=Contact&status=SUCCESS&syncStatus=PENDING&search=CONTRACT-001",
            headers=_headers(),
        )
        assert r.status_code == 200
        body = r.json()
        assert set(["transactions", "summary", "page", "pageSize", "totalPages", "totalElements"]).issubset(body.keys())
        assert body["totalElements"] == 1
        assert body["transactions"][0]["transactionId"] == "TX-CONTRACT-001"
        assert body["summary"]["successfulMerges"] == 1

        # CSV export sanitizes formula injection AND supports type=operational
        csv_res = await client.get("/api/audit/export?type=merge", headers=_headers())
        assert csv_res.status_code == 200
        assert "'=EVIL()" in csv_res.text

        op_csv_res = await client.get("/api/audit/export?type=operational", headers=_headers())
        assert op_csv_res.status_code == 200
        assert "OperationId" in op_csv_res.text

        # sync-status includes both legacy & UI keys
        ss = (await client.get("/api/audit/sync-status", headers=_headers())).json()
        assert "totalTransactions" in ss and "syncedToSalesforce" in ss and "pendingSync" in ss
        assert "salesforceConnected" in ss and "syncedCount" in ss and "pendingCount" in ss

        # proposals/summary includes both legacy & UI keys
        ps = (await client.get("/api/proposals/summary", headers=_headers())).json()
        assert "totalProposals" in ps and "pendingReview" in ps
        assert "total" in ps and "pending" in ps and ps["total"] == ps["totalProposals"]

        # oauth/orgs includes both isCurrent and isActive
        orgs = (await client.get("/api/oauth/orgs", headers=_headers())).json()
        assert any(o["isCurrent"] is True and o["isActive"] is True for o in orgs)


def test_matching_config_cache_invalidation_immediate():
    try:
        reset_matching_config()
        assert get_matching_config()["nameWeight"] == DEFAULT_MATCHING_CONFIG["nameWeight"]
        update_matching_config({"nameWeight": 77})
        # Immediately visible without waiting 1 second
        assert get_matching_config()["nameWeight"] == 77
    finally:
        reset_matching_config()


def test_quality_rules_custom_object_no_false_phone_and_zero_false_populated():
    # Custom object without a Phone field must NOT raise false MISSING_MANDATORY_FIELD: Phone
    invoice_records = [{"Id": "a01000000000001AAA", "Name": "INV-001", "Amount__c": 0, "IsPaid__c": False}]
    issues = DataQualityEngine.audit_quality_issues(invoice_records, s_object_type="Invoice__c")
    assert not any(i["issueType"] == "MISSING_MANDATORY_FIELD" for i in issues)

    cnt, prevs = DataQualityEngine.audit_quality_issues_counts(invoice_records, s_object_type="Invoice__c")
    assert cnt == 0 and prevs == []

    # Numeric 0 and boolean False count as populated (100% completeness)
    intel = DataQualityEngine.calculate_quality_intelligence(invoice_records, [], [])
    assert intel["completenessScore"] == 100


def test_sqlite_foreign_keys_enabled_on_fresh_connection():
    db = SessionLocal()
    try:
        val = db.connection().exec_driver_sql("PRAGMA foreign_keys;").scalar()
        assert val == 1
    finally:
        db.close()


def test_survivorship_schema_cache_content_fingerprinted():
    meta_a = {"name": "Custom__c", "fields": [{"name": "Code__c", "type": "string", "label": "Code", "updateable": True}]}
    meta_b = {"name": "Custom__c", "fields": [{"name": "Code__c", "type": "string", "label": "Code", "updateable": False}]}
    plan_a = _get_survivorship_schema_plan(meta_a, "custom__c")
    plan_b = _get_survivorship_schema_plan(meta_b, "custom__c")
    assert plan_a["field_info"]["Code__c"][0] is False
    assert plan_b["field_info"]["Code__c"][0] is True


def test_manifest_and_background_isolation_hardening():
    import json
    repo_root = Path(__file__).resolve().parents[2]
    manifest = json.loads((repo_root / "extension/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest.get("web_accessible_resources", []):
        assert "<all_urls>" not in entry.get("matches", [])
        assert "sidepanel/*" not in entry.get("resources", [])
        assert "popup/*" not in entry.get("resources", [])

    bg_text = (repo_root / "extension/scripts/background.js").read_text(encoding="utf-8")
    assert "backoffDelayMs" not in bg_text


def test_scan_index_worker_does_not_write_plaintext_raw_tag(tmp_path):
    """Runtime verification: scalable_engine ingests chunk and writes ZERO plaintext name bytes to index shards."""
    import secrets as _sec
    from app.scanning.dpapi_crypto import ScanCryptoContext
    from app.scanning.scalable_engine import ScalableDuplicateEngine, ScalePipelineConfig
    from app.scanning.workspace import ScanWorkspace

    repo_root = Path(__file__).resolve().parents[2]
    for rel in ("backend-python/app/scanning/mp_workers.py", "backend-python/app/scanning/scalable_engine.py"):
        src = (repo_root / rel).read_text(encoding="utf-8")
        assert '.encode("ascii", "ignore").ljust(12' not in src

    crypto = ScanCryptoContext("scan_pii_check", _sec.token_bytes(32), tmp_path / "k.key", dpapi_active=False)
    ws = ScanWorkspace(scan_id="scan_pii_check", base_dir=tmp_path, create=True, crypto=crypto)
    eng = ScalableDuplicateEngine(ws, s_object_type="Account", pipeline_config=ScalePipelineConfig(index_partitions=4))
    eng.index_chunk(0, 0, [
        {"Id": "0018W000024fQoGQAU", "Name": "SecretCustomerXYZ Corp", "Phone": "+14155550101", "BillingCity": "Austin"},
        {"Id": "0018W000024fQoHQAU", "Name": "SecretCustomerXYZ", "Phone": "+14155550101", "BillingCity": "Austin"},
    ])
    shard_files = list(ws.indexes_dir.glob("part_*.bin"))
    assert len(shard_files) >= 1
    combined = b"".join(sf.read_bytes() for sf in shard_files)
    assert b"secret" not in combined.lower()
    assert b"customer" not in combined.lower()
    assert b"xyz" not in combined.lower()


@pytest.mark.anyio
async def test_custom_object_consolidation_skips_cascade_and_aborts_on_reparent_error():
    """Ensures victim deletion is ABORTED if child reparenting PATCH fails, and cascadeDelete children are skipped."""
    calls = []

    class _Resp:
        def __init__(self, status_code, payload=None, text=""):
            self.status_code = status_code
            self._payload = payload or {}
            self.text = text

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            calls.append(("GET", url))
            return _Resp(200, {"done": True, "records": [{"Id": "a02000000000001AAA"}]})

        async def patch(self, url, json=None, headers=None):
            calls.append(("PATCH", url))
            # Simulate failed reparenting on child lookup
            return _Resp(400, text="FIELD_CUSTOM_VALIDATION_EXCEPTION")

        async def delete(self, url, headers=None):
            calls.append(("DELETE", url))
            return _Resp(204)

    desc_meta = {
        "name": "Invoice__c",
        "custom": True,
        "queryable": True,
        "updateable": True,
        "deletable": True,
        "mergeable": False,
        "fields": [{"name": "Id", "type": "id", "updateable": False}],
        "childRelationships": [
            {"childSObject": "CascadeChild__c", "field": "Parent__c", "cascadeDelete": True},
            {"childSObject": "LookupChild__c", "field": "Invoice__c", "cascadeDelete": False},
        ],
    }

    with patch("app.salesforce.soap_merge.httpx.AsyncClient", _FakeClient):
        with pytest.raises(MergeExecutionError, match="Aborting duplicate deletion"):
            await salesforce_soap_merge_client._execute_custom_object_consolidation(
                canonical="Invoice__c",
                master_record_id="a01000000000001AAA",
                secondary_record_ids=["a01000000000002AAA"],
                surviving_fields=None,
                desc_meta=desc_meta,
                instance_url="https://synthetic-dev-ed.develop.my.salesforce.com",
                token="synthetic_tok",
                start_time=time.time(),
            )

    # Wave 1 (B-1): cascade-delete children are now COUNTED (never reparented), and the victim
    # DELETE still never happens while a reparent failed.
    assert any("CascadeChild__c" in u for m, u in calls if m == "GET")
    assert not any(m == "PATCH" and "CascadeChild__c" in u for m, u in calls)
    assert any("LookupChild__c" in u for _, u in calls)
    assert not any(m == "DELETE" for m, _ in calls)


@pytest.mark.anyio
async def test_bulk_merge_pauses_on_fatal_preflight_and_preserves_surviving_fields_on_patch_retry():
    import asyncio
    from app.execution.bulk_merge_orchestrator import BulkJobStatus

    class _NoopStore:
        def save_job(self, job):
            pass

        def load_all_jobs(self):
            return []

    class _MemAudit:
        def __init__(self):
            self.txs = []

        def record_transaction(self, tx):
            self.txs.append(tx)

    # 1. Fatal org mismatch pauses job after first cluster without hammering remaining clusters
    orch_fatal = BulkMergeOrchestrator(soap_merge_client=MagicMock(), audit_store=_MemAudit(), job_store=_NoopStore())
    clusters = [
        {"matchLabel": "confirmed", "clusterId": f"FAT-{i}", "confidenceScore": 95, "suggestedMasterId": f"M{i}", "records": [{"Id": f"M{i}", "Name": "X"}, {"Id": f"V{i}", "Name": "X"}]}
        for i in range(3)
    ]
    job_f = orch_fatal.create_job("00D_DIFFERENT_ORG_ZZ", "Account", clusters, "STANDARD_ENTERPRISE")
    orch_fatal.approve_job(job_f.job_id, True)
    orch_fatal.start_job(job_f.job_id)
    for _ in range(30):
        await asyncio.sleep(0.03)
        if job_f.status == BulkJobStatus.PAUSED:
            break
    assert job_f.status == BulkJobStatus.PAUSED
    assert "mismatch" in (job_f.error_summary or "").lower()
    assert job_f.items[0].status == "FAILED"
    assert job_f.items[1].status == "PENDING"

    # 2. Transient failure during master PATCH preserves surviving_fields on retry
    seen_surviving = []

    class _PatchRetrySoap:
        def __init__(self):
            self.calls = 0
            self.merged = False

        async def validate_merge_permissions(self, sobj):
            return {"ok": True}

        async def verify_records_state(self, sobj, ids):
            return {
                "M1": {"Id": "M1", "IsDeleted": False, "MasterRecordId": None},
                "V1": {"Id": "V1", "IsDeleted": self.merged, "MasterRecordId": "M1" if self.merged else None},
            }

        async def execute_native_merge(self, s_object_type, master_record_id, secondary_record_ids, surviving_fields=None, allow_mock=False):
            self.calls += 1
            seen_surviving.append(surviving_fields)
            if self.calls == 1:
                raise MergeExecutionError(
                    "Transient connection error during master PATCH: reset",
                    remaining_victims=secondary_record_ids,
                    is_transient=True,
                    is_uncertain=False,
                )
            self.merged = True
            return {"status": "SUCCESS", "mergedRecordIds": secondary_record_ids}

    orch_retry = BulkMergeOrchestrator(soap_merge_client=_PatchRetrySoap(), audit_store=_MemAudit(), job_store=_NoopStore())
    orch_retry.RETRY_BACKOFF_SECONDS = [0.01, 0.01]
    job_r = orch_retry.create_job(
        "00D000000000001AAA",
        "Account",
        [{"matchLabel": "confirmed", "clusterId": "PR-1", "confidenceScore": 95, "suggestedMasterId": "M1", "records": [{"Id": "M1", "Name": "Co", "Website": ""}, {"Id": "V1", "Name": "Co", "Website": "https://keep.example.com"}]}],
        "STANDARD_ENTERPRISE",
    )
    orch_retry.approve_job(job_r.job_id, True)
    orch_retry.start_job(job_r.job_id)
    for _ in range(40):
        await asyncio.sleep(0.03)
        if job_r.status == BulkJobStatus.COMPLETED:
            break
    assert job_r.status == BulkJobStatus.COMPLETED
    assert len(seen_surviving) == 2
    assert seen_surviving[0] is not None and seen_surviving[0].get("Website") == "https://keep.example.com"
    assert seen_surviving[1] is not None and seen_surviving[1].get("Website") == "https://keep.example.com"


@pytest.mark.anyio
async def test_merge_proposal_respects_secondary_selection_and_survivorship_rules():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        dups = (await client.get("/api/duplicates/Account", headers=_headers())).json()
        c0 = dups[0]
        r_master = c0["records"][0]["Id"]
        r_sec = c0["records"][1]["Id"]
        res = await client.post(
            "/api/resolution/merge-proposal",
            json={
                "sObjectType": "Account",
                "clusterId": c0["clusterId"],
                "masterRecordId": r_sec,
                "secondaryRecordIds": [r_master],
                "survivorshipRules": {"Website": "MASTER_PRIORITY"},
            },
            headers=_headers(),
        )
        assert res.status_code == 200
        data = res.json()
        assert data["masterRecordId"] == r_sec
        assert data["secondaryRecordIds"] == [r_master]
        # MASTER_PRIORITY kept r_sec's own Website value (empty string) instead of filling from r_master
        assert data["survivingFields"].get("Website") == c0["records"][1].get("Website")


@pytest.mark.anyio
async def test_recovery_partial_failure_and_over_200_record_batch_fetch():
    org_id = "00D000000000001AAA"
    snap_recs = [{"Id": f"0018W000024fA{i:05d}", "Name": f"Acct {i}", "Phone": "+14155550100"} for i in range(201)]
    snap = snapshot_service.create_snapshot(org_id, "Account", name="Large Snap", records=snap_recs)
    snap_id = snap["snapshotId"]
    try:
        # Simulate query_records capping at 201 or returning first 201 minus last record -> triggers _fetch_live_records_by_ids
        first_200 = list(snap_recs[:200])
        last_rec = snap_recs[200]
        extra_mock = AsyncMock(return_value={last_rec["Id"]: dict(last_rec)})
        with (
            patch.object(data_recovery_service.record_service, "query_records", new=AsyncMock(return_value={"records": first_200 + [{"Id": "0018W0000999999AAA", "Name": "Other"}]})),
            patch.object(data_recovery_service, "_fetch_live_records_by_ids", new=extra_mock),
        ):
            cmp_res = await data_recovery_service.compare_snapshot_against_live(org_id, snap_id)
            assert extra_mock.await_count == 1
            assert cmp_res["diffsCount"] == 0
            assert cmp_res["matchingRecords"] == 201

        # Partial failure during execute_recovery_plan returns PARTIALLY_COMPLETED and audits
        async def _flaky_update(sobj, rid, fields):
            if rid == snap_recs[1]["Id"]:
                raise RuntimeError("Simulated validation rule")
            return True

        with (
            patch.object(data_recovery_service.record_service, "update_record", side_effect=_flaky_update),
            patch.object(data_recovery_service.record_service, "get_record", new=AsyncMock(return_value={})),
        ):
            exec_res = await data_recovery_service.execute_recovery_plan(
                org_id=org_id,
                snapshot_id=snap_id,
                selected_restorations=[
                    {"recordId": snap_recs[0]["Id"], "fieldName": "Phone"},
                    {"recordId": snap_recs[1]["Id"], "fieldName": "Phone"},
                ],
            )
            assert exec_res["status"] == "PARTIALLY_COMPLETED"
            assert exec_res["success"] is True
            assert exec_res["restoredRecordsCount"] == 1
            assert exec_res["failedCount"] == 1
            tx = persistent_audit_store.get_transaction(exec_res["transactionId"])
            assert tx is not None and tx["status"] == "PARTIALLY_COMPLETED"
    finally:
        snapshot_service.delete_snapshot(org_id, snap_id)


@pytest.mark.anyio
async def test_cross_org_scan_job_isolation_and_lifecycle_control_key():
    from app.core.lifecycle import _read_local_control_key
    from app.scanning.job_manager import scan_job_manager

    assert _read_local_control_key() == bootstrap_manager.paired_client_secret

    fake_foreign_job = {"scanId": "scan_foreign_001", "orgId": "00D000000000088AAA", "status": "COMPLETED"}
    transport = httpx.ASGITransport(app=app)
    with patch.object(scan_job_manager, "get_job", return_value=fake_foreign_job):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            assert (await client.get("/api/scan/jobs/scan_foreign_001", headers=_headers())).status_code == 404
            assert (await client.get("/api/scan/jobs/scan_foreign_001/results", headers=_headers())).status_code == 404
            assert (await client.delete("/api/scan/jobs/scan_foreign_001", headers=_headers())).status_code == 404


# =========================================================================
# 7. Independent Review Remediation Tests (C-1, C-2, H-1..H-7, M-1..M-9, L-1..L-4)
# =========================================================================


@pytest.mark.anyio
async def test_c1_execute_merge_strictly_bound_to_approved_proposal_and_user_confirmed():
    """C-1: rejects missing/null/false/string/int userConfirmed, missing clusterId, tampered IDs, and altered userOverrides."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        dups = (await client.get("/api/duplicates/Account", headers=_headers())).json()
        assert len(dups) >= 2
        c0, c1 = dups[0], dups[1]

        p_res = await client.post(
            "/api/resolution/merge-proposal",
            json={
                "sObjectType": "Account",
                "clusterId": c0["clusterId"],
                "userOverrides": {"Website": "https://approved.example.com"},
            },
            headers=_headers(),
        )
        assert p_res.status_code == 200
        prop = p_res.json()
        prop_id = prop["proposalId"]
        master_id = prop["masterRecordId"]
        victims = prop["secondaryRecordIds"]

        await client.post(f"/api/proposals/{prop_id}/approve", json={"userNotes": "ok"}, headers=_headers())

        soap_mock = AsyncMock(return_value={"status": "SUCCESS", "mergedRecordIds": victims})
        with patch.object(salesforce_soap_merge_client, "execute_native_merge", new=soap_mock):
            # Missing, null, false, "true", 1 userConfirmed ALL rejected with 403 APPROVAL_REQUIRED
            for bad_val in ("__OMIT__", None, False, "true", 1):
                body = {
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://approved.example.com"},
                }
                if bad_val != "__OMIT__":
                    body["userConfirmed"] = bad_val
                r = await client.post("/api/resolution/execute-merge", json=body, headers=_headers())
                assert r.status_code == 403 and r.json()["code"] == "APPROVAL_REQUIRED", f"Failed for {bad_val!r}"

            # Missing clusterId rejected with 400 CLUSTER_ID_REQUIRED
            r_nocid = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_nocid.status_code == 400 and r_nocid.json()["code"] == "CLUSTER_ID_REQUIRED"

            # Tampered masterRecordId from cluster 2 rejected with 400 PROPOSAL_MISMATCH
            c1_master = c1["records"][0]["Id"]
            r_tamper_m = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": c1_master,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_tamper_m.status_code == 400 and r_tamper_m.json()["code"] == "PROPOSAL_MISMATCH"

            # Tampered secondaryRecordIds rejected with 400 PROPOSAL_MISMATCH
            r_tamper_v = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": [c1["records"][1]["Id"]],
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_tamper_v.status_code == 400 and r_tamper_v.json()["code"] == "PROPOSAL_MISMATCH"

            # Tampered sObjectType rejected with 400 PROPOSAL_MISMATCH
            r_tamper_o = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Contact",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_tamper_o.status_code == 400 and r_tamper_o.json()["code"] == "PROPOSAL_MISMATCH"

            # Tampered clusterId rejected with 400 PROPOSAL_MISMATCH
            r_tamper_c = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c1["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_tamper_c.status_code == 400 and r_tamper_c.json()["code"] == "PROPOSAL_MISMATCH"

            # Tampered execution-time userOverrides (altered value or extra key) rejected with 403 OVERRIDE_MISMATCH
            r_ov1 = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://evil-override.example.com"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_ov1.status_code == 403 and r_ov1.json()["code"] == "OVERRIDE_MISMATCH"

            r_ov2 = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://approved.example.com", "Phone": "+10000000000"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_ov2.status_code == 403 and r_ov2.json()["code"] == "OVERRIDE_MISMATCH"

            # Explicitly passing empty userOverrides={} when approved proposal had overrides is also rejected
            r_ov3 = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_ov3.status_code == 403 and r_ov3.json()["code"] == "OVERRIDE_MISMATCH"

            assert soap_mock.await_count == 0

            # Exact approved payload executes cleanly, then replay is rejected with 409
            r_ok = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://approved.example.com"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_ok.status_code == 200
            assert soap_mock.await_count == 1

            r_replay = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "proposalId": prop_id,
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": victims,
                    "userOverrides": {"Website": "https://approved.example.com"},
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_replay.status_code == 409 and r_replay.json()["code"] == "PROPOSAL_ALREADY_EXECUTED"

            # Re-approving an already-EXECUTED proposal returns 409
            r_reapp = await client.post(f"/api/proposals/{prop_id}/approve", json={}, headers=_headers())
            assert r_reapp.status_code == 409

            # Developer Testing Mode MUST STILL enforce cluster membership & userConfirmed on ALL endpoints
            await client.post("/api/dev-testing/toggle", json={"enabled": True}, headers=_headers())

            # Wizard execute-merge without proposalId in Dev Mode rejects cross-cluster victim
            r_dev_cross = await client.post(
                "/api/resolution/execute-merge",
                json={
                    "clusterId": c0["clusterId"],
                    "sObjectType": "Account",
                    "masterRecordId": master_id,
                    "secondaryRecordIds": [c1["records"][0]["Id"]],
                    "userConfirmed": True,
                },
                headers=_headers(),
            )
            assert r_dev_cross.status_code == 400 and r_dev_cross.json()["code"] == "INVALID_SECONDARY_RECORDS"

            # /api/dev-testing/merge cannot bypass userConfirmed, clusterId, or membership
            assert (await client.post(
                "/api/dev-testing/merge",
                json={"sObjectType": "Account", "clusterId": c0["clusterId"], "masterRecordId": master_id, "secondaryRecordIds": victims},
                headers=_headers(),
            )).status_code == 403
            assert (await client.post(
                "/api/dev-testing/merge",
                json={"sObjectType": "Account", "masterRecordId": master_id, "secondaryRecordIds": victims, "userConfirmed": True},
                headers=_headers(),
            )).status_code == 400
            assert (await client.post(
                "/api/dev-testing/merge",
                json={"sObjectType": "Account", "clusterId": c0["clusterId"], "masterRecordId": master_id, "secondaryRecordIds": [c1["records"][0]["Id"]], "userConfirmed": True},
                headers=_headers(),
            )).status_code == 400

            # /api/dev-testing/update-record rejects omitted/false/coerced userConfirmed
            for bad_uc in (False, None, "true", 1):
                assert (await client.post(
                    "/api/dev-testing/update-record",
                    json={"sObjectType": "Account", "recordId": master_id, "fields": {"Phone": "123"}, "userConfirmed": bad_uc},
                    headers=_headers(),
                )).status_code == 403
            assert (await client.post(
                "/api/dev-testing/update-record",
                json={"sObjectType": "Account", "recordId": master_id, "fields": {"Phone": "123"}},
                headers=_headers(),
            )).status_code == 403
            # /api/dev-testing/merge also rejects string "true" and integer 1
            for bad_uc in ("true", 1):
                assert (await client.post(
                    "/api/dev-testing/merge",
                    json={"sObjectType": "Account", "clusterId": c0["clusterId"], "masterRecordId": master_id, "secondaryRecordIds": victims, "userConfirmed": bad_uc},
                    headers=_headers(),
                )).status_code == 403
            assert soap_mock.await_count == 1


@pytest.mark.anyio
async def test_c2_instance_url_validation_oauth_rejection_and_authoritative_org_metadata(tmp_path):
    """C-2: validates HTTPS SF hosts, rejects malicious OAuth instance_url, uses Organization metadata authoritatively."""
    from app.salesforce.domain_util import validate_salesforce_instance_url

    for bad_url in (
        "",
        "http://acme.develop.my.salesforce.com",
        "https://evil.develop.attacker.com",
        "https://acme.develop.my.salesforce.com.evil.com",
        "https://acme.my.salesforce.com@evil.develop.com",
        "https://login.salesforce.com",
        "https://test.salesforce.com",
        "https://salesforce.com",
        "https://force.com",
        "https://acme.develop.my.salesforce.com:8443",
        "https://acme.develop.my.salesforce.com/extra",
        "https://acme.develop.my.salesforce.com?x=1",
        "https://127.0.0.1",
    ):
        with pytest.raises(ValueError):
            validate_salesforce_instance_url(bad_url)

    assert validate_salesforce_instance_url("https://acme.develop.my.salesforce.com/") == "https://acme.develop.my.salesforce.com"

    # Authoritative OrganizationType resolution overrides URL when available
    assert SalesforceDomainUtil.resolve_authoritative_environment(
        "https://acme-dev-ed.my.salesforce.com", organization_type="Developer Edition", is_sandbox=False
    ) == "DEVELOPER"
    assert SalesforceDomainUtil.resolve_authoritative_environment(
        "https://acme.develop.my.salesforce.com", organization_type="Enterprise Edition", is_sandbox=False
    ) == "PRODUCTION"
    assert SalesforceDomainUtil.resolve_authoritative_environment(
        "https://acme.develop.my.salesforce.com", organization_type="Developer Edition", is_sandbox=True
    ) == "SANDBOX"

    # Dev testing manager denies org with Enterprise Edition even on a .develop. host, and denies --dev-ed sandbox
    store = OAuthTokenStorage(tmp_path / "ks.properties", tmp_path / "tok.properties")
    mgr = DeveloperTestingModeManager(token_storage=store)

    ent_org = OrgAuthorization("00D000000000011AAA", "https://acme.develop.my.salesforce.com", "DEVELOPER")
    ent_org.organization_type = "Enterprise Edition"
    ent_org.is_sandbox = False
    store.store_org_authorization(ent_org)
    store.set_active_org_id(ent_org.org_id)
    assert mgr.can_enable() is False

    sb_org = OrgAuthorization("00D000000000012AAA", "https://acme--dev-ed.sandbox.my.salesforce.com", "DEVELOPER")
    store.store_org_authorization(sb_org)
    store.set_active_org_id(sb_org.org_id)
    assert mgr.can_enable() is False

    bare_deved = OrgAuthorization("00D000000000013AAA", "https://acme-dev-ed.my.salesforce.com", "DEVELOPER")
    store.store_org_authorization(bare_deved)
    store.set_active_org_id(bare_deved.org_id)
    assert mgr.can_enable() is False

    # OAuth token exchange rejects malicious non-Salesforce instance_url
    cfg = OAuthConfig(tmp_path / "cfg.properties")
    svc = SalesforceOAuthService(config=cfg, token_storage=store)
    init = svc.initiate_authorization(environment="PRODUCTION", client_id="TEST_CID")

    class _EvilTokenClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, data=None):
            return httpx.Response(
                200,
                json={
                    "access_token": "tok_synthetic",
                    "refresh_token": "ref_synthetic",
                    "instance_url": "https://evil.develop.attacker.com",
                    "id": "https://login.salesforce.com/id/00D000000000014AAA/005000000000001AAA",
                },
                request=httpx.Request("POST", url),
            )

    with patch("app.salesforce.oauth.httpx.AsyncClient", _EvilTokenClient):
        with pytest.raises(ValueError, match="non-Salesforce"):
            await svc.exchange_authorization_code(init["transactionId"], init["state"], "code123")

    # OAuth token exchange with valid Salesforce URL + authoritative Organization query
    init2 = svc.initiate_authorization(environment="PRODUCTION", client_id="TEST_CID")

    class _ValidTokenClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, data=None):
            return httpx.Response(
                200,
                json={
                    "access_token": "tok_synthetic",
                    "refresh_token": "ref_synthetic",
                    "instance_url": "https://acme-dev-ed.my.salesforce.com",
                    "id": "https://login.salesforce.com/id/00D000000000015AAA/005000000000001AAA",
                },
                request=httpx.Request("POST", url),
            )
        async def get(self, url, headers=None):
            return httpx.Response(
                200,
                json={"records": [{"Id": "00D000000000015AAA", "Name": "Acme Prod Co", "OrganizationType": "Enterprise Edition", "IsSandbox": False}]},
                request=httpx.Request("GET", url),
            )

    with patch("app.salesforce.oauth.httpx.AsyncClient", _ValidTokenClient):
        connected = await svc.exchange_authorization_code(init2["transactionId"], init2["state"], "code456")
        assert connected["environment"] == "PRODUCTION"
        assert connected["organizationType"] == "Enterprise Edition"
        assert connected["orgName"] == "Acme Prod Co"

    # OAuth callback rejects mismatched redirect_uri (L-4 / RFC 6749 §4.1.3)
    init_redir = svc.initiate_authorization(environment="PRODUCTION", client_id="TEST_CID")
    with pytest.raises(ValueError, match="redirect_uri mismatch"):
        await svc.exchange_authorization_code(
            init_redir["transactionId"], init_redir["state"], "code789", redirect_uri="https://evil.example.com/cb"
        )

    # Refresh rejects malicious instance_url returned by compromised response
    cfg.client_id = "TEST_CID"
    with patch("app.salesforce.oauth.httpx.AsyncClient", _EvilTokenClient):
        ok = await svc.refresh_access_token("00D000000000015AAA")
        assert ok is False
        assert store.find_org_by_id("00D000000000015AAA").instance_url == "https://acme-dev-ed.my.salesforce.com"


@pytest.mark.anyio
async def test_h1_h2_disconnected_fail_closed_and_explain_org_isolation():
    """H-1 & H-2: zero cross-org exposure while disconnected, and /api/duplicates/explain enforces scan ownership."""
    from app.execution.bulk_merge_orchestrator import bulk_merge_orchestrator
    from app.scanning.job_manager import scan_job_manager

    # Seed foreign org resources
    other_org = "00D000000000077AAA"
    other_job = bulk_merge_orchestrator.create_job(
        org_id=other_org,
        s_object_type="Account",
        clusters=[{"clusterId": "C-DISC", "confidenceScore": 95, "records": [{"Id": "0018W000024fQoGQAU"}, {"Id": "0018W000024fQoHQAU"}]}],
    )
    persistent_audit_store.record_transaction({
        "transactionId": "TX-OTHER-ORG-KEEP",
        "orgId": other_org,
        "sObjectType": "Account",
        "masterRecordId": "0018W000024fQoGQAU",
        "duplicateRecordIds": [],
        "status": "SUCCESS",
        "createdAt": "2020-01-01T00:00:00+00:00",
    })
    transport = httpx.ASGITransport(app=app)
    try:
        # H-2: While connected to 00D000000000001AAA, explain rejects foreign scanId
        foreign_scan = {"scanId": "scan_foreign_exp", "orgId": other_org, "sObjectType": "Account", "status": "COMPLETED"}
        with patch.object(scan_job_manager, "get_job", return_value=foreign_scan):
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
                r_exp = await client.post(
                    "/api/duplicates/explain",
                    json={"sObjectType": "Account", "scanId": "scan_foreign_exp", "clusterId": "C-1"},
                    headers=_headers(),
                )
                assert r_exp.status_code == 404 and r_exp.json()["code"] == "SCAN_JOB_NOT_FOUND"

        # H-1: Disconnect all orgs -> every org-scoped endpoint MUST fail closed!
        saved_orgs = dict(oauth_token_storage.authorized_orgs)
        saved_active = oauth_token_storage.active_org_id
        oauth_token_storage.authorized_orgs.clear()
        oauth_token_storage.active_org_id = None
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
                assert (await client.get("/api/proposals", headers=_headers())).json() == []
                assert (await client.post("/api/proposals/generate?sObjectType=Account", headers=_headers())).status_code == 401
                assert (await client.get("/api/bulk-merge/jobs", headers=_headers())).status_code == 401
                assert (await client.get(f"/api/bulk-merge/jobs/{other_job.job_id}", headers=_headers())).status_code == 401
                assert (await client.post(f"/api/bulk-merge/jobs/{other_job.job_id}/approve", json={"userConfirmed": True}, headers=_headers())).status_code == 401
                assert (await client.post("/api/scan/jobs", json={"sObjectType": "Account"}, headers=_headers())).status_code == 401
                assert (await client.get("/api/scan/jobs", headers=_headers())).json() == {"jobs": []}
                assert (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": "DUP-CLUSTER-001"}, headers=_headers())).status_code == 401
                assert (await client.post("/api/resolution/execute-merge", json={"sObjectType": "Account", "clusterId": "DUP-CLUSTER-001", "masterRecordId": "0018W000024fQoGQAU", "secondaryRecordIds": ["0018W000024fQoHQAU"], "userConfirmed": True}, headers=_headers())).status_code == 401
                assert (await client.post("/api/duplicates/explain", json={"sObjectType": "Account", "scanId": "scan_foreign_exp", "clusterId": "C-1"}, headers=_headers())).status_code == 401
                assert (await client.get("/api/audit/transactions", headers=_headers())).status_code == 401
                assert (await client.post("/api/audit/purge", json={"retentionDays": 0}, headers=_headers())).status_code == 401
                assert (await client.post("/api/audit/sync", headers=_headers())).status_code == 401
                assert (await client.get("/api/recovery/snapshots", headers=_headers())).status_code == 401
                assert (await client.post("/api/recovery/compare", json={"snapshotId": "SNAP-1"}, headers=_headers())).status_code == 401
                # Confirm foreign org's audit record survived!
                assert persistent_audit_store.get_transaction("TX-OTHER-ORG-KEEP", org_id=other_org) is not None
        finally:
            oauth_token_storage.authorized_orgs.update(saved_orgs)
            oauth_token_storage.active_org_id = saved_active
    finally:
        bulk_merge_orchestrator.jobs.pop(other_job.job_id, None)


def test_h3_oauth_keystore_preserves_legacy_hex_and_never_destroys_on_dpapi_failure(tmp_path):
    """H-3: legacy 64-char hex is NOT auto-migrated; DPAPI unprotect failure never overwrites keystore; Windows protect failure never writes plaintext."""
    import sys
    from app.salesforce.token_storage import OAuthKeystoreError

    # 1. Legacy 64-char hex key loads intact WITHOUT being modified/migrated (Java rollback compat)
    legacy_ks = tmp_path / "legacy-ks.properties"
    legacy_hex = "ab" * 32
    legacy_content = f"# Legacy Java Keystore\noauth.masterKey={legacy_hex}\n"
    legacy_ks.write_text(legacy_content, encoding="utf-8")

    st_legacy = OAuthTokenStorage(keystore_path=legacy_ks, token_storage_path=tmp_path / "legacy-tok.properties")
    assert st_legacy.keystore_error is None
    assert st_legacy.keystore_mode == "LEGACY_PLAINTEXT_HEX"
    assert st_legacy.master_key == bytes.fromhex(legacy_hex)
    assert legacy_ks.read_text(encoding="utf-8") == legacy_content

    # 2. Existing DPAPI1: keystore when unprotect fails (both non-Windows AND simulated win32 failure)
    dpapi_ks = tmp_path / "dpapi-ks.properties"
    dpapi_original = "# Sealed\noauth.masterKey=DPAPI1:AAAA\n"
    dpapi_ks.write_text(dpapi_original, encoding="utf-8")

    st_nonwin = OAuthTokenStorage(keystore_path=dpapi_ks, token_storage_path=tmp_path / "dpapi-tok.properties")
    assert st_nonwin.keystore_mode == "ERROR"
    assert st_nonwin.keystore_error is not None
    assert st_nonwin.master_key is None
    assert dpapi_ks.read_text(encoding="utf-8") == dpapi_original  # NOT overwritten!
    with pytest.raises(OAuthKeystoreError):
        st_nonwin.encrypt("secret_refresh_token")

    with (
        patch.object(sys, "platform", "win32"),
        patch("app.scanning.dpapi_crypto._dpapi_unprotect", side_effect=RuntimeError("CryptUnprotectData error 0x8009000b")),
    ):
        st_win_fail = OAuthTokenStorage(keystore_path=dpapi_ks, token_storage_path=tmp_path / "dpapi-tok.properties")
        assert st_win_fail.keystore_mode == "ERROR"
        assert "0x8009000b" in (st_win_fail.keystore_error or "")
        assert dpapi_ks.read_text(encoding="utf-8") == dpapi_original  # Preserved intact!

    # 3. Fresh Windows keystore where DPAPI protect fails MUST NOT write plaintext hex
    new_win_ks = tmp_path / "new-win-ks.properties"
    with (
        patch.object(sys, "platform", "win32"),
        patch("app.scanning.dpapi_crypto._dpapi_protect", side_effect=RuntimeError("CryptProtectData unavailable")),
    ):
        st_prot_fail = OAuthTokenStorage(keystore_path=new_win_ks, token_storage_path=tmp_path / "new-win-tok.properties")
        assert st_prot_fail.keystore_mode == "ERROR"
        assert st_prot_fail.master_key is None
        assert not new_win_ks.exists()  # Never fell back to plaintext hex!


@pytest.mark.anyio
async def test_h4_h5_approval_defaults_false_no_proposal_overwrite_and_strict_scan_selection():
    """H-4 & H-5: omitted userConfirmed fails closed; APPROVED proposals never overwritten; explicit scanId is strictly enforced."""
    from app.execution.bulk_merge_orchestrator import bulk_merge_orchestrator
    from app.scanning.job_manager import scan_job_manager

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        dups = (await client.get("/api/duplicates/Account", headers=_headers())).json()
        c0 = dups[0]

        # Create & approve proposal
        p1 = (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": c0["clusterId"]}, headers=_headers())).json()
        p1_id = p1["proposalId"]
        await client.post(f"/api/proposals/{p1_id}/approve", json={}, headers=_headers())

        # H-4: /api/proposals/{id}/execute with empty body / {} / null / false / "true" / 1 -> 403 (no Pydantic bool coercion!)
        assert (await client.post(f"/api/proposals/{p1_id}/execute", headers=_headers())).status_code == 403
        assert (await client.post(f"/api/proposals/{p1_id}/execute", json={}, headers=_headers())).status_code == 403
        for bad_uc in (None, False, "true", 1, "yes"):
            assert (await client.post(f"/api/proposals/{p1_id}/execute", json={"userConfirmed": bad_uc}, headers=_headers())).status_code == 403

        # H-4: /api/bulk-merge/jobs/{id}/approve with empty body / {} / null / false / "true" / 1 -> 403; true defaults started=False
        bjob = bulk_merge_orchestrator.create_job("00D000000000001AAA", "Account", [c0])
        try:
            assert (await client.post(f"/api/bulk-merge/jobs/{bjob.job_id}/approve", headers=_headers())).status_code == 403
            assert (await client.post(f"/api/bulk-merge/jobs/{bjob.job_id}/approve", json={}, headers=_headers())).status_code == 403
            for bad_uc in (None, False, "true", 1, "yes"):
                assert (await client.post(f"/api/bulk-merge/jobs/{bjob.job_id}/approve", json={"userConfirmed": bad_uc}, headers=_headers())).status_code == 403
            r_app = await client.post(f"/api/bulk-merge/jobs/{bjob.job_id}/approve", json={"userConfirmed": True, "executeImmediately": "true"}, headers=_headers())
            assert r_app.status_code == 200
            assert r_app.json()["started"] is False  # strict bool True required for executeImmediately too!
        finally:
            bulk_merge_orchestrator.jobs.pop(bjob.job_id, None)

        # H-5: Re-calling merge-proposal for already-APPROVED cluster mints a NEW proposalId instead of overwriting p1
        p2 = (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": c0["clusterId"]}, headers=_headers())).json()
        assert p2["proposalId"] != p1_id
        assert proposal_engine.get_proposal(p1_id).status == "APPROVED"

        # H-5: Explicit scanId does NOT fall back to in-memory cache even when clusterId matches!
        scan_cluster = {
            "clusterId": c0["clusterId"],
            "confidenceScore": 92,
            "records": [
                {"Id": "0018W0000999AAAQAU", "Name": "Scan Rec A"},
                {"Id": "0018W0000999AABQAU", "Name": "Scan Rec B"},
            ],
        }
        with (
            patch.object(scan_job_manager, "get_job", return_value={"scanId": "scan_ok", "orgId": "00D000000000001AAA", "sObjectType": "Account", "status": "COMPLETED"}),
            patch.object(scan_job_manager, "get_cluster", return_value=scan_cluster),
        ):
            r_sc = await client.post(
                "/api/resolution/merge-proposal",
                json={"sObjectType": "Account", "clusterId": c0["clusterId"], "scanId": "scan_ok"},
                headers=_headers(),
            )
            assert r_sc.status_code == 200
            assert r_sc.json()["masterRecordId"] in ("0018W0000999AAAQAU", "0018W0000999AABQAU")

        # Stale/failed scan rejected 409; wrong sObjectType rejected 400; missing scan rejected 404
        with patch.object(scan_job_manager, "get_job", return_value={"scanId": "scan_bad", "orgId": "00D000000000001AAA", "sObjectType": "Account", "status": "FAILED"}):
            assert (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": c0["clusterId"], "scanId": "scan_bad"}, headers=_headers())).status_code == 409
        with patch.object(scan_job_manager, "get_job", return_value={"scanId": "scan_obj", "orgId": "00D000000000001AAA", "sObjectType": "Contact", "status": "COMPLETED"}):
            assert (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": c0["clusterId"], "scanId": "scan_obj"}, headers=_headers())).status_code == 400
        with patch.object(scan_job_manager, "get_job", return_value=None):
            assert (await client.post("/api/resolution/merge-proposal", json={"sObjectType": "Account", "clusterId": c0["clusterId"], "scanId": "scan_missing"}, headers=_headers())).status_code == 404


@pytest.mark.anyio
async def test_h6_m5_recovery_over_80_fields_http_failure_null_restore_and_force_refresh():
    """H-6 & M-5: exercises REAL _fetch_live_records_by_ids (>80 fields chunked, HTTP 500 propagated), null restore, empty=400, total fail=422."""
    org_id = "00D000000000001AAA"
    wide_fields = {f"Custom_{i:03d}__c": f"val-{i}" for i in range(105)}
    rid = "0018W000024fWIDE01"
    wide_rec = {"Id": rid, "Name": "Wide Corp", **wide_fields}
    wide_describe = {
        "name": "Account",
        "fields": [{"name": "Id", "type": "id", "updateable": False}, {"name": "Name", "type": "string", "updateable": True}]
        + [{"name": fn, "type": "string", "updateable": True} for fn in wide_fields],
    }

    snap = snapshot_service.create_snapshot(org_id, "Account", name="Wide 105-Field Snap", records=[wide_rec])
    snap_id = snap["snapshotId"]
    queried_urls = []

    class _ChunkedQueryClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, headers=None):
            from urllib.parse import parse_qs, urlparse
            queried_urls.append(url)
            soql = (parse_qs(urlparse(url).query).get("q") or [""])[0]
            sel = soql.split("SELECT ", 1)[1].split(" FROM ", 1)[0]
            cols = [c.strip() for c in sel.split(",")]
            row = {c: wide_rec[c] for c in cols if c in wide_rec}
            return httpx.Response(200, json={"done": True, "records": [row]}, request=httpx.Request("GET", url))

    try:
        with (
            patch.object(data_recovery_service.record_service, "describe_object", new=AsyncMock(return_value=wide_describe)),
            patch.object(data_recovery_service.record_service, "query_records", new=AsyncMock(return_value={"records": [{"Id": rid, "Name": "Wide Corp"}], "done": True})),
            patch("app.recovery.restore_service.httpx.AsyncClient", _ChunkedQueryClient),
        ):
            cmp_res = await data_recovery_service.compare_snapshot_against_live(org_id, snap_id)
            # 105 custom fields chunked across >=3 SOQL queries -> zero false CLEARED diffs!
            assert len(queried_urls) >= 3
            assert cmp_res["diffsCount"] == 0
            assert cmp_res["clearedFieldsCount"] == 0

        # Simulated HTTP 500 during batch query MUST fail loudly (502) instead of reporting MISSING_RECORD
        class _FailQueryClient:
            def __init__(self, *a, **kw):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def get(self, url, headers=None):
                return httpx.Response(500, text="SERVER_UNAVAILABLE", request=httpx.Request("GET", url))

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            with (
                patch.object(data_recovery_service.record_service, "describe_object", new=AsyncMock(return_value=wide_describe)),
                patch.object(data_recovery_service.record_service, "query_records", new=AsyncMock(return_value={"records": [], "done": False})),
                patch("app.recovery.restore_service.httpx.AsyncClient", _FailQueryClient),
            ):
                r_err = await client.post("/api/recovery/compare", json={"snapshotId": snap_id}, headers=_headers())
                assert r_err.status_code == 502 and r_err.json()["code"] == "SALESFORCE_QUERY_FAILED"

            # done=false with missing/invalid nextRecordsUrl also fails closed (502)
            class _TruncatedQueryClient:
                def __init__(self, *a, **kw):
                    pass
                async def __aenter__(self):
                    return self
                async def __aexit__(self, *a):
                    return False
                async def get(self, url, headers=None):
                    return httpx.Response(200, json={"done": False, "records": [], "nextRecordsUrl": "https://evil.example.com/q"}, request=httpx.Request("GET", url))

            with (
                patch.object(data_recovery_service.record_service, "describe_object", new=AsyncMock(return_value=wide_describe)),
                patch.object(data_recovery_service.record_service, "query_records", new=AsyncMock(return_value={"records": [], "done": False})),
                patch("app.recovery.restore_service.httpx.AsyncClient", _TruncatedQueryClient),
            ):
                r_trunc = await client.post("/api/recovery/compare", json={"snapshotId": snap_id}, headers=_headers())
                assert r_trunc.status_code == 502 and r_trunc.json()["code"] == "SALESFORCE_QUERY_FAILED"

            # Expired live OAuth token must NOT fall back to empty cache and falsely flag DELETED_OR_MERGED
            with patch.object(data_recovery_service.record_service.oauth_service, "ensure_valid_access_token", new=AsyncMock(return_value=None)):
                r_exp = await client.post("/api/recovery/compare", json={"snapshotId": snap_id}, headers=_headers())
                assert r_exp.status_code == 502 and r_exp.json()["code"] == "SALESFORCE_QUERY_FAILED"
    finally:
        snapshot_service.delete_snapshot(org_id, snap_id)

    # M-5: Empty selectedRestorations -> 400; invalid ID / missing field -> 422; null snapshot value preserved; force_refresh=True
    null_snap = snapshot_service.create_snapshot(
        org_id, "Account", name="Null Snap", records=[{"Id": "0018W000024fQoGQAU", "Name": "Acme", "Website": None}]
    )
    nsid = null_snap["snapshotId"]
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            for bad_uc in (None, False, "true", 1):
                r_uc = await client.post(
                    "/api/recovery/execute",
                    json={"snapshotId": nsid, "selectedRestorations": [{"recordId": "0018W000024fQoGQAU", "fieldName": "Website"}], "userConfirmed": bad_uc},
                    headers=_headers(),
                )
                assert r_uc.status_code == 403 and r_uc.json()["code"] == "APPROVAL_REQUIRED"

            r_empty = await client.post("/api/recovery/execute", json={"snapshotId": nsid, "selectedRestorations": [], "userConfirmed": True}, headers=_headers())
            assert r_empty.status_code == 400

            r_bad = await client.post(
                "/api/recovery/execute",
                json={"snapshotId": nsid, "selectedRestorations": [{"recordId": "BAD_ID!", "fieldName": "Website"}], "userConfirmed": True},
                headers=_headers(),
            )
            assert r_bad.status_code == 422 and r_bad.json()["status"] == "FAILED"

            get_spy = AsyncMock(return_value={"Id": "0018W000024fQoGQAU", "Website": "https://live-now.example.com"})
            upd_spy = AsyncMock(return_value=True)
            with (
                patch.object(data_recovery_service.record_service, "get_record", new=get_spy),
                patch.object(data_recovery_service.record_service, "update_record", new=upd_spy),
            ):
                r_null = await client.post(
                    "/api/recovery/execute",
                    json={"snapshotId": nsid, "selectedRestorations": [{"recordId": "0018W000024fQoGQAU", "fieldName": "Website", "snapshotValue": "IGNORED"}], "userConfirmed": True},
                    headers=_headers(),
                )
                assert r_null.status_code == 200
                upd_spy.assert_awaited_once_with("Account", "0018W000024fQoGQAU", {"Website": None})
                get_spy.assert_awaited_once_with("Account", "0018W000024fQoGQAU", force_refresh=True)
                tx = persistent_audit_store.get_transaction(r_null.json()["transactionId"])
                assert tx["fieldChanges"][0]["oldValue"] == "https://live-now.example.com"
                assert tx["fieldChanges"][0]["newValue"] is None
    finally:
        snapshot_service.delete_snapshot(org_id, nsid)


@pytest.mark.anyio
async def test_h7_custom_object_consolidation_beyond_20_children_and_aborts_on_403():
    """H-7: processes child relationship #25 (>20 cap removed) and aborts DELETE on HTTP 403."""
    child_rels = [
        {"childSObject": f"ChildRel_{i:02d}__c", "field": "Parent__c", "cascadeDelete": False}
        for i in range(1, 26)
    ]
    desc_meta = {
        "name": "Invoice__c", "custom": True, "queryable": True, "updateable": True, "deletable": True, "mergeable": False,
        "fields": [{"name": "Id", "type": "id", "updateable": False}],
        "childRelationships": child_rels,
    }

    # 1. All 25 relationships queried, child on #25 reparented before DELETE
    seen = []

    class _All25Client:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, headers=None):
            seen.append(("GET", url))
            recs = [{"Id": "a02000000000025AAA"}] if "ChildRel_25__c" in url else []
            return httpx.Response(200, json={"done": True, "records": recs}, request=httpx.Request("GET", url))
        async def patch(self, url, json=None, headers=None):
            seen.append(("PATCH", url))
            return httpx.Response(204, request=httpx.Request("PATCH", url))
        async def delete(self, url, headers=None):
            seen.append(("DELETE", url))
            return httpx.Response(204, request=httpx.Request("DELETE", url))

    with patch("app.salesforce.soap_merge.httpx.AsyncClient", _All25Client):
        res = await salesforce_soap_merge_client._execute_custom_object_consolidation(
            canonical="Invoice__c",
            master_record_id="a01000000000001AAA",
            secondary_record_ids=["a01000000000002AAA"],
            surviving_fields=None,
            desc_meta=desc_meta,
            instance_url="https://synthetic-dev-ed.develop.my.salesforce.com",
            token="synthetic_tok",
            start_time=time.time(),
        )
        assert res["status"] == "SUCCESS"
        assert any("ChildRel_25__c" in u for m, u in seen if m == "GET")
        assert any("ChildRel_25__c/a02000000000025AAA" in u for m, u in seen if m == "PATCH")
        assert any(m == "DELETE" for m, _ in seen)

    # 2. HTTP 403 on child query MUST abort deletion (zero DELETE calls!)
    seen_403 = []

    class _ForbiddenChildClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, headers=None):
            seen_403.append(("GET", url))
            if "ChildRel_03__c" in url:
                return httpx.Response(403, text="INSUFFICIENT_ACCESS", request=httpx.Request("GET", url))
            return httpx.Response(200, json={"done": True, "records": []}, request=httpx.Request("GET", url))
        async def delete(self, url, headers=None):
            seen_403.append(("DELETE", url))
            return httpx.Response(204, request=httpx.Request("DELETE", url))

    with patch("app.salesforce.soap_merge.httpx.AsyncClient", _ForbiddenChildClient):
        with pytest.raises(MergeExecutionError, match="HTTP 403"):
            await salesforce_soap_merge_client._execute_custom_object_consolidation(
                canonical="Invoice__c",
                master_record_id="a01000000000001AAA",
                secondary_record_ids=["a01000000000002AAA"],
                surviving_fields=None,
                desc_meta=desc_meta,
                instance_url="https://synthetic-dev-ed.develop.my.salesforce.com",
                token="synthetic_tok",
                start_time=time.time(),
            )
        assert not any(m == "DELETE" for m, _ in seen_403)

    # 3. Incomplete pagination (done=false with invalid nextRecordsUrl) MUST abort deletion (zero DELETE calls!)
    seen_trunc = []

    class _TruncChildClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, headers=None):
            seen_trunc.append(("GET", url))
            if "ChildRel_02__c" in url:
                return httpx.Response(200, json={"done": False, "records": [], "nextRecordsUrl": None}, request=httpx.Request("GET", url))
            return httpx.Response(200, json={"done": True, "records": []}, request=httpx.Request("GET", url))
        async def delete(self, url, headers=None):
            seen_trunc.append(("DELETE", url))
            return httpx.Response(204, request=httpx.Request("DELETE", url))

    with patch("app.salesforce.soap_merge.httpx.AsyncClient", _TruncChildClient):
        with pytest.raises(MergeExecutionError, match="incomplete child query response"):
            await salesforce_soap_merge_client._execute_custom_object_consolidation(
                canonical="Invoice__c",
                master_record_id="a01000000000001AAA",
                secondary_record_ids=["a01000000000002AAA"],
                surviving_fields=None,
                desc_meta=desc_meta,
                instance_url="https://synthetic-dev-ed.develop.my.salesforce.com",
                token="synthetic_tok",
                start_time=time.time(),
            )
        assert not any(m == "DELETE" for m, _ in seen_trunc)


@pytest.mark.anyio
async def test_m1_m2_m3_m4_m6_m8_and_l1_to_l4_hardening(tmp_path):
    """Covers M-1 JS rules, M-2 DOM org switch block, M-3 stale env recompute, M-4 ctl/lifecycle, M-6 audit fault isolation, M-8 real sync, L-1..L-4."""
    import subprocess
    import urllib.error
    from app.core.lifecycle import stop_backend
    from app.core.middleware import is_allowed_host
    from app.execution.proposal_engine import ExecutionProposal, ProposalStatus
    from app.salesforce.org_manager import MultiOrgManager
    from app.scanning.dpapi_crypto import ScanCryptoContext
    from app.scanning.workspace import ScanWorkspace

    repo_root = Path(__file__).resolve().parents[2]

    # M-1 & L-4: Verify JS classifier and fail-closed isContentScript directly under Node
    js_check = r"""
    const fs = require('fs');
    const bg = fs.readFileSync('extension/scripts/background.js', 'utf8');
    const cs = fs.readFileSync('extension/scripts/content.js', 'utf8');
    const fnMatch = bg.match(/function classifySalesforceHost\(hostname\)[\s\S]*?\n\}/);
    const icsMatch = bg.match(/function isContentScript\(sender\)[\s\S]*?\n\}/);
    const chrome = { runtime: { id: 'abcdefghijklmnopabcdefghijklmnop', getURL: (p) => 'chrome-extension://abcdefghijklmnopabcdefghijklmnop/' + p } };
    const classify = eval('(' + fnMatch[0] + ')');
    const isCS = eval('(' + icsMatch[0] + ')');
    const cases = [
      ['acme--dev-ed.sandbox.my.salesforce.com', 'SANDBOX'],
      ['acme-dev-ed.my.salesforce.com', 'PRODUCTION'],
      ['trailblazecorp.my.salesforce.com', 'PRODUCTION'],
      ['acme.develop.my.salesforce.com', 'DEVELOPER'],
      ['brave-fox.trailblaze.my.salesforce.com', 'DEVELOPER'],
      ['evil.develop.attacker.com', 'PRODUCTION'],
    ];
    for (const [h, exp] of cases) {
      if (classify(h) !== exp) throw new Error(`bg classify(${h})=${classify(h)} expected ${exp}`);
    }
    if (isCS(null) !== true) throw new Error('isContentScript(null) must fail closed true');
    if (isCS({ tab: { id: 1, url: 'https://acme.my.salesforce.com/' }, origin: 'https://acme.my.salesforce.com' }) !== true) throw new Error('SF tab must be content script');
    if (isCS({ tab: { id: 1, url: 'chrome-extension://abcdefghijklmnopabcdefghijklmnop/sidepanel/sidepanel.html' }, origin: 'chrome-extension://abcdefghijklmnopabcdefghijklmnop' }) !== false) throw new Error('ext page must not be content script');
    if (cs.includes('querySelector(\'meta[name="salesforce-org-id"]')) throw new Error('DOM org-id scraping must remain disabled');
    console.log('JS_OK');
    """
    proc = subprocess.run(["node", "-e", js_check], cwd=str(repo_root), capture_output=True, text=True, check=True)
    assert "JS_OK" in proc.stdout

    # M-2: Untrusted DOM detectedOrgId cannot switch active org when hostname differs or is absent
    st = OAuthTokenStorage(tmp_path / "m2-ks.properties", tmp_path / "m2-tok.properties")
    org_a = OrgAuthorization("00D000000000021AAA", "https://orga.develop.my.salesforce.com", "DEVELOPER")
    org_b = OrgAuthorization("00D000000000022AAA", "https://orgb.my.salesforce.com", "PRODUCTION")
    org_a.set_session_tokens("tok_a", 3600)
    org_b.set_session_tokens("tok_b", 3600)
    st.store_org_authorization(org_a)
    st.store_org_authorization(org_b)
    st.set_active_org_id(org_a.org_id)
    mom = MultiOrgManager(token_storage=st)
    # Same MyDomain prefix across different environments MUST NOT cross-match
    assert SalesforceDomainUtil.matches_org("acme.develop.lightning.force.com", "https://acme.develop.my.salesforce.com") is True
    assert SalesforceDomainUtil.matches_org("acme.my.salesforce.com", "https://acme.develop.my.salesforce.com") is False
    assert SalesforceDomainUtil.matches_org("acme.sandbox.my.salesforce.com", "https://acme.my.salesforce.com") is False

    # Conflicting DOM orgId on org_a tab must NOT switch to org_b
    res_spoof = await mom.detect_org(hostname="orga.develop.my.salesforce.com", detected_org_id=org_b.org_id)
    assert res_spoof["authorized"] is False
    assert st.active_org_id == org_a.org_id
    # Empty hostname with only DOM orgId must NOT switch to org_b
    res_dom_only = await mom.detect_org(hostname=None, origin=None, detected_org_id=org_b.org_id)
    assert res_dom_only["authorized"] is False
    assert st.active_org_id == org_a.org_id

    # M-3: Stale persisted org.<id>.environment=DEVELOPER on Production host is recomputed on reload
    tok_file = tmp_path / "m3-tok.properties"
    tok_file.write_text(
        "oauth.activeOrgId=00D000000000031AAA\n"
        "org.00D000000000031AAA.instanceUrl=https://developertools.my.salesforce.com\n"
        "org.00D000000000031AAA.environment=DEVELOPER\n",
        encoding="utf-8",
    )
    st_m3 = OAuthTokenStorage(tmp_path / "m3-ks.properties", tok_file)
    assert st_m3.find_org_by_id("00D000000000031AAA").environment == "PRODUCTION"
    assert "environment=PRODUCTION" in tok_file.read_text(encoding="utf-8")

    # M-4: ctl script uses $env:KEYSTORE_FILE (no single-quote interpolation) and handles HTTP 401/403 non-zero;
    # lifecycle.stop_backend surfaces warning on HTTP 401
    ctl_text = (repo_root / "installer/salesforce-dqm-ctl.cmd").read_text(encoding="utf-8")
    assert "'%KEYSTORE_FILE%'" not in ctl_text
    assert "'%APP_EXE%'" not in ctl_text
    assert "'%INSTALL_DIR%'" not in ctl_text
    assert "$env:KEYSTORE_FILE" in ctl_text
    assert "$env:APP_EXE" in ctl_text
    assert "$code -eq 401" in ctl_text
    with (
        patch("app.core.lifecycle.get_backend_status", side_effect=[{"state": "Running"}, {"state": "Stopped"}]),
        patch("app.core.lifecycle.read_tracked_process", return_value=None),
        patch("app.core.lifecycle._is_dqm_pid_alive", return_value=False),
        patch("app.core.lifecycle.probe_backend_port", side_effect=[("DQM_HEALTHY", None), ("FREE", None)]),
        patch("app.core.lifecycle.urllib.request.urlopen", side_effect=urllib.error.HTTPError("http://127.0.0.1:8080/api/system/shutdown", 401, "Unauthorized", {}, None)),
    ):
        sres = stop_backend(timeout_seconds=0.5)
        assert "warning" in sres and "401" in sres["warning"]

    # M-6: direct_update_record audit failure after live PATCH succeeds does NOT raise 500 or write duplicate FAILED row
    failing_audit = MagicMock()
    failing_audit.record_transaction.side_effect = RuntimeError("SQLite disk busy")
    fake_rec_svc = MagicMock()
    fake_rec_svc.get_record = AsyncMock(return_value={"Id": "0018W000024fQoGQAU", "Phone": "old"})
    fake_rec_svc.update_record = AsyncMock(return_value=True)
    dm = DeveloperTestingModeManager(token_storage=oauth_token_storage, record_service=fake_rec_svc, audit_store=failing_audit)
    dm.toggle(True)
    du_res = await dm.direct_update_record("Account", "0018W000024fQoGQAU", {"Phone": "new"})
    assert du_res["status"] == "SUCCESS"
    assert du_res["auditLogged"] is False
    assert failing_audit.record_transaction.call_count == 1  # Never logged duplicate FAILED row!

    # M-8: Real Salesforce audit sync when DQM_SALESFORCE_AUDIT_OBJECT is configured
    persistent_audit_store.record_transaction({
        "transactionId": "TX-REAL-SYNC-1",
        "orgId": "00D000000000001AAA",
        "sObjectType": "Account",
        "masterRecordId": "0018W000024fQoGQAU",
        "duplicateRecordIds": [],
        "status": "SUCCESS",
        "salesforceSyncStatus": "NOT_SYNCED",
    })

    class _FakeSyncClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, json=None, headers=None):
            return httpx.Response(201, json={"id": "a0Z000000000099AAA", "success": True}, request=httpx.Request("POST", url))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        with (
            patch.dict(os.environ, {"DQM_SALESFORCE_AUDIT_OBJECT": "DQM_Audit_Log__c"}),
            patch("app.audit.remote_sync.httpx.AsyncClient", _FakeSyncClient),
        ):
            rs = await client.post("/api/audit/sync/TX-REAL-SYNC-1", headers=_headers())
            assert rs.status_code == 200
            assert rs.json()["remoteLogId"] == "a0Z000000000099AAA"
            assert persistent_audit_store.get_transaction("TX-REAL-SYNC-1")["salesforceSyncStatus"] == "SYNCED"

    # M-8: Purge creates AUDIT_PURGE operational event
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        rp = await client.post("/api/audit/purge", json={"retentionDays": 3650}, headers=_headers())
        assert rp.status_code == 200 and rp.json()["auditLogged"] is True
        logs = (await client.get("/api/audit/logs", headers=_headers())).json()
        assert any(ev["operationType"] == "AUDIT_PURGE" for ev in logs)

        # L-1: validate-proposal rejects missing proposalId with 400
        rv = await client.post("/api/resolution/validate-proposal", json={}, headers=_headers())
        assert rv.status_code == 400 and rv.json()["valid"] is False and rv.json()["code"] == "PROPOSAL_ID_REQUIRED"

        # L-3: No hardcoded "Developer Edition OrgA" or "DEVELOPER" fallback when blank
        active = oauth_token_storage.get_active_authorization()
        orig_name, orig_env = active.org_name, active.environment
        try:
            active.org_name = ""
            active.environment = ""
            st_res = (await client.get("/api/oauth/status", headers=_headers())).json()
            assert st_res["orgName"] == "Salesforce Org"
            hl_res = (await client.get("/api/system/health")).json()
            assert hl_res["environment"] == "PRODUCTION"
        finally:
            active.org_name, active.environment = orig_name, orig_env

    # L-2: Missing Host header rejected for non-testclient connections
    assert is_allowed_host(None, "127.0.0.1") is False
    assert is_allowed_host("", "127.0.0.1") is False
    assert is_allowed_host("127.0.0.1:8080", "127.0.0.1") is True

    # L-4: Non-MERGE proposal raises ValueError instead of faking EXECUTED
    eng = ApprovalGatedExecutionEngine(token_storage=oauth_token_storage)
    non_merge = ExecutionProposal("PROP-CLEAN-1", "Account", "DATA_CLEANUP", cluster_id="C1", org_id="00D000000000001AAA")
    non_merge.status = ProposalStatus.APPROVED
    eng.proposals["PROP-CLEAN-1"] = non_merge
    with pytest.raises(ValueError, match="UNSUPPORTED_PROPOSAL_TYPE"):
        await eng.execute_proposal("PROP-CLEAN-1", user_confirmed=True)
    assert non_merge.status == ProposalStatus.APPROVED

    # L-4: ScanWorkspace SQLite enables PRAGMA foreign_keys=ON
    import secrets as _sec
    ws = ScanWorkspace(
        scan_id="scan_fk_check",
        base_dir=tmp_path,
        create=True,
        crypto=ScanCryptoContext("scan_fk_check", _sec.token_bytes(32), tmp_path / "fk.key", dpapi_active=False),
    )
    assert ws._get_conn().execute("PRAGMA foreign_keys;").fetchone()[0] == 1
    ws.close()

