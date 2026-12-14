"""
Wave 2 regression suite, part 2: crash-resume, API limit guard, token rotation, dashboard truth.

Requirements proven here:
  F-1 / F-2  a mid-retrieval crash resumes to exactly-once (no drops, no duplicates)
  F-4        cleanup updates batch through sObject Collections (<=200/call, Describe once)
  F-4        the guard blocks writes once the proactive usage threshold is reached
  F-5        a rotated refresh_token is persisted atomically (and raises on failure)
  F-5        SOAP INVALID_SESSION_ID refreshes once and retries the same round
  F-3        the dashboard reports isSample=true for samples, full-scan totals otherwise
  B-7        audit purge rejects retention < 7 days and snapshots before cleanup
  X-1        mock org fixtures are hidden unless DQM_DEV_MODE=1
"""
import os
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.config import settings


def _headers():
    from app.core.security import session_manager

    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


def _live_org():
    from app.salesforce.token_storage import oauth_token_storage

    active = oauth_token_storage.get_active_authorization()
    assert active is not None
    active.is_mock = False
    return active


# ---------------------------------------------------------------------------
# F-1 / F-2
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_durable_chunk_write_and_checkpoint_reconciliation(tmp_path):
    from app.scanning.dpapi_crypto import ScanCryptoContext
    from app.scanning.workspace import ScanWorkspace

    ws = ScanWorkspace(
        scan_id="scan_w2_durable",
        base_dir=tmp_path,
        create=True,
        crypto=ScanCryptoContext(
            "scan_w2_durable", b"\x03" * 32, tmp_path / "w2.key", dpapi_active=False
        ),
    )
    chunk = [{"Id": "001A", "Name": "A"}, {"Id": "001B", "Name": "B"}]
    ws.append_record_chunk(0, 0, chunk)

    stats = ws.persisted_chunk_stats()
    assert stats["chunkCount"] == 1
    assert stats["recordCount"] == 2

    # A stale checkpoint that claims MORE than is on disk (crash before fsync) must be corrected,
    # never trusted: resume must not silently skip "persisted" records.
    from app.scanning.salesforce_retriever import SalesforceScaleRetriever

    retriever = SalesforceScaleRetriever()
    reconciled = await retriever._reconcile_checkpoint_with_disk(
        ws, {"retrievedCount": 10, "nextChunkId": 5}
    )
    assert reconciled["retrievedCount"] == 2
    assert reconciled["nextChunkId"] == 1
    assert reconciled["reconciledFromDisk"] is True
    assert reconciled["droppedRecordCount"] == 8

    # The resume anchor is always (CreatedDate, Id) — a total, unique order.
    soql = "SELECT Id, CreatedDate FROM Account ORDER BY CreatedDate ASC, Id ASC"
    assert "CreatedDate ASC, Id ASC" in SalesforceScaleRetriever.build_soql(
        "Account",
        {"fields": [{"name": "Id"}, {"name": "CreatedDate"}]},
        MagicMock(_select_soql_fields_from_describe=MagicMock(return_value=["Id", "CreatedDate"])),
    )
    keyset = SalesforceScaleRetriever._apply_keyset(
        soql,
        {"fields": [{"name": "Id"}, {"name": "CreatedDate"}]},
        "2024-05-01T00:00:00.000+0000",
        "001A",
    )
    assert "CreatedDate > '2024-05-01T00:00:00.000Z'" in keyset
    assert "Id > '001A'" in keyset
    ws.close()


# ---------------------------------------------------------------------------
# F-4
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_cleanup_updates_batch_through_sobject_collections():
    from app.salesforce.record_service import salesforce_record_service

    org = _live_org()
    updates = [{"Id": f"001TEST{i:09d}", "fields": {"Phone": "+14155550100"}} for i in range(250)]
    captured = []

    class _Resp:
        status_code = 200
        headers = {}
        text = "[]"
        content = b"[]"

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_request_with_protection(**kwargs):
        captured.append(kwargs)
        body = kwargs.get("json_body") or {}
        return _Resp([
            {"id": rec["id"], "success": True, "errors": []} for rec in body.get("records", [])
        ])

    with (
        patch.object(
            salesforce_record_service, "describe_object",
            new=AsyncMock(return_value={"fields": []}),
        ),
        patch("app.scanning.api_limit_guard.api_limit_guard.request_with_protection",
              new=fake_request_with_protection),
        patch("app.scanning.api_limit_guard.api_limit_guard.ensure_write_allowed", new=MagicMock()),
    ):
        res = await salesforce_record_service.update_records_bulk("Account", updates, max_per_call=200)

    assert res["batches"] == 2, "250 records must be split into two <=200-record batches"
    assert res["updatedCount"] == 250
    assert res["endpoint"] == "composite/sobjects"
    for call in captured:
        assert call["method"] == "PATCH"
        assert "/composite/sobjects" in call["url"]
        assert len(call["json_body"]["records"]) <= 200
    assert org is not None


