import json
from typing import Any, Dict, List, Optional
from app.database.connection import SessionLocal, init_db
from app.database.models import BulkMergeItemModel, BulkMergeJobModel


def _json_list(raw: Optional[str]) -> List[Any]:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except Exception:
        return []


class PersistentBulkJobStore:
    """
    SQLite-backed relational store for Bulk Merge Orchestrator jobs and cluster items.
    Supports durable state transitions, incremental item progress saves, and crash/restart recovery.
    """

    def __init__(self):
        init_db()

    def save_job(self, job) -> None:
        db = SessionLocal()
        try:
            job_model = BulkMergeJobModel(
                job_id=job.job_id,
                org_id=job.org_id,
                sobject_type=job.s_object_type,
                policy_name=job.policy.name,
                policy_json=json.dumps(job.policy.to_dict()),
                status=job.status.value,
                approval_required=bool(job.approval_required),
                approved_by=job.approved_by,
                approved_at=job.approved_at,
                approval_notes=job.approval_notes,
                total_clusters=len(job.items),
                current_cluster_index=job.current_cluster_index,
                successful_merges=job.successful_merges,
                failed_merges=job.failed_merges,
                skipped_merges=job.skipped_merges,
                uncertain_merges=job.uncertain_merges,
                verified_merges=job.verified_merges,
                created_at=job.created_at,
                started_at=job.started_at,
                completed_at=job.completed_at,
                error_summary=job.error_summary,
            )
            db.merge(job_model)

            for idx, item in enumerate(job.items):
                item_model = BulkMergeItemModel(
                    item_id=item.item_id,
                    job_id=job.job_id,
                    item_order=idx,
                    cluster_id=item.cluster_id,
                    master_record_id=item.master_record_id,
                    victim_record_ids_json=json.dumps(item.victim_record_ids),
                    merged_victim_ids_json=json.dumps(item.merged_victim_ids),
                    confidence_score=item.confidence_score,
                    match_label=getattr(item, "match_label", "review_required"),
                    hard_conflicts_json=json.dumps(getattr(item, "hard_conflicts", []) or []),
                    surviving_fields_json=json.dumps(item.surviving_fields or {}),
                    field_changes_json=json.dumps(item.field_changes or []),
                    status=item.status,
                    retry_count=item.retry_count,
                    verification_status=item.verification_status,
                    error_message=item.error_message,
                    duration_ms=item.duration_ms,
                    executed_at=item.executed_at,
                    transaction_id=item.transaction_id,
                )
                db.merge(item_model)

            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def load_all_jobs(self) -> List[Dict[str, Any]]:
        db = SessionLocal()
        try:
            job_models = (
                db.query(BulkMergeJobModel)
                .order_by(BulkMergeJobModel.created_at.desc())
                .all()
            )
            loaded: List[Dict[str, Any]] = []
            for jm in job_models:
                policy_dict = {}
                try:
                    policy_dict = json.loads(jm.policy_json or "{}")
                except Exception:
                    pass

                items_data = []
                for im in jm.items:
                    victims = []
                    merged_v = []
                    surv_fields = {}
                    field_changes = []
                    try:
                        victims = json.loads(im.victim_record_ids_json or "[]")
                    except Exception:
                        pass
                    try:
                        merged_v = json.loads(im.merged_victim_ids_json or "[]")
                    except Exception:
                        pass
                    try:
                        surv_fields = json.loads(im.surviving_fields_json or "{}")
                    except Exception:
                        pass
                    try:
                        field_changes = json.loads(im.field_changes_json or "[]")
                    except Exception:
                        pass

                    items_data.append({
                        "itemId": im.item_id,
                        "clusterId": im.cluster_id,
                        "masterRecordId": im.master_record_id,
                        "victimRecordIds": victims,
                        "mergedVictimIds": merged_v,
                        "confidenceScore": im.confidence_score,
                        "matchLabel": getattr(im, "match_label", None) or "review_required",
                        "hardConflicts": _json_list(getattr(im, "hard_conflicts_json", None)),
                        "survivingFields": surv_fields,
                        "fieldChanges": field_changes,
                        "status": im.status,
                        "retryCount": im.retry_count,
                        "verificationStatus": im.verification_status,
                        "errorMessage": im.error_message,
                        "durationMs": im.duration_ms,
                        "executedAt": im.executed_at,
                        "transactionId": im.transaction_id,
                    })

                loaded.append({
                    "jobId": jm.job_id,
                    "orgId": jm.org_id,
                    "sObjectType": jm.sobject_type,
                    "policyName": jm.policy_name,
                    "policyDict": policy_dict,
                    "status": jm.status,
                    "approvalRequired": jm.approval_required,
                    "approvedBy": jm.approved_by,
                    "approvedAt": jm.approved_at,
                    "approvalNotes": jm.approval_notes,
                    "currentClusterIndex": jm.current_cluster_index,
                    "successfulMerges": jm.successful_merges,
                    "failedMerges": jm.failed_merges,
                    "skippedMerges": jm.skipped_merges,
                    "uncertainMerges": jm.uncertain_merges,
                    "verifiedMerges": jm.verified_merges,
                    "createdAt": jm.created_at,
                    "startedAt": jm.started_at,
                    "completedAt": jm.completed_at,
                    "errorSummary": jm.error_summary,
                    "items": items_data,
                })
            return loaded
        finally:
            db.close()


persistent_bulk_job_store = PersistentBulkJobStore()
