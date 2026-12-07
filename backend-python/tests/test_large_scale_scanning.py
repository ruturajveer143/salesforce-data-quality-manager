"""Comprehensive tests for Phases 1-6: encrypted temp workspaces, REST/Bulk retrieval, throttling, jobs & cross-chunk clustering."""

from __future__ import annotations

import errno
import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import unquote

import httpx
import pytest

from app.core.config import settings
from app.core.security import session_manager
from app.main import app
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage
from app.scanning.api_limit_guard import (
    SalesforceApiLimitGuard,
    SalesforceLimitExceededError,
)
from app.scanning.dpapi_crypto import ScanCryptoContext, is_dpapi_protected_blob
from app.scanning.job_manager import ScanJobConflictError, ScanJobManager
from app.scanning.salesforce_retriever import SalesforceScaleRetriever
from app.scanning.scalable_engine import ScalePipelineConfig, ScalableDuplicateEngine
from app.scanning.workspace import ScanWorkspace, WorkspaceStorageError


def _auth_headers() -> Dict[str, str]:
    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


LEAD_DESCRIBE = {
    "name": "Lead",
    "label": "Lead",
    "custom": False,
    "queryable": True,
    "retrieveable": True,
    "updateable": True,
    "deletable": True,
    "mergeable": True,
    "fields": [
        {"name": "Id", "label": "Lead ID", "type": "id", "updateable": False, "createable": False},
        {"name": "FirstName", "label": "First Name", "type": "string", "updateable": True, "createable": True},
        {"name": "LastName", "label": "Last Name", "type": "string", "updateable": True, "createable": True},
        {"name": "Name", "label": "Full Name", "type": "string", "updateable": False, "createable": False},
        {"name": "Company", "label": "Company", "type": "string", "updateable": True, "createable": True},
        {"name": "Email", "label": "Email", "type": "email", "updateable": True, "createable": True},
        {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True},
        {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False},
    ],
}


def _seed_connected_org(org_id: str = "00DTEST00000001AAA") -> OrgAuthorization:
    auth = OrgAuthorization(org_id, "https://test-dqm.my.salesforce.com", "DEVELOPER")
    auth.org_name = "Test Scale Org"
    auth.set_session_tokens("fake_valid_token_for_unit_test", 3600)
    oauth_token_storage.authorized_orgs[org_id] = auth
    oauth_token_storage.active_org_id = org_id
    salesforce_record_service.describe_cache[f"{org_id}:Lead"] = LEAD_DESCRIBE
    return auth


def test_temp_workspace_dpapi_aesgcm_encryption_and_safe_cleanup(tmp_path: Path):
    base = tmp_path / "scan-workspaces"
    unrelated = tmp_path / "oauth-tokens.properties"
    unrelated.write_text("keep_me=true\n", encoding="utf-8")

    ws = ScanWorkspace(scan_id="scan_test_crypto_01", base_dir=base, create=True)
    assert ws.root_dir.is_dir()
    assert ws.key_path.is_file()
    raw_key_blob = ws.key_path.read_bytes()
    assert is_dpapi_protected_blob(raw_key_blob)

    sample = [
        {"Id": "00Q000000000001", "FirstName": "Alice", "LastName": "Secret", "Email": "alice.secret@corp.com", "Phone": "415-555-0101"},
        {"Id": "00Q000000000002", "FirstName": "Bob", "LastName": "Private", "Email": "bob.private@corp.com", "Phone": "415-555-0102"},
    ]
    ws.append_record_chunk(0, 0, sample)

    enc_files = list(ws.records_dir.glob("*.enc"))
    assert len(enc_files) == 1
    cipher_bytes = enc_files[0].read_bytes()
    assert b"alice.secret@corp.com" not in cipher_bytes
    assert b"Alice" not in cipher_bytes

    # Reload via DPAPI on a fresh ScanWorkspace handle
    ws.close()
    ws_reloaded = ScanWorkspace(scan_id="scan_test_crypto_01", base_dir=base, create=False)
    recs, total = ws_reloaded.get_records_page(1, 50, 2000)
    assert total == 2
    assert recs[0]["Email"] == "alice.secret@corp.com"
    assert recs[1]["LastName"] == "Private"

    # Keyed blocking digest contains zero plaintext PII
    digest = ws_reloaded.crypto.hash_blocking_key("email:alice.secret@corp.com")
    assert len(digest) == 12
    assert b"alice" not in digest

    # Safe cleanup deletes workspace + key, never unrelated files
    assert ws_reloaded.cleanup() is True
    assert not ws_reloaded.root_dir.exists()
    assert unrelated.is_file()
    assert unrelated.read_text(encoding="utf-8") == "keep_me=true\n"


