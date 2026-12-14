import asyncio
import hashlib
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from app.database.audit_store import persistent_audit_store
from app.database.bulk_job_store import persistent_bulk_job_store
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.soap_merge import MergeExecutionError, salesforce_soap_merge_client
from app.salesforce.token_storage import oauth_token_storage


class BulkJobStatus(str, Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    CANCELLED = "CANCELLED"


class MergePolicy:
    def __init__(
        self,
        name: str,
        description: str,
        min_confidence_score: int = 85,
        master_selection_strategy: str = "COMPLETENESS",  # COMPLETENESS, OLDEST, NEWEST
        conflict_strategy: str = "FILL_EMPTY",           # FILL_EMPTY, MASTER_PRIORITY
        batch_review_mode: str = "EXPLICIT_BATCH_APPROVAL",
    ):
        self.name = name
        self.description = description
        self.min_confidence_score = min_confidence_score
        self.master_selection_strategy = master_selection_strategy
        self.conflict_strategy = conflict_strategy
        # Security guardrail: unattended execution is always prohibited.
        # Explicit bulk job approval is mandatory regardless of policy preset.
        self.skip_review_required = False
        self.batch_review_mode = batch_review_mode
        # Finding B-4: a score alone is never sufficient. Only clusters the matcher labelled
        # "confirmed" (zero hard conflicts) may enter a bulk job — regardless of policy preset.
        self.required_match_label = "confirmed"
        self.allow_hard_conflicts = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "minConfidenceScore": self.min_confidence_score,
            "masterSelectionStrategy": self.master_selection_strategy,
            "conflictStrategy": self.conflict_strategy,
            "skipReviewRequired": False,
            "approvalRequired": True,
            "batchReviewMode": self.batch_review_mode,
            "requiredMatchLabel": self.required_match_label,
            "allowReviewRequiredClusters": False,
        }


MATCH_LABEL_CONFIRMED = "confirmed"
MATCH_LABEL_REVIEW_REQUIRED = "review_required"


def _resolve_cluster_match_label(cluster: Dict[str, Any]) -> str:
    """
    Finding B-4: derives the persisted label for a cluster coming from either the full-scan engine
    (``matchLabel``/``matchClassification``) or the legacy quick-scan path (which never emits one).

    Fails CLOSED: a cluster with no explicit label is treated as review_required unless its
    classification is exactly CONFIRMED_DUPLICATE and it carries no conflicting fields.
    """
    explicit = str(cluster.get("matchLabel") or "").strip().lower()
    if explicit in (MATCH_LABEL_CONFIRMED, MATCH_LABEL_REVIEW_REQUIRED):
        return explicit
    if cluster.get("conflictingFields") or cluster.get("hardConflictReasons") or cluster.get("hardConflicts"):
        return MATCH_LABEL_REVIEW_REQUIRED
    classification = str(cluster.get("matchClassification") or "").strip().upper()
    if classification == "CONFIRMED_DUPLICATE":
        return MATCH_LABEL_CONFIRMED
    return MATCH_LABEL_REVIEW_REQUIRED


AVAILABLE_POLICIES = {
    "CONSERVATIVE_HIGH_CONFIDENCE": MergePolicy(
        name="CONSERVATIVE_HIGH_CONFIDENCE",
        description="Merges only confirmed duplicates (confidence >= 90%) using highest field completeness; explicit approval required",
        min_confidence_score=90,
        master_selection_strategy="COMPLETENESS",
        conflict_strategy="FILL_EMPTY",
        batch_review_mode="EXPLICIT_BATCH_APPROVAL",
    ),
    "STANDARD_ENTERPRISE": MergePolicy(
        name="STANDARD_ENTERPRISE",
        description="Standard enterprise policy: merges clusters with confidence >= 85%; explicit approval required",
        min_confidence_score=85,
        master_selection_strategy="COMPLETENESS",
        conflict_strategy="FILL_EMPTY",
        batch_review_mode="EXPLICIT_BATCH_APPROVAL",
    ),
    "AGGRESSIVE_CLEANUP": MergePolicy(
        name="AGGRESSIVE_CLEANUP",
        description="Broad resolution threshold (confidence >= 75%); explicit approval and cluster audit mandatory",
        min_confidence_score=75,
        master_selection_strategy="COMPLETENESS",
        conflict_strategy="FILL_EMPTY",
        batch_review_mode="STRICT_CLUSTER_REVIEW",
    ),
}


