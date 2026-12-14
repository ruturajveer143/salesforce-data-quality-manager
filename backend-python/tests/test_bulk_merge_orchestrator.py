import asyncio
import pytest
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from unittest.mock import AsyncMock, patch
from app.main import app
from app.core.config import settings
from app.core.security import session_manager
from app.database.models import Base
from app.database.bulk_job_store import PersistentBulkJobStore
from app.execution.bulk_merge_orchestrator import BulkMergeOrchestrator, BulkJobStatus, bulk_merge_orchestrator
from app.salesforce.soap_merge import MergeExecutionError


@pytest.mark.anyio
async def test_bulk_merge_policies_endpoint():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        res = await client.get("/api/bulk-merge/policies", headers=headers)
        assert res.status_code == 200
        policies = res.json()
        assert len(policies) >= 3
        for p in policies:
            assert p["approvalRequired"] is True
            assert p["skipReviewRequired"] is False


@pytest.mark.anyio
async def test_bulk_merge_approval_gate_and_lifecycle():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }

    mock_soap_response = {
        "status": "SUCCESS",
        "sObjectType": "Account",
        "masterRecordId": "0018W000024fQoGQAU",
        "secondaryRecordIds": ["0018W000024fQoHQAU"],
        "mergedRecordIds": ["0018W000024fQoHQAU"],
        "operationType": "SALESFORCE_SOAP_MERGE",
        "source": "SALESFORCE_LIVE",
        "isMock": False,
        "durationMs": 25,
    }

    # First call is preflight (not deleted), second call is post-merge (victim deleted & merged)
    state_calls = {"n": 0}

    async def fake_verify_state(s_obj, ids):
        state_calls["n"] += 1
        if state_calls["n"] == 1:
            return {
                "0018W000024fQoGQAU": {"Id": "0018W000024fQoGQAU", "IsDeleted": False, "MasterRecordId": None},
                "0018W000024fQoHQAU": {"Id": "0018W000024fQoHQAU", "IsDeleted": False, "MasterRecordId": None},
            }
        return {
            "0018W000024fQoGQAU": {"Id": "0018W000024fQoGQAU", "IsDeleted": False, "MasterRecordId": None},
            "0018W000024fQoHQAU": {"Id": "0018W000024fQoHQAU", "IsDeleted": True, "MasterRecordId": "0018W000024fQoGQAU"},
        }

    recorded_txs = []

    with (
        patch.object(bulk_merge_orchestrator.soap_merge_client, "validate_merge_permissions", new=AsyncMock(return_value={"ok": True})),
        patch.object(bulk_merge_orchestrator.soap_merge_client, "verify_records_state", side_effect=fake_verify_state),
        patch.object(bulk_merge_orchestrator.soap_merge_client, "execute_native_merge", new=AsyncMock(return_value=mock_soap_response)),
        patch.object(bulk_merge_orchestrator.job_store, "save_job", return_value=None),
        patch.object(bulk_merge_orchestrator.audit_store, "record_transaction", side_effect=lambda tx: recorded_txs.append(tx)),
    ):
        test_cluster = {
            "matchLabel": "confirmed",
            "clusterId": "TEST-HIGH-CONF-001",
            "confidenceScore": 95,
            "suggestedMasterId": "0018W000024fQoGQAU",
            "records": [
                {"Id": "0018W000024fQoGQAU", "Name": "Acme Corp", "Phone": "5550100"},
                {"Id": "0018W000024fQoHQAU", "Name": "Acme Corp Inc", "Phone": "555-0100", "Website": "https://acme.test"},
            ],
        }
        job = bulk_merge_orchestrator.create_job(
            org_id="00D000000000001AAA",
            s_object_type="Account",
            clusters=[test_cluster],
            policy_name="STANDARD_ENTERPRISE",
        )
        job_id = job.job_id
        assert job.status == BulkJobStatus.PENDING_APPROVAL

        # Unapproved execution must fail with PermissionError / HTTP 403
        with pytest.raises(PermissionError):
            bulk_merge_orchestrator.start_job(job_id)

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            res_unapproved = await client.post(f"/api/bulk-merge/jobs/{job_id}/resume", headers=headers)
            assert res_unapproved.status_code == 403
            assert res_unapproved.json()["code"] == "APPROVAL_REQUIRED"

            # Explicit approval starts execution cleanly
            res_app = await client.post(
                f"/api/bulk-merge/jobs/{job_id}/approve",
                json={"userConfirmed": True, "executeImmediately": True},
                headers=headers,
            )
            assert res_app.status_code == 200
            assert res_app.json()["started"] is True

            job_data = None
            for _ in range(30):
                await asyncio.sleep(0.05)
                res_status = await client.get(f"/api/bulk-merge/jobs/{job_id}", headers=headers)
                assert res_status.status_code == 200
                job_data = res_status.json()
                if job_data["status"] in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "UNCERTAIN"):
                    break

            assert job_data["status"] == "COMPLETED", f"Unexpected job_data: {job_data}"
            assert job_data["successfulMerges"] == 1
            assert job_data["verifiedMerges"] == 1
            assert job_data["items"][0]["verificationStatus"] == "VERIFIED"
            assert len(recorded_txs) == 1
            assert recorded_txs[0]["status"] == "SUCCESS"
            assert len(recorded_txs[0]["fieldChanges"]) >= 1  # Website survived from victim