def test_guard_blocks_writes_above_proactive_threshold():
    from app.scanning.api_limit_guard import SalesforceApiLimitGuard, SalesforceLimitExceededError

    guard = SalesforceApiLimitGuard(proactive_pause_pct=80.0)
    state = guard._get_state("00D000000000001AAA")
    state.org_usage_known = True
    state.org_usage_used = 85
    state.org_usage_max = 100

    with pytest.raises(SalesforceLimitExceededError) as exc:
        guard.ensure_write_allowed("00D000000000001AAA", operation="TEST_WRITE")
    assert exc.value.code == "PROACTIVE_API_PAUSE"

    state.org_usage_used = 10
    guard.ensure_write_allowed("00D000000000001AAA", operation="TEST_WRITE")

    # Default threshold is configurable and defaults to 80%.
    assert SalesforceApiLimitGuard().proactive_pause_pct == 80.0
    with patch.dict(os.environ, {"DQM_API_PROACTIVE_PAUSE_PCT": "95"}):
        assert SalesforceApiLimitGuard().proactive_pause_pct == 95.0


# ---------------------------------------------------------------------------
# F-5
# ---------------------------------------------------------------------------
def test_rotated_refresh_token_is_persisted_atomically():
    from app.salesforce.token_storage import OAuthTokenStorage, OrgAuthorization

    storage = OAuthTokenStorage()
    auth = OrgAuthorization("00D_ROTATE_TEST", "https://rotate.my.salesforce.com", "DEVELOPER")
    storage.authorized_orgs[auth.org_id] = auth
    storage.active_org_id = auth.org_id
    storage.persist_all_orgs_to_disk()

    def temp_files():
        return [
            p.name for p in storage.token_storage_path.parent.iterdir()
            if p.name.startswith(f".{storage.token_storage_path.name}.") and p.name.endswith(".tmp")
        ]

    assert temp_files() == []
    storage.persist_rotated_refresh_token(auth.org_id, "rotated_refresh_token_value")
    assert temp_files() == [], "atomic replace must clean up its temp file"
    assert "refreshToken.encrypted=" in storage.token_storage_path.read_text(encoding="utf-8")
    assert storage.get_decrypted_refresh_token(auth.org_id) == "rotated_refresh_token_value"


