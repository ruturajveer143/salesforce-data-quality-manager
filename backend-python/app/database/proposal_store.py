"""
Durable storage for execution proposals (Wave 2 / Finding B-5).

Before this module, proposals lived only in the ``ApprovalGatedExecutionEngine.proposals`` dict, so
a backend restart silently wiped every pending/approved proposal and the approval gate had to be
re-earned from scratch (or, worse, an operator believed an approval was still on record).

Approval state is therefore persisted in SQLite alongside the rest of the audit surface and replayed
into the in-memory index on startup.
"""
import json
from typing import Any, Dict, List, Optional

from app.database.connection import SessionLocal, init_db
from app.database.models import ExecutionProposalModel

# Statuses whose gate must survive a restart verbatim.
_REPLAYABLE_STATUSES = {
    "PENDING_REVIEW",
    "APPROVED",
    "REJECTED",
    "EXECUTED",
    "PARTIAL",
    "FAILED",
    "CANCELLED",
}


def _json_load(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value
    except Exception:
        return fallback


class PersistentProposalStore:
    """SQLite-backed proposal store with an idempotent upsert and restart replay."""

    def __init__(self, model=ExecutionProposalModel):
        self.model = model
        self._ready = False

    def _ensure_schema(self) -> None:
        if not self._ready:
            init_db()
            self._ready = True

    def save(self, proposal) -> None:
        """Upserts a single proposal. Raises on failure: an unpersisted approval is unsafe."""
        self._ensure_schema()
        db = SessionLocal()
        try:
            payload = {
                "userOverrides": getattr(proposal, "user_overrides", {}) or {},
                "survivingFields": getattr(proposal, "surviving_fields", {}) or {},
                "fieldChanges": getattr(proposal, "field_changes", []) or [],
                "expectedOriginalValues": getattr(proposal, "expected_original_values", {}) or {},
                "previewValues": getattr(proposal, "preview_values", {}) or {},
                "executionResult": getattr(proposal, "execution_result", None),
                "requiresProductionConfirmation": bool(
                    getattr(proposal, "requires_production_confirmation", False)
                ),
                "matchLabel": getattr(proposal, "match_label", "review_required"),
                "hardConflicts": list(getattr(proposal, "hard_conflicts", []) or []),
            }
            row = self.model(
                proposal_id=proposal.proposal_id,
                org_id=getattr(proposal, "org_id", None),
                scan_id=getattr(proposal, "scan_id", None),
                s_object_type=proposal.s_object_type,
                proposal_type=proposal.type,
                cluster_id=getattr(proposal, "cluster_id", None),
                master_record_id=getattr(proposal, "master_record_id", None),
                secondary_record_ids_json=json.dumps(
                    getattr(proposal, "secondary_record_ids", []) or []
                ),
                confidence_score=int(getattr(proposal, "confidence_score", 0) or 0),
                match_label=getattr(proposal, "match_label", "review_required") or "review_required",
                risk_level=getattr(proposal, "risk_level", "MEDIUM") or "MEDIUM",
                status=getattr(proposal, "status", "PENDING_REVIEW"),
                proposed_at=getattr(proposal, "proposed_at", None),
                approved_at=getattr(proposal, "approved_at", None),
                approved_by=getattr(proposal, "approved_by", None),
                executed_at=getattr(proposal, "executed_at", None),
                user_notes=getattr(proposal, "user_notes", None),
                payload_json=json.dumps(payload),
            )
            db.merge(row)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def save_many(self, proposals: List[Any]) -> None:
        for proposal in proposals or []:
            self.save(proposal)

    def delete(self, proposal_id: str) -> None:
        self._ensure_schema()
        db = SessionLocal()
        try:
            db.query(self.model).filter(self.model.proposal_id == proposal_id).delete()
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def load_all(self) -> List[Dict[str, Any]]:
        """Returns every persisted proposal as a plain dict ready for rehydration."""
        self._ensure_schema()
        db = SessionLocal()
        try:
            rows = db.query(self.model).order_by(self.model.proposed_at.asc()).all()
            out: List[Dict[str, Any]] = []
            for row in rows:
                payload = _json_load(row.payload_json, {})
                if not isinstance(payload, dict):
                    payload = {}
                out.append(
                    {
                        "proposalId": row.proposal_id,
                        "orgId": row.org_id,
                        "scanId": row.scan_id,
                        "sObjectType": row.s_object_type,
                        "type": row.proposal_type,
                        "clusterId": row.cluster_id,
                        "masterRecordId": row.master_record_id,
                        "secondaryRecordIds": _json_load(row.secondary_record_ids_json, []),
                        "confidenceScore": row.confidence_score,
                        "matchLabel": row.match_label or payload.get("matchLabel") or "review_required",
                        "hardConflicts": payload.get("hardConflicts") or [],
                        "riskLevel": row.risk_level,
                        "status": row.status if row.status in _REPLAYABLE_STATUSES else "PENDING_REVIEW",
                        "proposedAt": row.proposed_at,
                        "approvedAt": row.approved_at,
                        "approvedBy": row.approved_by,
                        "executedAt": row.executed_at,
                        "userNotes": row.user_notes,
                        "userOverrides": payload.get("userOverrides") or {},
                        "survivingFields": payload.get("survivingFields") or {},
                        "fieldChanges": payload.get("fieldChanges") or [],
                        "expectedOriginalValues": payload.get("expectedOriginalValues") or {},
                        "previewValues": payload.get("previewValues") or {},
                        "executionResult": payload.get("executionResult"),
                        "requiresProductionConfirmation": bool(
                            payload.get("requiresProductionConfirmation")
                        ),
                    }
                )
            return out
        finally:
            db.close()


persistent_proposal_store = PersistentProposalStore()