def test_workspace_handles_disk_full_gracefully(tmp_path: Path, monkeypatch):
    base = tmp_path / "scan-workspaces"
    ws = ScanWorkspace(scan_id="scan_test_diskfull", base_dir=base, create=True)

    from collections import namedtuple
    DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])
    monkeypatch.setattr("app.scanning.workspace.shutil.disk_usage", lambda _p: DiskUsage(1000, 999, 1024))

    with pytest.raises(WorkspaceStorageError, match="Insufficient free disk space"):
        ws.append_record_chunk(0, 0, [{"Id": "00Q1", "Name": "Test"}])

    ws.cleanup()


def test_scalable_engine_matches_exact_clusters_across_chunks(tmp_path: Path):
    base = tmp_path / "scan-workspaces"
    # Pair across chunk 0 and chunk 2 (rec 0 vs rec 10), plus transitive non-match A-B-C check
    all_records: List[Dict[str, Any]] = [
        {"Id": "00Q000000000001", "FirstName": "David", "LastName": "Miller", "Company": "Zenith Cloud", "Email": "dmiller@zenithcloud.io", "Phone": "555-012-3456"},
        {"Id": "00Q000000000002", "FirstName": "Sarah", "LastName": "Connor", "Company": "Cyberdyne", "Email": "sconnor@cyberdyne.com", "Phone": "555-018-9922"},
        {"Id": "00Q000000000003", "FirstName": "Unrelated", "LastName": "PersonA", "Company": "AlphaCo", "Email": "u1@alphaco.com", "Phone": "111-222-3331"},
        {"Id": "00Q000000000004", "FirstName": "Unrelated", "LastName": "PersonB", "Company": "BetaCo", "Email": "u2@betaco.com", "Phone": "111-222-3332"},
        {"Id": "00Q000000000005", "FirstName": "Rose", "LastName": "Gonzalez", "Company": "Edge Corp", "Email": "rose@gmail.com", "Phone": "512-757-6000"},
        # chunk 1
        {"Id": "00Q000000000006", "FirstName": "Sean", "LastName": "Forbes", "Company": "Pacific Co", "Email": "sean@gmail.com", "Phone": "512-757-6000"},
        {"Id": "00Q000000000007", "FirstName": "Alice", "LastName": "Smith", "Company": "Home", "Email": "alice.s@gmail.com", "Phone": "900-111-0001"},
        {"Id": "00Q000000000008", "FirstName": "Bob", "LastName": "Jones", "Company": "Work", "Email": "bob.j@gmail.com", "Phone": "900-111-0002"},
        {"Id": "00Q000000000009", "FirstName": "Sara", "LastName": "Connor", "Company": "Cyberdyne Inc", "Email": "sconnor@cyberdyne.com", "Phone": "5550189922"},
        {"Id": "00Q000000000010", "FirstName": "John", "LastName": "Doe", "Company": "Gamma", "Email": "jdoe@gamma.io", "Phone": "444-333-2221"},
        # chunk 2 (cross-chunk duplicate of rec 0!)
        {"Id": "00Q000000000011", "FirstName": "Dave", "LastName": "Miller", "Company": "Zenith Cloud Inc", "Email": "dave.miller@zenithcloud.io", "Phone": "5550123456"},
    ]

    expected_clusters = DuplicateClusteringEngine.cluster_records(
        all_records, "Lead", describe_meta=LEAD_DESCRIBE
    )

    ws = ScanWorkspace(scan_id="scan_parity_01", base_dir=base, create=True)
    eng = ScalableDuplicateEngine(
        workspace=ws,
        s_object_type="Lead",
        describe_meta=LEAD_DESCRIBE,
        pipeline_config=ScalePipelineConfig(chunk_size=5, index_partitions=8, pair_buckets=4),
    )
    eng.index_chunk(0, 0, all_records[0:5])
    eng.index_chunk(1, 5, all_records[5:10])
    eng.index_chunk(2, 10, all_records[10:11])
    eng.finalize_quality_previews()
    eng.generate_candidate_pair_buckets()
    eng.evaluate_candidate_pair_buckets()
    eng.build_clusters()

    paged_clusters, total_clusters, _ = ws.query_clusters_page(page=1, page_size=50, sort_by="seq_asc")
    assert total_clusters == len(expected_clusters) == 2

    exp_id_sets = {frozenset(r["Id"] for r in c["records"]) for c in expected_clusters}
    got_id_sets = {frozenset(r["Id"] for r in c["records"]) for c in paged_clusters}
    assert got_id_sets == exp_id_sets
    assert frozenset({"00Q000000000001", "00Q000000000011"}) in got_id_sets

    for ec, gc in zip(
        sorted(expected_clusters, key=lambda x: min(r["Id"] for r in x["records"])),
        sorted(paged_clusters, key=lambda x: min(r["Id"] for r in x["records"])),
    ):
        assert gc["confidenceScore"] == ec["confidenceScore"]
        assert gc["matchClassification"] == ec["matchClassification"]
        assert gc["suggestedMasterId"] == ec["suggestedMasterId"]

    ws.cleanup()