def test_rotated_refresh_token_persistence_raises_on_failure():
    from app.salesforce.token_storage import OAuthKeystoreError, OAuthTokenStorage, OrgAuthorization

    storage = OAuthTokenStorage()
    auth = OrgAuthorization("00D_ROTATE_FAIL", "https://rotate.my.salesforce.com", "DEVELOPER")
    storage.authorized_orgs[auth.org_id] = auth
    storage.active_org_id = auth.org_id

    with patch.object(storage, "persist_all_orgs_to_disk", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            storage.persist_rotated_refresh_token(auth.org_id, "tok")

    with patch.object(storage, "encrypt", return_value=None):
        with pytest.raises(OAuthKeystoreError):
            storage.persist_rotated_refresh_token(auth.org_id, "tok")


@pytest.mark.anyio
async def test_soap_merge_refreshes_expired_session_once_and_retries():
    from app.salesforce.soap_merge import salesforce_soap_merge_client

    success = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:urn="urn:partner.soap.sforce.com"><soapenv:Body><urn:mergeResponse>'
        "<urn:result><urn:success>true</urn:success>"
        "<urn:mergedRecordIds>001000000000002AAA</urn:mergedRecordIds></urn:result>"
        "</urn:mergeResponse></soapenv:Body></soapenv:Envelope>"
    )
    expired = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soapenv:Body><soapenv:Fault><faultcode>sf:INVALID_SESSION_ID</faultcode>"
        "</soapenv:Fault></soapenv:Body></soapenv:Envelope>"
    )
    calls = []

    class _Resp:
        def __init__(self, status, text):
            self.status_code = status
            self.text = text
            self.headers = {}

    class _Client:
        async def post(self, url, content=None, headers=None):
            calls.append(content.decode("utf-8") if content else "")
            return _Resp(500, expired) if len(calls) == 1 else _Resp(200, success)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    _live_org()
    with (
        patch("app.salesforce.soap_merge.httpx.AsyncClient", return_value=_Client()),
        patch.object(
            salesforce_soap_merge_client.record_service,
            "describe_object",
            new=AsyncMock(return_value={
                "name": "Account",
                "mergeable": True,
                "fields": [{"name": "Name", "updateable": True}, {"name": "Id", "type": "id"}],
            }),
        ),
        patch.object(salesforce_soap_merge_client, "verify_expected_values", new=AsyncMock()),
        # First call yields the session token that Salesforce has already invalidated; the refresh
        # path must then hand back a genuinely different token.
        patch.object(
            salesforce_soap_merge_client.oauth_service,
            "ensure_valid_access_token",
            new=AsyncMock(side_effect=["stale_session_token", "fresh_session_token"]),
        ),
        patch.object(
            salesforce_soap_merge_client.oauth_service,
            "refresh_access_token",
            new=AsyncMock(return_value=True),
        ),
    ):
        result = await salesforce_soap_merge_client.execute_native_merge(
            s_object_type="Account",
            master_record_id="001000000000001AAA",
            secondary_record_ids=["001000000000002AAA"],
            surviving_fields={},
        )

    assert result["status"] == "SUCCESS"
    assert len(calls) == 2, "the expired session must be retried exactly once"
    assert "INVALID_SESSION_ID" not in calls[1]


def test_soap_invalid_session_detection():
    from app.salesforce.soap_merge import salesforce_soap_merge_client as c

    class _R:
        def __init__(self, status, text):
            self.status_code = status
            self.text = text

    assert c._is_invalid_session(_R(500, "sf:INVALID_SESSION_ID")) is True
    assert c._is_invalid_session(_R(401, "")) is True
    assert c._is_invalid_session(_R(200, "ok")) is False