class BulkMergeItem:
    def __init__(
        self,
        item_id: str,
        cluster_id: str,
        master_record_id: str,
        victim_record_ids: List[str],
        confidence_score: int,
        surviving_fields: Dict[str, Any],
        field_changes: Optional[List[Dict[str, Any]]] = None,
        match_label: str = "review_required",
        hard_conflicts: Optional[List[str]] = None,
    ):
        self.item_id = item_id
        self.cluster_id = cluster_id
        self.master_record_id = master_record_id
        self.victim_record_ids = victim_record_ids
        self.merged_victim_ids: List[str] = []
        self.confidence_score = confidence_score
        self.surviving_fields = surviving_fields
        self.field_changes = field_changes or []
        # Finding B-4: the match *label* (not just the score) decides bulk eligibility.
        self.match_label = str(match_label or "review_required")
        self.hard_conflicts = list(hard_conflicts or [])
        self.status = "PENDING"  # PENDING, VALIDATING, RUNNING, RETRYING, SUCCESS, PARTIAL, UNCERTAIN, FAILED, SKIPPED
        self.retry_count = 0
        self.verification_status = "NOT_VERIFIED"
        self.error_message: Optional[str] = None
        self.duration_ms: int = 0
        self.executed_at: Optional[str] = None
        self.transaction_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "itemId": self.item_id,
            "clusterId": self.cluster_id,
            "masterRecordId": self.master_record_id,
            "victimRecordIds": self.victim_record_ids,
            "mergedVictimIds": self.merged_victim_ids,
            "confidenceScore": self.confidence_score,
            "matchLabel": self.match_label,
            "hardConflicts": self.hard_conflicts,
            "status": self.status,
            "retryCount": self.retry_count,
            "verificationStatus": self.verification_status,
            "fieldChangesCount": len(self.field_changes),
            "errorMessage": self.error_message,
            "durationMs": self.duration_ms,
            "executedAt": self.executed_at,
            "transactionId": self.transaction_id,
        }


class BulkMergeJob:
    def __init__(
        self,
        job_id: str,
        org_id: str,
        s_object_type: str,
        policy: MergePolicy,
        items: List[BulkMergeItem],
    ):
        self.job_id = job_id
        self.org_id = org_id
        self.s_object_type = s_object_type
        self.policy = policy
        self.items = items
        self.status = BulkJobStatus.PENDING_APPROVAL
        self.approval_required = True
        self.approved_by: Optional[str] = None
        self.approved_at: Optional[str] = None
        self.approval_notes: Optional[str] = None
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.started_at: Optional[str] = None
        self.completed_at: Optional[str] = None
        self.current_cluster_index: int = 0
        self.successful_merges: int = 0
        self.failed_merges: int = 0
        self.skipped_merges: int = 0
        self.uncertain_merges: int = 0
        self.verified_merges: int = 0
        self.error_summary: Optional[str] = None
        self._pause_requested: bool = False
        self._cancel_requested: bool = False

    @property
    def total_clusters(self) -> int:
        return len(self.items)

    @property
    def processed_clusters(self) -> int:
        return self.successful_merges + self.failed_merges + self.skipped_merges + self.uncertain_merges

    @property
    def progress_percentage(self) -> float:
        if not self.items:
            return 100.0
        return round((self.processed_clusters / len(self.items)) * 100.0, 1)

    def recalculate_counters(self) -> None:
        self.successful_merges = sum(1 for i in self.items if i.status == "SUCCESS")
        self.failed_merges = sum(1 for i in self.items if i.status in ("FAILED", "PARTIAL"))
        self.skipped_merges = sum(1 for i in self.items if i.status == "SKIPPED")
        self.uncertain_merges = sum(1 for i in self.items if i.status == "UNCERTAIN")
        self.verified_merges = sum(
            1 for i in self.items if i.verification_status in ("VERIFIED", "VERIFIED_AFTER_UNCERTAIN")
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "jobId": self.job_id,
            "orgId": self.org_id,
            "sObjectType": self.s_object_type,
            "status": self.status.value,
            "approvalRequired": self.approval_required,
            "approvedBy": self.approved_by,
            "approvedAt": self.approved_at,
            "approvalNotes": self.approval_notes,
            "policy": self.policy.to_dict(),
            "totalClusters": self.total_clusters,
            "processedClusters": self.processed_clusters,
            "successfulMerges": self.successful_merges,
            "failedMerges": self.failed_merges,
            "skippedMerges": self.skipped_merges,
            "uncertainMerges": self.uncertain_merges,
            "verifiedMerges": self.verified_merges,
            "currentClusterIndex": self.current_cluster_index,
            "progressPercentage": self.progress_percentage,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "completedAt": self.completed_at,
            "errorSummary": self.error_summary,
            "items": [item.to_dict() for item in self.items],
        }