@pytest.mark.anyio
async def test_rest_next_records_url_pagination_and_usage_header_tracking(tmp_path: Path, monkeypatch):
    _seed_connected_org("00DREST00000001AAA")
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0, max_concurrent_large_scans_per_org=1)
    retriever = SalesforceScaleRetriever(limit_guard=guard)
    calls: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        headers = {"Sforce-Limit-Info": "api-usage=42/15000"}
        u = unquote(str(request.url))
        if "/limits/" in u:
            return httpx.Response(200, json={"DailyApiRequests": {"Max": 15000, "Remaining": 14958}}, headers=headers)
        if "COUNT()" in u:
            return httpx.Response(200, json={"totalSize": 5, "done": True, "records": []}, headers=headers)
        if "nextCursorPage2" in u:
            return httpx.Response(
                200,
                headers=headers,
                json={
                    "totalSize": 5,
                    "done": False,
                    "nextRecordsUrl": "/services/data/v60.0/query/01gCursor-nextCursorPage3",
                    "records": [
                        {"attributes": {"type": "Lead"}, "Id": "00Q003", "FirstName": "Sarah", "LastName": "Connor", "Email": "sc@c.com", "Phone": "2220001111"},
                        {"attributes": {"type": "Lead"}, "Id": "00Q004", "FirstName": "Sara", "LastName": "Connor", "Email": "sc@c.com", "Phone": "2220001111"},
                    ],
                },
            )
        if "nextCursorPage3" in u:
            return httpx.Response(
                200,
                headers=headers,
                json={
                    "totalSize": 5,
                    "done": True,
                    "records": [
                        {"attributes": {"type": "Lead"}, "Id": "00Q005", "FirstName": "Unique", "LastName": "Lead", "Email": "uniq@x.com", "Phone": "3334445555"},
                    ],
                },
            )
        return httpx.Response(
            200,
            headers=headers,
            json={
                "totalSize": 5,
                "done": False,
                "nextRecordsUrl": "/services/data/v60.0/query/01gCursor-nextCursorPage2",
                "records": [
                    {"attributes": {"type": "Lead"}, "Id": "00Q001", "FirstName": "Amit", "LastName": "Patil", "Email": "amit@acme.com", "Phone": "1112223333"},
                    {"attributes": {"type": "Lead"}, "Id": "00Q002", "FirstName": "Amit", "LastName": "Patil", "Email": "amit@acme.com", "Phone": "1112223333"},
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr("app.scanning.salesforce_retriever.httpx.AsyncClient", lambda *a, **kw: orig_async_client(transport=transport))

    ws = ScanWorkspace("scan_rest_cursor_01", base_dir=tmp_path / "ws", create=True)
    collected: List[Dict[str, Any]] = []
    salesforce_record_service.describe_cache["00DREST00000001AAA:Lead"] = LEAD_DESCRIBE

    async def on_chunk(recs, cid, exp, strat):
        assert strat == "REST"
        ws.append_record_chunk(cid, len(collected), recs)
        collected.extend(recs)

    cp = await retriever.retrieve_into_workspace(
        ws,
        "Lead",
        org_id="00DREST00000001AAA",
        requested_strategy="REST",
        rest_batch_size=2,
        on_chunk=on_chunk,
    )
    assert cp["completed"] is True
    assert cp["retrievedCount"] == 5
    assert len(collected) == 5
    assert all("attributes" not in r for r in collected)
    assert any("nextCursorPage2" in c for c in calls)
    assert any("nextCursorPage3" in c for c in calls)

    usage = guard.get_usage_snapshot("00DREST00000001AAA")
    assert usage["orgUsageAvailable"] is True
    assert usage["orgUsageUsed"] == 42
    assert usage["orgUsageMax"] == 15000
    assert usage["scanRequestsTotal"] >= 4
    ws.cleanup()


@pytest.mark.anyio
async def test_bulk_2_0_job_lifecycle_poll_and_csv_locator_streaming(tmp_path: Path, monkeypatch):
    org_id = "00DBULK00000001AAA"
    _seed_connected_org(org_id)
    salesforce_record_service.describe_cache[f"{org_id}:Lead"] = LEAD_DESCRIBE
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0)
    retriever = SalesforceScaleRetriever(limit_guard=guard)

    poll_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        u = unquote(str(request.url))
        headers = {"Sforce-Limit-Info": "api-usage=500/15000"}
        if "/limits/" in u:
            return httpx.Response(200, json={"DailyApiRequests": {"Max": 15000, "Remaining": 14500}}, headers=headers)
        if "COUNT()" in u:
            return httpx.Response(200, json={"totalSize": 10000, "done": True, "records": []}, headers=headers)
        if request.method == "POST" and u.endswith("/jobs/query"):
            return httpx.Response(200, json={"id": "750BULKJOB001", "state": "UploadComplete"}, headers=headers)
        if request.method == "GET" and u.endswith("/jobs/query/750BULKJOB001"):
            poll_count["n"] += 1
            st = "InProgress" if poll_count["n"] == 1 else "JobComplete"
            return httpx.Response(200, json={"id": "750BULKJOB001", "state": st, "numberRecordsProcessed": 3}, headers=headers)
        if request.method == "GET" and "/jobs/query/750BULKJOB001/results" in u:
            if "locator=loc_chunk2" in u:
                csv_body = "Id,FirstName,LastName,Company,Email,Phone\n00Q003,Sarah,Connor,Cyberdyne,sconnor@cyberdyne.com,5550189922\n"
                return httpx.Response(200, text=csv_body, headers={**headers, "Sforce-Locator": "null"})
            csv_body = (
                "Id,FirstName,LastName,Company,Email,Phone\n"
                "00Q001,David,Miller,Zenith Cloud,dmiller@zenithcloud.io,5550123456\n"
                "00Q002,Dave,Miller,Zenith Cloud,dave.miller@zenithcloud.io,5550123456\n"
            )
            return httpx.Response(200, text=csv_body, headers={**headers, "Sforce-Locator": "loc_chunk2"})
        return httpx.Response(404, text="Not found")

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr("app.scanning.salesforce_retriever.httpx.AsyncClient", lambda *a, **kw: orig_async_client(transport=transport))
    # Speed up polling sleep in unit test without weakening production logic
    async def fast_sleep(_s):
        return None
    monkeypatch.setattr("app.scanning.salesforce_retriever.asyncio.sleep", fast_sleep)

    ws = ScanWorkspace("scan_bulk_01", base_dir=tmp_path / "ws", create=True)
    streamed: List[Dict[str, Any]] = []

    async def on_chunk(recs, cid, exp, strat):
        assert strat == "BULK_2_0"
        streamed.extend(recs)

    cp = await retriever.retrieve_into_workspace(
        ws,
        "Lead",
        org_id=org_id,
        requested_strategy="AUTO",
        bulk_threshold=5000,
        bulk_chunk_size=100,
        on_chunk=on_chunk,
    )
    assert cp["strategy"] == "BULK_2_0"
    assert cp["bulkJobId"] == "750BULKJOB001"
    assert cp["completed"] is True
    assert len(streamed) == 3
    assert poll_count["n"] >= 2
    ws.cleanup()


@pytest.mark.anyio
async def test_api_limit_pauses_job_and_resumes_from_checkpoint(tmp_path: Path, monkeypatch):
    org_id = "00DLIMIT0000001AAA"
    _seed_connected_org(org_id)
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0, max_transient_retries=1)
    cursor_p2_attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        u = unquote(str(request.url))
        if "/limits/" in u:
            return httpx.Response(403, text="INSUFFICIENT_ACCESS")  # Tests graceful unavailable handling
        if "COUNT()" in u:
            return httpx.Response(200, json={"totalSize": 4, "done": True, "records": []})
        if "cursorPage2" in u:
            cursor_p2_attempts["n"] += 1
            if cursor_p2_attempts["n"] == 1:
                # Trigger HTTP 429 on chunk 2 first attempt
                return httpx.Response(
                    429,
                    headers={"Retry-After": "120"},
                    json=[{"errorCode": "REQUEST_LIMIT_EXCEEDED", "message": "TotalRequests Limit exceeded."}],
                )
            return httpx.Response(
                200,
                json={
                    "totalSize": 4,
                    "done": True,
                    "records": [
                        {"Id": "00Q003", "FirstName": "Sarah", "LastName": "Connor", "Email": "sconnor@cyberdyne.com", "Phone": "5550189922"},
                        {"Id": "00Q004", "FirstName": "Sara", "LastName": "Connor", "Email": "sconnor@cyberdyne.com", "Phone": "555-018-9922"},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "totalSize": 4,
                "done": False,
                "nextRecordsUrl": "/services/data/v60.0/query/01g-cursorPage2",
                "records": [
                    {"Id": "00Q001", "FirstName": "Amit", "LastName": "Patil", "Email": "amit@acme.com", "Phone": "9001112222"},
                    {"Id": "00Q002", "FirstName": "Amit", "LastName": "Patil", "Email": "amit@acme.com", "Phone": "9001112222"},
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr("app.scanning.salesforce_retriever.httpx.AsyncClient", lambda *a, **kw: orig_async_client(transport=transport))

    retriever = SalesforceScaleRetriever(limit_guard=guard)
    mgr = ScanJobManager(
        workspaces_base_dir=tmp_path / "ws",
        limit_guard=guard,
        retriever=retriever,
        default_chunk_size=2,
        default_bulk_threshold=5000,
    )
    job = mgr.start_job("Lead", org_id=org_id, describe_meta_override=LEAD_DESCRIBE, chunk_size=100)
    # Wait for async task to hit PAUSED_LIMIT cleanly
    task = mgr._tasks[job["scanId"]]
    await task

    paused = mgr.get_job(job["scanId"])
    assert paused["state"] == "PAUSED_LIMIT"
    assert paused["recoverable"] is True
    assert "429" in paused["pausedReason"] or "REQUEST_LIMIT_EXCEEDED" in paused["pausedReason"]

    # Usage monitor must honestly mark org-wide usage unavailable (because /limits returned 403 and no Sforce-Limit-Info header)
    usage = guard.get_usage_snapshot(org_id)
    assert usage["orgUsageAvailable"] is False
    assert usage["dqmRequestsTotal"] >= 2
    assert usage["warningState"] == "PAUSED_LIMIT"

    # Attempting immediate resume WITHOUT forceCooldown must respect cooldown & reject with SalesforceLimitExceededError
    with pytest.raises(SalesforceLimitExceededError):
        await mgr.resume_job(job["scanId"], bypass_cooldown=False)

    # Resuming after cooldown (or forced) continues from checkpoint cleanly and completes
    resumed = await mgr.resume_job(job["scanId"], bypass_cooldown=True, describe_meta_override=LEAD_DESCRIBE)
    await mgr._tasks[job["scanId"]]
    completed = mgr.get_job(job["scanId"])
    assert completed["state"] == "COMPLETED"
    assert completed["recordsRetrieved"] == 4
    assert completed["duplicateGroupsFound"] == 2

    page_res = mgr.get_results_page(job["scanId"], page=1, page_size=50)
    assert page_res["totalClusters"] == 2
    assert len(page_res["items"]) == 2
    mgr.cleanup_job(job["scanId"])


@pytest.mark.anyio
async def test_concurrent_scan_protection_and_job_pagination_endpoints(tmp_path: Path, monkeypatch):
    org_id = "00DCONC00000001AAA"
    _seed_connected_org(org_id)
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0, max_concurrent_large_scans_per_org=1)
    mgr = ScanJobManager(workspaces_base_dir=tmp_path / "ws", limit_guard=guard)

    import app.api.duplicates as dup_api
    monkeypatch.setattr("app.scanning.job_manager.scan_job_manager", mgr)

    records = [
        {"Id": f"00Q{idx:012d}", "FirstName": f"P{idx // 2:04d}", "LastName": f"Fam{idx // 2:04d}", "Company": f"Co{idx // 2:04d}", "Email": f"u{idx // 2}@co{idx // 2}.com", "Phone": f"415555{idx // 2:04d}"}
        for idx in range(240)
    ]

    async def fake_source(_ws, on_chunk):
        await on_chunk(records[:120], 0, 240, "SYNTHETIC")
        await on_chunk(records[120:], 1, 240, "SYNTHETIC")

    job1 = mgr.start_job(
        "Lead",
        org_id=org_id,
        chunk_size=120,
        custom_chunk_source=fake_source,
        describe_meta_override=LEAD_DESCRIBE,
    )

    # Concurrency guard blocks second simultaneous scan on same org
    with pytest.raises(ScanJobConflictError):
        mgr.start_job("Contact", org_id=org_id)

    await mgr._tasks[job1["scanId"]]
    done = mgr.get_job(job1["scanId"])
    assert done["state"] == "COMPLETED"
    assert done["duplicateGroupsFound"] == 120

    # Test authenticated FastAPI pagination endpoints for 50 and 100 page sizes
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        r_p1 = await client.get(f"/api/scan/jobs/{job1['scanId']}/results?page=1&pageSize=50", headers=_auth_headers())
        assert r_p1.status_code == 200
        d1 = r_p1.json()
        assert len(d1["items"]) == 50
        assert d1["totalClusters"] == 120
        assert d1["totalPages"] == 3
        assert d1["hasNext"] is True

        r_p3 = await client.get(f"/api/scan/jobs/{job1['scanId']}/results?page=3&pageSize=50", headers=_auth_headers())
        assert r_p3.status_code == 200
        assert len(r_p3.json()["items"]) == 20

        r_100 = await client.get(f"/api/scan/jobs/{job1['scanId']}/results?page=2&pageSize=100", headers=_auth_headers())
        assert r_100.status_code == 200
        assert len(r_100.json()["items"]) == 20

        r_recs = await client.get(f"/api/scan/jobs/{job1['scanId']}/records?page=1&pageSize=100", headers=_auth_headers())
        assert r_recs.status_code == 200
        assert len(r_recs.json()["records"]) == 100
        assert r_recs.json()["totalRecords"] == 240

        r_stats = await client.get(f"/api/scan/jobs/{job1['scanId']}/stats", headers=_auth_headers())
        assert r_stats.status_code == 200
        assert r_stats.json()["duplicateGroupsFound"] == 120

        r_del = await client.delete(f"/api/scan/jobs/{job1['scanId']}", headers=_auth_headers())
        assert r_del.status_code == 200
        assert not (tmp_path / "ws" / job1["scanId"]).exists()


@pytest.mark.anyio
async def test_interrupted_scan_recovery_on_restart_and_resume_completion(tmp_path: Path):
    org_id = "00DRECOV0000001AAA"
    _seed_connected_org(org_id)
    base_ws = tmp_path / "ws"
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0)
    mgr1 = ScanJobManager(workspaces_base_dir=base_ws, limit_guard=guard)

    records = [
        {"Id": f"00QREC{idx:09d}", "FirstName": f"N{idx // 2:03d}", "LastName": f"Fam{idx // 2:03d}", "Company": f"Org{idx // 2}", "Email": f"n{idx // 2}@org{idx // 2}.com", "Phone": f"212555{idx // 2:04d}"}
        for idx in range(20)
    ]

    # Simulate an active retrieval+indexing crash leaving checkpointed retrieval & indexed chunk on disk
    ws = ScanWorkspace("scan_crash_recover_01", base_dir=base_ws, create=True)
    ws.write_manifest({
        "scanId": "scan_crash_recover_01",
        "orgId": org_id,
        "sObjectType": "Lead",
        "state": "MATCHING",
        "stage": "MATCHING",
        "retrievalStrategyRequested": "AUTO",
        "retrievalStrategyUsed": "SYNTHETIC",
        "chunkSize": 20,
        "totalExpectedRecords": 20,
        "recordsRetrieved": 20,
        "recordsProcessed": 20,
        "selectedFieldsUsed": ["FirstName", "LastName", "Company", "Email", "Phone"],
        "blockingStrategies": ["EMAIL", "NAME_SOUNDEX", "PHONE", "DOMAIN"],
        "maxBlockSize": 50,
        "defaultRegion": "US",
        "recoverable": True,
    })
    engine = ScalableDuplicateEngine(
        workspace=ws,
        s_object_type="Lead",
        describe_meta=LEAD_DESCRIBE,
        selected_fields=["FirstName", "LastName", "Company", "Email", "Phone"],
    )
    engine.index_chunk(0, 0, records)
    ws.write_checkpoint("retrieval", {"strategy": "SYNTHETIC", "retrievedCount": 20, "expectedTotal": 20, "completed": True})
    ws.write_checkpoint("quality", {"totalCount": engine.quality_issues_total})
    ws.close()

    # Restarted ScanJobManager must recover manifest as recoverable FAILED checkpoint cleanly
    mgr2 = ScanJobManager(workspaces_base_dir=base_ws, limit_guard=guard)
    mgr2.recover_interrupted_workspaces()
    recovered = mgr2.get_job("scan_crash_recover_01")
    assert recovered is not None
    assert recovered["state"] == "FAILED"
    assert recovered["recoverable"] is True

    # Resuming completes MATCHING + CLUSTERING from the persisted checkpoint without re-retrieving
    await mgr2.resume_job("scan_crash_recover_01", bypass_cooldown=True, describe_meta_override=LEAD_DESCRIBE)
    await mgr2._tasks["scan_crash_recover_01"]
    done = mgr2.get_job("scan_crash_recover_01")
    assert done["state"] == "COMPLETED"
    assert done["duplicateGroupsFound"] == 10
    mgr2.cleanup_job("scan_crash_recover_01")


@pytest.mark.anyio
async def test_adaptive_throttling_and_retry_after_on_503(monkeypatch):
    org_id = "00DTHROT0000001AAA"
    _seed_connected_org(org_id)
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0, max_interval_ms=2000.0, max_transient_retries=2)
    attempts = {"n": 0}
    sleeps: List[float] = []

    async def capture_sleep(secs: float):
        sleeps.append(secs)
        return None

    monkeypatch.setattr("app.scanning.api_limit_guard.asyncio.sleep", capture_sleep)

    def handler(_req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503, headers={"Retry-After": "1"}, text="Service Unavailable")
        return httpx.Response(200, headers={"Sforce-Limit-Info": "api-usage=13000/15000"}, json={"ok": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        resp = await guard.request_with_protection(
            org_id=org_id,
            method="GET",
            url="https://test-dqm.my.salesforce.com/services/data/v60.0/query",
            headers={"Authorization": "Bearer fake"},
            client=client,
            is_scan=True,
        )
    assert resp.status_code == 200
    assert attempts["n"] == 2
    assert any(s >= 1.0 for s in sleeps)
    usage = guard.get_usage_snapshot(org_id)
    assert usage["throttleEvents"] >= 1
    assert usage["warningState"] == "CRITICAL"  # 13000/15000 = 86.7% >= 85%
    assert usage["currentIntervalMs"] >= 250.0


@pytest.mark.anyio
async def test_explain_endpoint_resolves_cluster_from_scan_id(tmp_path: Path, monkeypatch):
    org_id = "00DEXPL00000001AAA"
    _seed_connected_org(org_id)
    mgr = ScanJobManager(workspaces_base_dir=tmp_path / "ws")
    monkeypatch.setattr("app.scanning.job_manager.scan_job_manager", mgr)

    records = [
        {"Id": "00QEX0000000001", "FirstName": "Rachel", "LastName": "Green", "Company": "Ralph Lauren", "Email": "rgreen@rl.com", "Phone": "2125550100"},
        {"Id": "00QEX0000000002", "FirstName": "Rachel", "LastName": "Green", "Company": "Ralph Lauren", "Email": "rgreen@rl.com", "Phone": "212-555-0100"},
    ]

    async def fake_source(_ws, on_chunk):
        await on_chunk(records, 0, 2, "SYNTHETIC")

    job = mgr.start_job("Lead", org_id=org_id, custom_chunk_source=fake_source, describe_meta_override=LEAD_DESCRIBE)
    await mgr._tasks[job["scanId"]]
    res = mgr.get_results_page(job["scanId"], page=1, page_size=50)
    assert res["totalClusters"] == 1
    cluster = res["items"][0]
    master_id = cluster["suggestedMasterId"]
    sec_id = [rid for rid in cluster["recordIds"] if rid != master_id][0]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        exp = await client.post(
            "/api/duplicates/explain",
            headers=_auth_headers(),
            json={
                "sObjectType": "Lead",
                "scanId": job["scanId"],
                "clusterId": cluster["clusterId"],
                "masterRecordId": master_id,
                "secondaryRecordId": sec_id,
            },
        )
    assert exp.status_code == 200
    payload = exp.json()
    assert payload["clusterConfidenceScore"] == cluster["confidenceScore"]
    assert payload["backendConfidenceScore"] == cluster["confidenceScore"]
    assert len(payload["comparedFields"]) >= 3
    mgr.cleanup_job(job["scanId"])


@pytest.mark.anyio
async def test_legacy_scan_endpoint_backward_compatible(monkeypatch):
    org_id = "00DLEG000000001AAA"
    _seed_connected_org(org_id)
    sample = [
        {"Id": "001L0000000001", "FirstName": "John", "LastName": "Doe", "Company": "Doe Inc", "Email": "john@doe.com", "Phone": "4155551000"},
        {"Id": "001L0000000002", "FirstName": "John", "LastName": "Doe", "Company": "Doe Inc", "Email": "john@doe.com", "Phone": "4155551000"},
        {"Id": "001L0000000003", "FirstName": "Unique", "LastName": "Person", "Company": "Other Co", "Email": "u@other.com", "Phone": "4155559999"},
    ]

    async def fake_query_records(s_object_type, limit=200, **_kwargs):
        return {"records": list(sample), "totalSize": len(sample), "truncated": False, "limit": limit}

    monkeypatch.setattr(salesforce_record_service, "query_records", fake_query_records)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        r = await client.post(
            "/api/scan",
            headers=_auth_headers(),
            json={"sObjectType": "Lead", "limit": 200},
        )
    assert r.status_code == 200
    data = r.json()
    assert data["sObjectType"] == "Lead"
    assert data["totalRecords"] == 3
    assert data["clustersCount"] == 1
    assert data["duplicateClusterCount"] == 1
    assert len(data["clusters"]) == 1