# ---------------------------------------------------------------------------
# F-3
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_dashboard_marks_sample_and_prefers_full_scan():
    from app.main import app

    _live_org()
    transport = httpx.ASGITransport(app=app)

    async def fetch(client):
        res = await client.get("/api/dashboard/stats?sObjectType=Account", headers=_headers())
        assert res.status_code == 200, res.text
        return res.json()

    with (
        patch("app.api.duplicates._latest_completed_full_scan", return_value=None),
        patch(
            "app.api.duplicates._ensure_object_scanned",
            new=AsyncMock(return_value={
                "records": [{"Id": "001A", "Name": "Acme", "Phone": "4155550100"}],
                "clusters": [{
                    "clusterId": "C1",
                    "confidenceScore": 96,
                    "records": [{"Id": "001A"}, {"Id": "001B"}],
                }],
                "issues": [],
            }),
        ),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            sample = await fetch(client)

    assert sample["isSample"] is True
    assert sample["sampleLimit"] == 200
    assert "Sample" in sample["sampleBadge"]
    assert sample["source"] == "SAMPLE"
    assert sample["sObjectType"] == "Account"

    stats = {
        "scanId": "scan_full_1",
        "sObjectType": "Account",
        "state": "COMPLETED",
        "recordsRetrieved": 1_000_000,
        "recordsProcessed": 1_000_000,
        "totalExpectedRecords": 1_000_000,
        "duplicateGroupsFound": 4210,
        "qualityIssuesFound": 987,
    }
    with (
        patch(
            "app.api.duplicates._latest_completed_full_scan",
            return_value={"scanId": "scan_full_1", "sObjectType": "Account", "state": "COMPLETED"},
        ),
        patch("app.scanning.job_manager.scan_job_manager.get_stats", return_value=stats),
        patch(
            "app.scanning.job_manager.scan_job_manager.get_quality_previews",
            return_value={"totalCount": 987, "previews": []},
        ),
        patch("app.scanning.job_manager.scan_job_manager.get_all_clusters", return_value=[]),
    ):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            full = await fetch(client)

    assert full["isSample"] is False
    assert full["sampleBadge"] is None
    assert full["source"] == "FULL_SCAN"
    assert full["totalRecordsScanned"] == 1_000_000
    assert full["duplicateClusters"] == 4210
    assert full["qualityIssuesCount"] == 987


def test_quality_fields_are_discovered_from_describe():
    from app.quality.rules import _describe_phone_email_fields, _resolve_mandatory_fields

    describe = {
        "fields": [
            {"name": "Mobile__c", "type": "phone"},
            {"name": "Phone", "type": "phone"},
            {"name": "Work_Email__c", "type": "email"},
            {"name": "Email", "type": "email"},
            {"name": "Name", "type": "string"},
        ]
    }
    phones, emails = _describe_phone_email_fields(describe)
    assert set(phones) == {"Mobile__c", "Phone"}
    assert set(emails) == {"Work_Email__c", "Email"}

    # Required-field completeness rules are configurable per object and still Describe-gated.
    from app.quality.rules import set_completeness_rules

    saved = set_completeness_rules({"Widget__c": ["Serial__c", "NotAField__c"]})
    try:
        assert saved["Widget__c"] == ["NotAField__c", "Serial__c"]
        fields = _resolve_mandatory_fields(
            "Widget__c", {"fields": [{"name": "Serial__c", "type": "string"}]}
        )
        assert fields == ("Serial__c",)
    finally:
        set_completeness_rules({})


# ---------------------------------------------------------------------------
# B-7 / X-1
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_audit_purge_rejects_retention_below_floor_and_snapshots_first():
    from app.main import app

    _live_org()
    transport = httpx.ASGITransport(app=app)
    snapshot = MagicMock(return_value={"snapshotId": "SNAP-AUDIT-1", "recordCount": 2})
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        too_small = await client.post(
            "/api/audit/purge", json={"retentionDays": 3}, headers=_headers()
        )
        assert too_small.status_code == 422
        assert too_small.json()["code"] == "RETENTION_BELOW_FLOOR"
        assert too_small.json()["minimumRetentionDays"] == 7

        with (
            patch(
                "app.api.audit.persistent_audit_store.list_transactions",
                return_value=[{"transactionId": "TX-1"}, {"transactionId": "TX-2"}],
            ),
            patch("app.recovery.snapshot_service.snapshot_service.create_snapshot", new=snapshot),
            patch(
                "app.api.audit.persistent_audit_store.purge_audit",
                return_value={"purgedCount": 2, "remainingCount": 0, "auditLogged": True},
            ),
        ):
            ok = await client.post(
                "/api/audit/purge", json={"retentionDays": 30}, headers=_headers()
            )
    assert ok.status_code == 200, ok.text
    assert ok.json()["preCleanupSnapshotId"] == "SNAP-AUDIT-1"
    snapshot.assert_called_once()


@pytest.mark.anyio
async def test_mock_fixtures_hidden_outside_dev_mode():
    from app.main import app

    _live_org()
    transport = httpx.ASGITransport(app=app)
    with patch.dict(os.environ, {"DQM_DEV_MODE": "0"}):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res = await client.get("/api/fixtures/mock-orgs", headers=_headers())
            load = await client.post("/api/fixtures/mock-orgs/load", headers=_headers())
    assert res.status_code == 404
    assert res.json()["code"] == "DEV_MODE_DISABLED"
    assert load.status_code == 403


@pytest.mark.anyio
async def test_mid_retrieval_crash_then_resume_is_exactly_once(tmp_path):
    """F-1 / F-2: a crash between chunks must resume to 100% with zero drops and zero duplicates."""
    from app.scanning.dpapi_crypto import ScanCryptoContext
    from app.scanning.salesforce_retriever import SalesforceScaleRetriever
    from app.scanning.workspace import ScanWorkspace

    total = 50
    page_size = 10
    records = [
        {"Id": f"001TEST{i:09d}", "CreatedDate": "2024-01-01T00:00:00.000+0000"}
        for i in range(total)
    ]

    ws = ScanWorkspace(
        scan_id="scan_w2_crash",
        base_dir=tmp_path,
        create=True,
        crypto=ScanCryptoContext(
            "scan_w2_crash", b"\x05" * 32, tmp_path / "crash.key", dpapi_active=False
        ),
    )
    retriever = SalesforceScaleRetriever()
    retriever._get_active_credentials = AsyncMock(
        return_value=(MagicMock(org_id="00D000000000001AAA", instance_url="https://x.my.salesforce.com"), "tok")
    )

    class _Resp:
        def __init__(self, payload):
            self._payload = payload
            self.status_code = 200
            self.headers = {}
            self.text = "{}"

        def json(self):
            return self._payload

    state = {"cursor": 0}

    async def fake_request(**kwargs):
        start = state["cursor"]
        page = [dict(r) for r in records[start:start + page_size]]
        for r in page:
            r["attributes"] = {"type": "Account"}
        state["cursor"] = start + page_size
        payload = {"totalSize": total, "records": page, "done": state["cursor"] >= total}
        if not payload["done"]:
            payload["nextRecordsUrl"] = f"/services/data/v60.0/query/01g-{state['cursor']}"
        return _Resp(payload)

    retriever.limit_guard = MagicMock()
    retriever.limit_guard.request_with_protection = fake_request

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    crash_after_chunks = 2

    async def crashing_on_chunk(chunk, chunk_id, expected, strategy):
        start_idx = ws.persisted_chunk_stats()["recordCount"]
        ws.append_record_chunk(chunk_id, start_idx, chunk)
        if chunk_id + 1 >= crash_after_chunks:
            raise RuntimeError("SIMULATED_MID_RETRIEVAL_CRASH")

    kwargs = dict(
        client=_Client(),
        workspace=ws,
        org_id="00D000000000001AAA",
        instance_url="https://x.my.salesforce.com",
        soql="SELECT Id, CreatedDate FROM Account ORDER BY CreatedDate ASC, Id ASC",
        expected_total=total,
        chunk_size=page_size,
        max_records=None,
        on_progress=None,
        cancel_check=None,
        describe_meta={"fields": [{"name": "Id"}, {"name": "CreatedDate"}]},
    )

    with pytest.raises(RuntimeError, match="SIMULATED_MID_RETRIEVAL_CRASH"):
        await retriever._retrieve_rest_cursor(
            checkpoint={}, on_chunk=crashing_on_chunk, **kwargs
        )

    durable = ws.persisted_chunk_stats()
    assert durable["recordCount"] == crash_after_chunks * page_size
    # The checkpoint can never point beyond what is durably on disk.
    cp = ws.read_checkpoint("retrieval") or {}
    assert int(cp.get("retrievedCount") or 0) <= durable["recordCount"]

    async def resume_on_chunk(chunk, chunk_id, expected, strategy):
        start_idx = ws.persisted_chunk_stats()["recordCount"]
        ws.append_record_chunk(chunk_id, start_idx, chunk)

    result = await retriever._retrieve_rest_cursor(
        checkpoint=ws.read_checkpoint("retrieval") or {},
        on_chunk=resume_on_chunk,
        **kwargs,
    )

    ids = []
    for _cid, _start, chunk_records in ws.iter_record_chunks():
        ids.extend(r["Id"] for r in chunk_records)

    assert len(ids) == len(set(ids)), "resume duplicated records"
    assert set(ids) == {r["Id"] for r in records}, "resume dropped records"
    assert result.get("completed") is True
    ws.close()


@pytest.mark.anyio
async def test_bulk_item_with_review_label_is_skipped_at_execution():
    from app.execution.bulk_merge_orchestrator import (
        BulkJobStatus,
        BulkMergeItem,
        BulkMergeJob,
        BulkMergeOrchestrator,
        MergePolicy,
    )

    class _NoopStore:
        def save_job(self, job):
            pass

        def load_all_jobs(self):
            return []

    class _MemAudit:
        def record_transaction(self, tx):
            pass

    class _Soap:
        async def execute_native_merge(self, **kwargs):
            raise AssertionError("must not merge a review_required item")

    orch = BulkMergeOrchestrator(
        soap_merge_client=_Soap(), audit_store=_MemAudit(), job_store=_NoopStore()
    )
    policy = MergePolicy("AGGRESSIVE_BULK", "test", min_confidence_score=90)
    item = BulkMergeItem(
        item_id="ITEM-REVIEW",
        cluster_id="REV-X",
        master_record_id="001000000000001AAA",
        victim_record_ids=["001000000000002AAA"],
        confidence_score=97,
        surviving_fields={},
        match_label="review_required",
    )
    job = BulkMergeJob("JOB-REVIEW-1", "00D000000000001AAA", "Account", policy, [item])
    job.status = BulkJobStatus.APPROVED
    orch.jobs[job.job_id] = job

    await orch._execute_cluster_item(job, item)

    assert item.status == "SKIPPED"
    assert item.verification_status == "SKIPPED_REVIEW_REQUIRED"
    assert "review" in (item.error_message or "").lower()