@pytest.mark.anyio
async def test_bulk_merge_retry_uncertain_and_failed_audit():
    class TempAudit:
        def __init__(self):
            self.txs = []
        def record_transaction(self, tx):
            self.txs.append(tx)

    class TempJobStore:
        def save_job(self, job):
            pass
        def load_all_jobs(self):
            return []

    class SimSoap:
        def __init__(self):
            self.attempts = {}

        async def validate_merge_permissions(self, s_obj):
            return {"ok": True}

        async def verify_records_state(self, s_obj, ids):
            # Before M_UNC merge attempt, V_UNC is active; after ReadTimeout attempt, Salesforce shows it actually merged!
            out = {}
            for rid in ids:
                if rid == "V_UNC" and self.attempts.get("M_UNC", 0) >= 1:
                    out[rid] = {"Id": rid, "IsDeleted": True, "MasterRecordId": "M_UNC"}
                elif rid == "V_RETRY" and self.attempts.get("M_RETRY", 0) >= 2:
                    out[rid] = {"Id": rid, "IsDeleted": True, "MasterRecordId": "M_RETRY"}
                else:
                    out[rid] = {"Id": rid, "IsDeleted": False, "MasterRecordId": None}
            return out

        async def execute_native_merge(self, s_object_type, master_record_id, secondary_record_ids, surviving_fields=None, allow_mock=False):
            self.attempts[master_record_id] = self.attempts.get(master_record_id, 0) + 1
            if master_record_id == "M_RETRY" and self.attempts[master_record_id] == 1:
                raise MergeExecutionError("UNABLE_TO_LOCK_ROW", remaining_victims=secondary_record_ids, is_transient=True, is_uncertain=False)
            if master_record_id == "M_UNC":
                raise MergeExecutionError("ReadTimeout after SOAP post", remaining_victims=secondary_record_ids, is_transient=True, is_uncertain=True)
            if master_record_id == "M_FAIL":
                raise MergeExecutionError("FIELD_CUSTOM_VALIDATION_EXCEPTION", remaining_victims=secondary_record_ids, is_transient=False, is_uncertain=False)
            return {"status": "SUCCESS", "mergedRecordIds": secondary_record_ids}

    audit = TempAudit()
    orch = BulkMergeOrchestrator(soap_merge_client=SimSoap(), audit_store=audit, job_store=TempJobStore())
    orch.RETRY_BACKOFF_SECONDS = [0.01, 0.01]

    clusters = [
        {"matchLabel": "confirmed", "clusterId": "C-RETRY", "confidenceScore": 95, "suggestedMasterId": "M_RETRY", "records": [{"Id": "M_RETRY", "Name": "A"}, {"Id": "V_RETRY", "Name": "A"}]},
        {"matchLabel": "confirmed", "clusterId": "C-UNC", "confidenceScore": 95, "suggestedMasterId": "M_UNC", "records": [{"Id": "M_UNC", "Name": "B"}, {"Id": "V_UNC", "Name": "B"}]},
        {"matchLabel": "confirmed", "clusterId": "C-FAIL", "confidenceScore": 95, "suggestedMasterId": "M_FAIL", "records": [{"Id": "M_FAIL", "Name": "C"}, {"Id": "V_FAIL", "Name": "C"}]},
    ]
    job = orch.create_job("00D000000000001AAA", "Account", clusters, "CONSERVATIVE_HIGH_CONFIDENCE")
    orch.approve_job(job.job_id, user_confirmed=True)
    orch.start_job(job.job_id)

    for _ in range(40):
        await asyncio.sleep(0.03)
        if job.status in (BulkJobStatus.COMPLETED, BulkJobStatus.PARTIALLY_COMPLETED, BulkJobStatus.FAILED, BulkJobStatus.UNCERTAIN):
            break

    assert job.status == BulkJobStatus.PARTIALLY_COMPLETED
    assert job.successful_merges == 2
    assert job.failed_merges == 1
    assert job.items[0].retry_count == 1
    assert job.items[1].verification_status == "VERIFIED_AFTER_UNCERTAIN"
    assert job.items[2].status == "FAILED"
    assert any(tx["status"] == "FAILED" and tx["operationType"] == "FAILED_MERGE" for tx in audit.txs)