class BulkMergeOrchestrator:
    """
    Enterprise Asynchronous Bulk Merge Orchestrator.
    Enforces SQLite persistence, restart recovery, mandatory bulk approval gating,
    live Salesforce preflight validation, transient retries, uncertain-outcome reconciliation,
    post-merge verification, and complete audit logging.
    """

    MAX_TRANSIENT_RETRIES = 2
    RETRY_BACKOFF_SECONDS = [0.5, 1.5]

    def __init__(
        self,
        soap_merge_client=None,
        record_service=None,
        audit_store=None,
        job_store=None,
        token_storage=None,
    ):
        self.soap_merge_client = soap_merge_client or salesforce_soap_merge_client
        self.record_service = record_service or salesforce_record_service
        self.audit_store = audit_store or persistent_audit_store
        self.job_store = job_store or persistent_bulk_job_store
        self.token_storage = token_storage or oauth_token_storage
        self.jobs: Dict[str, BulkMergeJob] = {}
        self._active_worker_tasks: Dict[str, asyncio.Task] = {}

        self._recover_persisted_jobs()

    def _recover_persisted_jobs(self) -> None:
        """Loads persisted bulk jobs from SQLite and safely recovers interrupted jobs."""
        try:
            saved_rows = self.job_store.load_all_jobs()
        except Exception:
            return

        for row in saved_rows:
            p_name = row.get("policyName") or "CONSERVATIVE_HIGH_CONFIDENCE"
            policy = AVAILABLE_POLICIES.get(p_name)
            if not policy:
                pd = row.get("policyDict") or {}
                policy = MergePolicy(
                    name=p_name,
                    description=pd.get("description", ""),
                    min_confidence_score=int(pd.get("minConfidenceScore", 85)),
                    master_selection_strategy=pd.get("masterSelectionStrategy", "COMPLETENESS"),
                    conflict_strategy=pd.get("conflictStrategy", "FILL_EMPTY"),
                )

            items: List[BulkMergeItem] = []
            interrupted_item = False
            for it in row.get("items", []):
                item = BulkMergeItem(
                    item_id=it["itemId"],
                    cluster_id=it["clusterId"],
                    master_record_id=it["masterRecordId"],
                    victim_record_ids=it["victimRecordIds"],
                    confidence_score=it["confidenceScore"],
                    surviving_fields=it.get("survivingFields") or {},
                    field_changes=it.get("fieldChanges") or [],
                    # Fail closed on restore: a job persisted before Wave 2 has no label, and must
                    # therefore come back as review_required rather than executable.
                    match_label=it.get("matchLabel") or "review_required",
                    hard_conflicts=it.get("hardConflicts") or [],
                )
                item.merged_victim_ids = it.get("mergedVictimIds") or []
                item.status = it.get("status", "PENDING")
                item.retry_count = int(it.get("retryCount", 0))
                item.verification_status = it.get("verificationStatus", "NOT_VERIFIED")
                item.error_message = it.get("errorMessage")
                item.duration_ms = int(it.get("durationMs", 0))
                item.executed_at = it.get("executedAt")
                item.transaction_id = it.get("transactionId")

                # Any cluster mid-flight at process termination must enter UNCERTAIN for state check before retry
                if item.status in ("RUNNING", "VALIDATING", "RETRYING"):
                    item.status = "UNCERTAIN"
                    item.verification_status = "REQUIRES_STATE_RECONCILIATION"
                    item.error_message = "Interrupted during execution by backend restart; Salesforce state verification required before retry."
                    interrupted_item = True

                items.append(item)

            job = BulkMergeJob(
                job_id=row["jobId"],
                org_id=row["orgId"],
                s_object_type=row["sObjectType"],
                policy=policy,
                items=items,
            )
            try:
                job.status = BulkJobStatus(row["status"])
            except Exception:
                job.status = BulkJobStatus.PAUSED
            job.approval_required = bool(row.get("approvalRequired", True))
            job.approved_by = row.get("approvedBy")
            job.approved_at = row.get("approvedAt")
            job.approval_notes = row.get("approvalNotes")
            job.created_at = row.get("createdAt") or job.created_at
            job.started_at = row.get("startedAt")
            job.completed_at = row.get("completedAt")
            job.error_summary = row.get("errorSummary")

            if job.status == BulkJobStatus.RUNNING or interrupted_item:
                job.status = BulkJobStatus.PAUSED
                job.error_summary = "Job interrupted by backend restart. Resume will verify uncertain items against Salesforce before continuing."
                # Rewind current_cluster_index to earliest non-terminal or UNCERTAIN item
                resume_idx = 0
                for idx, it in enumerate(job.items):
                    if it.status in ("PENDING", "UNCERTAIN"):
                        resume_idx = idx
                        break
                    resume_idx = idx + 1
                job.current_cluster_index = resume_idx
                job.recalculate_counters()
                try:
                    self.job_store.save_job(job)
                except Exception:
                    pass
            else:
                job.current_cluster_index = int(row.get("currentClusterIndex", 0))
                job.recalculate_counters()

            self.jobs[job.job_id] = job

    def _persist_job(self, job: BulkMergeJob) -> None:
        try:
            job.recalculate_counters()
            self.job_store.save_job(job)
        except Exception:
            pass

    def get_policies(self) -> List[Dict[str, Any]]:
        return [p.to_dict() for p in AVAILABLE_POLICIES.values()]

    def create_job(
        self,
        org_id: str,
        s_object_type: str,
        clusters: List[Dict[str, Any]],
        policy_name: str = "CONSERVATIVE_HIGH_CONFIDENCE",
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> BulkMergeJob:
        policy = AVAILABLE_POLICIES.get(policy_name, AVAILABLE_POLICIES["CONSERVATIVE_HIGH_CONFIDENCE"])
        job_id = f"JOB-BULK-{hashlib.sha256(f'{org_id}_{s_object_type}_{time.time()}'.encode()).hexdigest()[:12]}"

        items: List[BulkMergeItem] = []
        for idx, c in enumerate(clusters):
            cid = c.get("clusterId", f"CL-{idx}")
            records = c.get("records", [])
            conf = int(c.get("confidenceScore", 90))

            if len(records) < 2:
                continue

            # Finding B-4: reject "review_required" clusters even when the score is 100. A bulk
            # merge is unattended per-cluster, so a human must never be bypassed for a pair the
            # matcher only flagged for review.
            cluster_label = _resolve_cluster_match_label(c)
            cluster_hard = list(c.get("hardConflicts") or c.get("hardConflictReasons") or [])
            if cluster_label != policy.required_match_label or cluster_hard:
                continue

            master_id = c.get("suggestedMasterId")
            if not master_id:
                master_id, _ = FieldSurvivorshipEngine.select_suggested_master(
                    records,
                    strategy=policy.master_selection_strategy,
                    describe_meta=describe_meta,
                    s_object_type=s_object_type,
                )
            victims = [r.get("Id") for r in records if r.get("Id") and r.get("Id") != master_id]
            if not victims:
                continue

            surv_plan = FieldSurvivorshipEngine.build_survivorship_plan(
                records,
                master_id,
                conflict_strategy=policy.conflict_strategy,
                describe_meta=describe_meta,
            )

            item = BulkMergeItem(
                item_id=f"ITEM-{job_id[-8:]}-{idx:04d}-{cid}",
                cluster_id=cid,
                master_record_id=master_id,
                victim_record_ids=victims,
                confidence_score=conf,
                surviving_fields=surv_plan["survivingFields"],
                field_changes=surv_plan["fieldChanges"],
                match_label=cluster_label,
                hard_conflicts=cluster_hard,
            )
            items.append(item)

        job = BulkMergeJob(job_id, org_id, s_object_type, policy, items)
        self.jobs[job_id] = job
        self._persist_job(job)
        return job

    def approve_job(
        self,
        job_id: str,
        user_confirmed: bool = False,
        approved_by: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> BulkMergeJob:
        job = self.jobs.get(job_id)
        if not job:
            raise KeyError(f"Job {job_id} not found")
        if user_confirmed is not True:
            raise PermissionError("Explicit user confirmation (userConfirmed=true) is required to approve bulk merge job")
        if job.status in (BulkJobStatus.CANCELLED, BulkJobStatus.COMPLETED):
            raise ValueError(f"Job {job_id} in terminal state {job.status.value} cannot be approved")

        job.status = BulkJobStatus.APPROVED
        job.approved_by = approved_by or "ExtensionUser"
        job.approved_at = datetime.now(timezone.utc).isoformat()
        job.approval_notes = notes
        self._persist_job(job)
        return job

    def start_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False

        # Security Gate: Never execute unapproved bulk merge jobs
        if job.status == BulkJobStatus.PENDING_APPROVAL or not job.approved_at:
            raise PermissionError(
                f"APPROVAL_REQUIRED: Bulk merge job {job_id} must be explicitly approved via /approve before execution"
            )

        if job.status not in (BulkJobStatus.APPROVED, BulkJobStatus.QUEUED, BulkJobStatus.PAUSED):
            return False

        job.status = BulkJobStatus.RUNNING
        job._pause_requested = False
        job._cancel_requested = False
        job.error_summary = None
        if not job.started_at:
            job.started_at = datetime.now(timezone.utc).isoformat()
        self._persist_job(job)

        task = asyncio.create_task(self._process_job_queue(job))
        self._active_worker_tasks[job_id] = task
        return True

    def pause_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status != BulkJobStatus.RUNNING:
            return False
        job._pause_requested = True
        self._persist_job(job)
        return True

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status in (BulkJobStatus.COMPLETED, BulkJobStatus.CANCELLED):
            return False
        job._cancel_requested = True
        job.status = BulkJobStatus.CANCELLED
        job.completed_at = datetime.now(timezone.utc).isoformat()
        self._persist_job(job)
        return True

    async def _preflight_validate_item(self, job: BulkMergeJob, item: BulkMergeItem) -> Dict[str, Any]:
        """
        Live Salesforce pre-merge validation:
        1. Verify active org matches job.org_id and is not a mock fixture.
        2. Verify Salesforce permissions (updateable, deletable, mergeable).
        3. Query live Salesforce /queryAll state of master & victim records.
        """
        active = self.token_storage.get_active_authorization()
        if not active:
            return {"ok": False, "fatal": True, "reason": "No active Salesforce organization connected"}
        if active.org_id != job.org_id:
            return {
                "ok": False,
                "fatal": True,
                "reason": f"Organization mismatch: job targets {job.org_id}, active org is {active.org_id}",
            }
        if active.is_mock:
            return {
                "ok": False,
                "fatal": True,
                "reason": "Mock org fixture detected; bulk live merge is forbidden on mock orgs",
            }

        perm = await self.soap_merge_client.validate_merge_permissions(job.s_object_type)
        if not perm.get("ok"):
            return {"ok": False, "fatal": False, "reason": perm.get("reason", "Permission denied")}

        all_ids = [item.master_record_id] + list(item.victim_record_ids)
        states = await self.soap_merge_client.verify_records_state(job.s_object_type, all_ids)

        master_state = states.get(item.master_record_id)
        if not master_state:
            return {"ok": False, "fatal": False, "reason": f"Master record {item.master_record_id} does not exist in Salesforce"}
        if master_state.get("IsDeleted"):
            return {"ok": False, "fatal": False, "reason": f"Master record {item.master_record_id} is already deleted in Salesforce"}

        remaining_victims: List[str] = []
        already_merged: List[str] = []
        for vid in item.victim_record_ids:
            v_state = states.get(vid)
            if not v_state:
                return {"ok": False, "fatal": False, "reason": f"Victim record {vid} does not exist in Salesforce"}
            if v_state.get("IsDeleted"):
                if v_state.get("MasterRecordId") == item.master_record_id:
                    already_merged.append(vid)
                else:
                    return {
                        "ok": False,
                        "fatal": False,
                        "reason": f"Victim {vid} already deleted/merged into different master ({v_state.get('MasterRecordId')})",
                    }
            else:
                remaining_victims.append(vid)

        return {
            "ok": True,
            "alreadyMerged": already_merged,
            "remainingVictims": remaining_victims,
        }

    async def _reconcile_uncertain_state(
        self, job: BulkMergeJob, item: BulkMergeItem
    ) -> Dict[str, Any]:
        """
        Queries live Salesforce state before any retry after timeout or crash interruption.
        Prevents duplicate merges or corrupt partial state.
        """
        all_ids = [item.master_record_id] + list(item.victim_record_ids)
        try:
            states = await self.soap_merge_client.verify_records_state(job.s_object_type, all_ids)
        except Exception as exc:
            return {"status": "UNVERIFIABLE", "reason": f"State verification query failed: {exc}"}

        master_state = states.get(item.master_record_id)
        if not master_state or master_state.get("IsDeleted"):
            return {
                "status": "AMBIGUOUS",
                "reason": f"Master record {item.master_record_id} missing or deleted during uncertain merge check",
            }

        merged_ids: List[str] = []
        unmerged_ids: List[str] = []
        other_deleted: List[str] = []

        for vid in item.victim_record_ids:
            v_state = states.get(vid)
            if not v_state:
                other_deleted.append(vid)
            elif v_state.get("IsDeleted"):
                if v_state.get("MasterRecordId") == item.master_record_id:
                    merged_ids.append(vid)
                else:
                    other_deleted.append(vid)
            else:
                unmerged_ids.append(vid)

        if other_deleted:
            return {
                "status": "AMBIGUOUS",
                "mergedIds": merged_ids,
                "unmergedIds": unmerged_ids,
                "reason": f"Victims {other_deleted} missing or merged into another master",
            }
        if not unmerged_ids and len(merged_ids) == len(item.victim_record_ids):
            return {"status": "ALL_MERGED", "mergedIds": merged_ids, "unmergedIds": []}
        return {"status": "PARTIAL_OR_UNMERGED", "mergedIds": merged_ids, "unmergedIds": unmerged_ids}

    def _record_audit_outcome(
        self,
        job: BulkMergeJob,
        item: BulkMergeItem,
        status: str,
        error_msg: Optional[str] = None,
    ) -> None:
        item.transaction_id = item.transaction_id or (
            f"TX-BULK-{hashlib.sha256(f'{job.job_id}_{item.item_id}_{time.time()}'.encode()).hexdigest()[:12]}"
        )
        op_type = "BULK_MERGE"
        if status == "FAILED" or status == "PARTIAL":
            op_type = "FAILED_MERGE"
        elif status == "UNCERTAIN":
            op_type = "UNCERTAIN_MERGE"

        tx_dict = {
            "transactionId": item.transaction_id,
            "orgId": job.org_id,
            "sObjectType": job.s_object_type,
            "masterRecordId": item.master_record_id,
            "duplicateRecordIds": item.victim_record_ids,
            "status": status,
            "operationType": op_type,
            "source": "SALESFORCE_LIVE",
            "isMock": False,
            "errorMessage": error_msg,
            "durationMs": item.duration_ms,
            "fieldChanges": item.field_changes if status == "SUCCESS" else [],
        }
        try:
            self.audit_store.record_transaction(tx_dict)
        except Exception:
            pass

    async def _execute_cluster_item(self, job: BulkMergeJob, item: BulkMergeItem) -> None:
        t0 = time.time()

        # If recovering an UNCERTAIN item from backend restart, verify Salesforce state first!
        if item.status == "UNCERTAIN":
            recon = await self._reconcile_uncertain_state(job, item)
            if recon["status"] == "ALL_MERGED":
                item.merged_victim_ids = recon["mergedIds"]
                item.status = "SUCCESS"
                item.verification_status = "VERIFIED_AFTER_UNCERTAIN"
                item.error_message = None
                item.executed_at = datetime.now(timezone.utc).isoformat()
                item.duration_ms = int((time.time() - t0) * 1000)
                self._record_audit_outcome(job, item, "SUCCESS")
                return
            elif recon["status"] in ("UNVERIFIABLE", "AMBIGUOUS"):
                item.status = "UNCERTAIN"
                item.verification_status = "UNCERTAIN_STATE"
                item.error_message = recon.get("reason")
                item.executed_at = datetime.now(timezone.utc).isoformat()
                item.duration_ms = int((time.time() - t0) * 1000)
                self._record_audit_outcome(job, item, "UNCERTAIN", item.error_message)
                return
            else:
                item.merged_victim_ids = recon["mergedIds"]
                victims_to_merge = recon["unmergedIds"]
        else:
            # 1. Policy threshold check
            if item.confidence_score < job.policy.min_confidence_score:
                item.status = "SKIPPED"
                item.verification_status = "SKIPPED_BY_POLICY"
                item.error_message = (
                    f"Skipped: Confidence score ({item.confidence_score}%) below policy threshold "
                    f"({job.policy.min_confidence_score}%)"
                )
                return

            # 1b. Finding B-4: the match label is a hard gate, independent of the score.
            if item.match_label != job.policy.required_match_label or item.hard_conflicts:
                item.status = "SKIPPED"
                item.verification_status = "SKIPPED_REVIEW_REQUIRED"
                item.error_message = (
                    "Skipped: cluster is not a confirmed duplicate "
                    f"(matchLabel={item.match_label}"
                    + (f", hard conflicts: {', '.join(item.hard_conflicts)}" if item.hard_conflicts else "")
                    + "). Bulk merge never processes review-required clusters."
                )
                return

            # 2. Live Salesforce pre-merge validation
            item.status = "VALIDATING"
            self._persist_job(job)
            preflight = await self._preflight_validate_item(job, item)
            if not preflight.get("ok"):
                item.status = "FAILED"
                item.verification_status = "PREFLIGHT_FAILED"
                item.error_message = preflight.get("reason")
                item.duration_ms = int((time.time() - t0) * 1000)
                item.executed_at = datetime.now(timezone.utc).isoformat()
                self._record_audit_outcome(job, item, "FAILED", item.error_message)
                if preflight.get("fatal"):
                    job.error_summary = preflight.get("reason")
                    job._pause_requested = True
                return

            item.merged_victim_ids = list(preflight.get("alreadyMerged", []))
            victims_to_merge = list(preflight.get("remainingVictims", []))
            if not victims_to_merge and len(item.merged_victim_ids) == len(item.victim_record_ids):
                item.status = "SUCCESS"
                item.verification_status = "ALREADY_MERGED_VERIFIED"
                item.duration_ms = int((time.time() - t0) * 1000)
                item.executed_at = datetime.now(timezone.utc).isoformat()
                self._record_audit_outcome(job, item, "SUCCESS")
                return

        # 3. Execute with transient retry & uncertain-outcome verification
        attempt = 0
        fields_patch_pending = bool(item.surviving_fields)
        while True:
            item.status = "RETRYING" if attempt > 0 else "RUNNING"
            item.retry_count = attempt
            self._persist_job(job)

            try:
                merge_res = await self.soap_merge_client.execute_native_merge(
                    s_object_type=job.s_object_type,
                    master_record_id=item.master_record_id,
                    secondary_record_ids=victims_to_merge,
                    surviving_fields=item.surviving_fields if fields_patch_pending else None,
                    allow_mock=False,
                )
                fields_patch_pending = False

                newly_merged = merge_res.get("mergedRecordIds") or victims_to_merge
                for vid in newly_merged:
                    if vid not in item.merged_victim_ids:
                        item.merged_victim_ids.append(vid)

                # 4. Post-merge live verification against Salesforce
                post_recon = await self._reconcile_uncertain_state(job, item)
                item.duration_ms = int((time.time() - t0) * 1000)
                item.executed_at = datetime.now(timezone.utc).isoformat()

                if post_recon["status"] == "ALL_MERGED":
                    item.status = "SUCCESS"
                    item.verification_status = "VERIFIED"
                    item.error_message = None
                    self._record_audit_outcome(job, item, "SUCCESS")
                else:
                    item.status = "UNCERTAIN"
                    item.verification_status = "POST_MERGE_VERIFICATION_MISMATCH"
                    item.error_message = post_recon.get("reason") or "Post-merge queryAll could not verify all merged victims"
                    self._record_audit_outcome(job, item, "UNCERTAIN", item.error_message)
                return

            except MergeExecutionError as mee:
                for vid in mee.merged_so_far:
                    if vid not in item.merged_victim_ids:
                        item.merged_victim_ids.append(vid)
                # Preserve surviving_fields on retry only if failure happened during master PATCH (before SOAP merge)
                if mee.merged_so_far or "SOAP merge" in str(mee):
                    fields_patch_pending = False

                if mee.is_uncertain:
                    # Must query Salesforce state BEFORE any retry!
                    recon = await self._reconcile_uncertain_state(job, item)
                    if recon["status"] == "ALL_MERGED":
                        item.merged_victim_ids = recon["mergedIds"]
                        item.status = "SUCCESS"
                        item.verification_status = "VERIFIED_AFTER_UNCERTAIN"
                        item.error_message = None
                        item.duration_ms = int((time.time() - t0) * 1000)
                        item.executed_at = datetime.now(timezone.utc).isoformat()
                        self._record_audit_outcome(job, item, "SUCCESS")
                        return
                    elif recon["status"] == "PARTIAL_OR_UNMERGED" and attempt < self.MAX_TRANSIENT_RETRIES:
                        item.merged_victim_ids = recon["mergedIds"]
                        victims_to_merge = recon["unmergedIds"]
                        backoff = self.RETRY_BACKOFF_SECONDS[min(attempt, len(self.RETRY_BACKOFF_SECONDS) - 1)]
                        attempt += 1
                        await asyncio.sleep(backoff)
                        continue
                    else:
                        item.status = "UNCERTAIN"
                        item.verification_status = "UNCERTAIN_STATE"
                        item.error_message = f"{mee} | Reconciliation: {recon.get('reason')}"
                        item.duration_ms = int((time.time() - t0) * 1000)
                        item.executed_at = datetime.now(timezone.utc).isoformat()
                        self._record_audit_outcome(job, item, "UNCERTAIN", item.error_message)
                        return

                if mee.is_transient and attempt < self.MAX_TRANSIENT_RETRIES:
                    victims_to_merge = mee.remaining_victims or victims_to_merge
                    backoff = self.RETRY_BACKOFF_SECONDS[min(attempt, len(self.RETRY_BACKOFF_SECONDS) - 1)]
                    attempt += 1
                    await asyncio.sleep(backoff)
                    continue

                item.status = "PARTIAL" if item.merged_victim_ids else "FAILED"
                item.verification_status = "EXECUTION_FAILED"
                item.error_message = str(mee)
                item.duration_ms = int((time.time() - t0) * 1000)
                item.executed_at = datetime.now(timezone.utc).isoformat()
                self._record_audit_outcome(job, item, item.status, item.error_message)
                return

            except Exception as ex:
                item.status = "PARTIAL" if item.merged_victim_ids else "FAILED"
                item.verification_status = "EXECUTION_FAILED"
                item.error_message = str(ex)
                item.duration_ms = int((time.time() - t0) * 1000)
                item.executed_at = datetime.now(timezone.utc).isoformat()
                self._record_audit_outcome(job, item, item.status, item.error_message)
                return

    async def _process_job_queue(self, job: BulkMergeJob) -> None:
        try:
            for idx in range(job.current_cluster_index, len(job.items)):
                if job._cancel_requested:
                    job.status = BulkJobStatus.CANCELLED
                    job.completed_at = datetime.now(timezone.utc).isoformat()
                    self._persist_job(job)
                    return

                if job._pause_requested:
                    job.status = BulkJobStatus.PAUSED
                    job.current_cluster_index = idx
                    self._persist_job(job)
                    return

                item = job.items[idx]
                if item.status in ("SUCCESS", "SKIPPED"):
                    job.current_cluster_index = idx + 1
                    continue

                job.current_cluster_index = idx
                await self._execute_cluster_item(job, item)
                job.current_cluster_index = idx + 1
                self._persist_job(job)

                # Yield to event loop so API remains responsive
                await asyncio.sleep(0.05)

            job.recalculate_counters()
            if job.uncertain_merges > 0 and job.successful_merges == 0 and job.failed_merges == 0:
                job.status = BulkJobStatus.UNCERTAIN
            elif (job.failed_merges > 0 or job.uncertain_merges > 0) and job.successful_merges > 0:
                job.status = BulkJobStatus.PARTIALLY_COMPLETED
            elif job.uncertain_merges > 0:
                job.status = BulkJobStatus.PARTIALLY_COMPLETED
            elif job.failed_merges > 0:
                job.status = BulkJobStatus.FAILED
            else:
                job.status = BulkJobStatus.COMPLETED

            job.completed_at = datetime.now(timezone.utc).isoformat()
            self._persist_job(job)

        except Exception as e:
            job.status = BulkJobStatus.FAILED
            job.error_summary = str(e)
            job.completed_at = datetime.now(timezone.utc).isoformat()
            self._persist_job(job)
        finally:
            self._active_worker_tasks.pop(job.job_id, None)


bulk_merge_orchestrator = BulkMergeOrchestrator()