@pytest.mark.anyio
async def test_bulk_merge_sqlite_persistence_and_restart_recovery(tmp_path):
    db_file = tmp_path / "bulk_test.db"
    test_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    with patch("app.database.bulk_job_store.SessionLocal", TestSession), patch("app.database.bulk_job_store.init_db"):
        store1 = PersistentBulkJobStore()

        class DummySoap:
            async def validate_merge_permissions(self, s_obj):
                return {"ok": True}
            async def verify_records_state(self, s_obj, ids):
                return {rid: {"Id": rid, "IsDeleted": (rid == "V1"), "MasterRecordId": ("M1" if rid == "V1" else None)} for rid in ids}

        orch1 = BulkMergeOrchestrator(soap_merge_client=DummySoap(), job_store=store1)
        clusters = [
            {"matchLabel": "confirmed", "clusterId": "REC-1", "confidenceScore": 95, "suggestedMasterId": "M1", "records": [{"Id": "M1", "Name": "X"}, {"Id": "V1", "Name": "X"}]},
        ]
        job = orch1.create_job("00D000000000001AAA", "Account", clusters, "STANDARD_ENTERPRISE")
        orch1.approve_job(job.job_id, True)
        # Simulate mid-flight interruption before restart
        job.status = BulkJobStatus.RUNNING
        job.items[0].status = "RUNNING"
        store1.save_job(job)

        # Fresh orchestrator simulates backend restart
        orch2 = BulkMergeOrchestrator(soap_merge_client=DummySoap(), job_store=store1)
        assert job.job_id in orch2.jobs
        recovered = orch2.jobs[job.job_id]
        assert recovered.status == BulkJobStatus.PAUSED
        assert recovered.items[0].status == "UNCERTAIN"
        assert recovered.items[0].verification_status == "REQUIRES_STATE_RECONCILIATION"

        # Resuming after restart must verify Salesforce state without re-merging already-merged victim
        orch2.start_job(job.job_id)
        for _ in range(30):
            await asyncio.sleep(0.03)
            if recovered.status in (BulkJobStatus.COMPLETED, BulkJobStatus.FAILED, BulkJobStatus.UNCERTAIN):
                break
        assert recovered.status == BulkJobStatus.COMPLETED
        assert recovered.items[0].verification_status == "VERIFIED_AFTER_UNCERTAIN"
    test_engine.dispose()


@pytest.mark.anyio
async def test_bulk_merge_pause_resume_and_cancel():
    class TempAudit:
        def __init__(self):
            self.txs = []
        def record_transaction(self, tx):
            self.txs.append(tx)

    class TempJobStore:
        def save_job(self, job):
            pass
        def load_all_jobs(self):
            return []

    class SlowSoap:
        def __init__(self):
            self.merged = set()

        async def validate_merge_permissions(self, s_obj):
            return {"ok": True}

        async def verify_records_state(self, s_obj, ids):
            return {
                rid: {"Id": rid, "IsDeleted": (rid in self.merged), "MasterRecordId": (f"M{rid[1:]}" if rid in self.merged else None)}
                for rid in ids
            }

        async def execute_native_merge(self, s_object_type, master_record_id, secondary_record_ids, surviving_fields=None, allow_mock=False):
            await asyncio.sleep(0.06)
            self.merged.update(secondary_record_ids)
            return {"status": "SUCCESS", "mergedRecordIds": secondary_record_ids}

    orch = BulkMergeOrchestrator(soap_merge_client=SlowSoap(), audit_store=TempAudit(), job_store=TempJobStore())
    clusters = [
        {"matchLabel": "confirmed", "clusterId": f"PRC-{k}", "confidenceScore": 95, "suggestedMasterId": f"M{k}", "records": [{"Id": f"M{k}", "Name": "Co"}, {"Id": f"V{k}", "Name": "Co"}]}
        for k in range(5)
    ]
    job = orch.create_job("00D000000000001AAA", "Account", clusters, "STANDARD_ENTERPRISE")
    orch.approve_job(job.job_id, user_confirmed=True)
    assert orch.start_job(job.job_id) is True

    # Pause after first cluster
    await asyncio.sleep(0.08)
    assert orch.pause_job(job.job_id) is True
    for _ in range(20):
        await asyncio.sleep(0.03)
        if job.status == BulkJobStatus.PAUSED:
            break
    assert job.status == BulkJobStatus.PAUSED
    paused_success = job.successful_merges
    assert 1 <= paused_success < 5

    # Resume and verify completion
    assert orch.start_job(job.job_id) is True
    for _ in range(40):
        await asyncio.sleep(0.04)
        if job.status == BulkJobStatus.COMPLETED:
            break
    assert job.status == BulkJobStatus.COMPLETED
    assert job.successful_merges == 5

    # Test cancel on a newly approved job
    job2 = orch.create_job("00D000000000001AAA", "Account", clusters, "STANDARD_ENTERPRISE")
    orch.approve_job(job2.job_id, user_confirmed=True)
    assert orch.cancel_job(job2.job_id) is True
    assert job2.status == BulkJobStatus.CANCELLED


@pytest.mark.anyio
async def test_bulk_merge_preflight_validation_failures_and_ambiguous_uncertain():
    class TempAudit:
        def __init__(self):
            self.txs = []
        def record_transaction(self, tx):
            self.txs.append(tx)

    class TempJobStore:
        def save_job(self, job):
            pass
        def load_all_jobs(self):
            return []

    class EdgeSoap:
        async def validate_merge_permissions(self, s_obj):
            return {"ok": True}

        async def verify_records_state(self, s_obj, ids):
            if "M_DEL" in ids:
                return {"M_DEL": {"Id": "M_DEL", "IsDeleted": True, "MasterRecordId": None}, "V_DEL": {"Id": "V_DEL", "IsDeleted": False}}
            if "M_AMB" in ids:
                # Simulate queryAll error during uncertain state verification -> UNVERIFIABLE -> halts as UNCERTAIN
                if getattr(self, "amb_called", False):
                    raise RuntimeError("Salesforce queryAll unreachable")
                self.amb_called = True
                return {"M_AMB": {"Id": "M_AMB", "IsDeleted": False}, "V_AMB": {"Id": "V_AMB", "IsDeleted": False}}
            return {}

        async def execute_native_merge(self, s_object_type, master_record_id, secondary_record_ids, surviving_fields=None, allow_mock=False):
            if master_record_id == "M_AMB":
                raise MergeExecutionError("ReadTimeout mid-SOAP", remaining_victims=secondary_record_ids, is_transient=True, is_uncertain=True)
            raise AssertionError("execute_native_merge must NOT be called when preflight fails!")

    audit = TempAudit()
    orch = BulkMergeOrchestrator(soap_merge_client=EdgeSoap(), audit_store=audit, job_store=TempJobStore())
    clusters = [
        {"matchLabel": "confirmed", "clusterId": "PRE-FAIL", "confidenceScore": 95, "suggestedMasterId": "M_DEL", "records": [{"Id": "M_DEL", "Name": "Deleted"}, {"Id": "V_DEL", "Name": "Deleted"}]},
        {"matchLabel": "confirmed", "clusterId": "UNC-HALT", "confidenceScore": 95, "suggestedMasterId": "M_AMB", "records": [{"Id": "M_AMB", "Name": "Amb"}, {"Id": "V_AMB", "Name": "Amb"}]},
    ]
    job = orch.create_job("00D000000000001AAA", "Account", clusters, "CONSERVATIVE_HIGH_CONFIDENCE")
    orch.approve_job(job.job_id, True)
    orch.start_job(job.job_id)

    for _ in range(40):
        await asyncio.sleep(0.03)
        if job.status in (BulkJobStatus.COMPLETED, BulkJobStatus.PARTIALLY_COMPLETED, BulkJobStatus.FAILED, BulkJobStatus.UNCERTAIN):
            break

    assert job.items[0].status == "FAILED"
    assert job.items[0].verification_status == "PREFLIGHT_FAILED"
    assert job.items[1].status == "UNCERTAIN"
    assert job.items[1].verification_status == "UNCERTAIN_STATE"
    assert any(tx["operationType"] == "FAILED_MERGE" for tx in audit.txs)
    assert any(tx["operationType"] == "UNCERTAIN_MERGE" for tx in audit.txs)

