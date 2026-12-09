import hashlib
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from app.database.audit_store import persistent_audit_store
from app.execution.dev_testing import dev_testing_manager
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.soap_merge import salesforce_soap_merge_client
from app.salesforce.token_storage import oauth_token_storage


class ProposalStatus:
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTING = "EXECUTING"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ExecutionProposal:
    def __init__(
        self,
        proposal_id: str,
        s_object_type: str,
        proposal_type: str,
        cluster_id: Optional[str] = None,
        master_record_id: Optional[str] = None,
        secondary_record_ids: Optional[List[str]] = None,
        confidence_score: int = 90,
        risk_level: str = "MEDIUM",
        surviving_fields: Optional[Dict[str, Any]] = None,
        field_changes: Optional[List[Dict[str, Any]]] = None,
        org_id: Optional[str] = None,
        scan_id: Optional[str] = None,
    ):
        self.proposal_id = proposal_id
        self.org_id = org_id
        self.scan_id = scan_id
        self.s_object_type = s_object_type
        self.type = proposal_type  # MERGE or DATA_CLEANUP
        self.cluster_id = cluster_id
        self.master_record_id = master_record_id
        self.secondary_record_ids = secondary_record_ids or []
        self.confidence_score = confidence_score
        self.risk_level = risk_level
        self.status = ProposalStatus.PENDING_REVIEW
        self.proposed_at = datetime.now(timezone.utc).isoformat()
        self.approved_at: Optional[str] = None
        self.approved_by: Optional[str] = None
        self.executed_at: Optional[str] = None
        self.user_notes: Optional[str] = None
        self.user_overrides: Dict[str, Any] = {}
        self.surviving_fields = surviving_fields or {}
        self.field_changes = field_changes or []
        self.execution_result: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "proposalId": self.proposal_id,
            "orgId": self.org_id,
            "scanId": self.scan_id,
            "sObjectType": self.s_object_type,
            "type": self.type,
            "clusterId": self.cluster_id,
            "masterRecordId": self.master_record_id,
            "secondaryRecordIds": self.secondary_record_ids,
            "confidenceScore": self.confidence_score,
            "riskLevel": self.risk_level,
            "status": self.status,
            "proposedAt": self.proposed_at,
            "approvedAt": self.approved_at,
            "approvedBy": self.approved_by,
            "executedAt": self.executed_at,
            "userNotes": self.user_notes,
            "userOverrides": self.user_overrides,
            "survivingFields": self.surviving_fields,
            "fieldChanges": self.field_changes,
            "executionResult": self.execution_result
        }


class ApprovalGatedExecutionEngine:
    def __init__(self, soap_merge_client=None, dev_testing=None, audit_store=None, token_storage=None):
        self.soap_merge_client = soap_merge_client or salesforce_soap_merge_client
        self.dev_testing = dev_testing or dev_testing_manager
        self.audit_store = audit_store or persistent_audit_store
        self.token_storage = token_storage or oauth_token_storage
        self.proposals: Dict[str, ExecutionProposal] = {}

    def _active_org_id(self) -> Optional[str]:
        active = self.token_storage.get_active_authorization()
        return active.org_id if active else None

    def _org_scoped_proposals(self, org_id: Optional[str] = None) -> List[ExecutionProposal]:
        """Fails closed when no active Salesforce org is connected."""
        target_org = org_id if org_id is not None else self._active_org_id()
        if not target_org:
            return []
        return [
            p for p in self.proposals.values()
            if p.org_id == target_org
        ]

    def is_developer_testing_mode(self) -> bool:
        return self.dev_testing.is_enabled()

    def get_summary(self, source: Optional[str] = None, org_id: Optional[str] = None) -> Dict[str, int]:
        scoped = self._org_scoped_proposals(org_id)
        total = len(scoped)
        pending = sum(1 for p in scoped if p.status == ProposalStatus.PENDING_REVIEW)
        approved = sum(1 for p in scoped if p.status == ProposalStatus.APPROVED)
        executed = sum(1 for p in scoped if p.status == ProposalStatus.EXECUTED)
        rejected = sum(1 for p in scoped if p.status in (ProposalStatus.REJECTED, ProposalStatus.CANCELLED))

        return {
            "totalProposals": total,
            "pendingReview": pending,
            "total": total,
            "pending": pending,
            "approved": approved,
            "executed": executed,
            "rejected": rejected,
            "expired": 0,
        }

    def list_proposals(
        self,
        page: int = 1,
        page_size: int = 20,
        status: Optional[str] = None,
        s_object_type: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        filtered = self._org_scoped_proposals(org_id)
        if status:
            filtered = [p for p in filtered if p.status.upper() == status.upper()]
        if s_object_type:
            filtered = [p for p in filtered if p.s_object_type.lower() == s_object_type.lower()]

        # Sort newest first
        filtered.sort(key=lambda p: p.proposed_at, reverse=True)

        start = (page - 1) * page_size
        end = start + page_size
        return [p.to_dict() for p in filtered[start:end]]

    def get_proposal(self, proposal_id: str, enforce_active_org: bool = True) -> Optional[ExecutionProposal]:
        prop = self.proposals.get(proposal_id)
        if not prop:
            return None
        if enforce_active_org:
            active_org = self._active_org_id()
            if not active_org:
                return None
            if not prop.org_id or prop.org_id != active_org:
                return None
        return prop

    def generate_proposals_from_clusters(
        self,
        s_object_type: str,
        clusters: List[Dict[str, Any]],
        describe_meta: Optional[Dict[str, Any]] = None,
        org_id: Optional[str] = None,
    ) -> List[ExecutionProposal]:
        resolved_org = org_id or self._active_org_id()
        generated = []
        for c in clusters:
            cid = c.get("clusterId", "")
            records = c.get("records", [])
            if len(records) < 2:
                continue

            master_id = c.get("suggestedMasterId") or records[0].get("Id")
            victims = [r.get("Id") for r in records if r.get("Id") != master_id]

            id_seed = f"{resolved_org or 'LOCAL'}_{s_object_type}_{cid}_{master_id}"
            prop_id = f"PROP-MERGE-{hashlib.sha256(id_seed.encode()).hexdigest()[:12]}"

            # Preserve already-APPROVED or EXECUTED proposal state on re-generation
            existing = self.proposals.get(prop_id)
            if existing and existing.status in (ProposalStatus.APPROVED, ProposalStatus.EXECUTED):
                generated.append(existing)
                continue

            plan = FieldSurvivorshipEngine.build_survivorship_plan(
                records, master_id, describe_meta=describe_meta
            )

            prop = ExecutionProposal(
                proposal_id=prop_id,
                org_id=resolved_org,
                s_object_type=s_object_type,
                proposal_type="MERGE",
                cluster_id=cid,
                master_record_id=master_id,
                secondary_record_ids=victims,
                confidence_score=c.get("confidenceScore", 90),
                risk_level="LOW" if c.get("confidenceScore", 90) >= 90 else "MEDIUM",
                surviving_fields=plan["survivingFields"],
                field_changes=plan["fieldChanges"]
            )
            self.proposals[prop_id] = prop
            generated.append(prop)

        return generated

    def approve_proposal(
        self,
        proposal_id: str,
        notes: Optional[str] = None,
        approved_by: Optional[str] = None,
    ) -> ExecutionProposal:
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise KeyError(f"Proposal {proposal_id} not found")
        if prop.status in (ProposalStatus.EXECUTED, ProposalStatus.EXECUTING):
            raise ValueError(f"PROPOSAL_ALREADY_EXECUTED: Proposal {proposal_id} is already {prop.status}")
        prop.status = ProposalStatus.APPROVED
        prop.approved_at = datetime.now(timezone.utc).isoformat()
        if approved_by:
            prop.approved_by = approved_by
        prop.user_notes = notes
        return prop

    def reject_proposal(self, proposal_id: str, reason: Optional[str] = None) -> ExecutionProposal:
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise KeyError(f"Proposal {proposal_id} not found")
        prop.status = ProposalStatus.REJECTED
        prop.user_notes = reason
        return prop

    def preflight_proposal(self, proposal_id: str) -> Dict[str, Any]:
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise KeyError(f"Proposal {proposal_id} not found")

        active = self.token_storage.get_active_authorization()
        has_active_conn = bool(
            active
            and (active.has_valid_access_token() or active.has_refresh_token())
            and (not prop.org_id or prop.org_id == active.org_id)
        )
        conn_detail = (
            f"Valid OAuth session established ({active.org_id})"
            if has_active_conn and active
            else "No active matching Salesforce OAuth connection"
        )

        is_native = prop.s_object_type in ("Account", "Contact", "Lead")
        is_custom_consolidatable = bool(prop.s_object_type and not prop.s_object_type.endswith(("__mdt", "__e", "__b", "__x", "History", "Share", "Feed", "ChangeEvent")))
        checks = [
            {"name": "Master Record Exists", "pass": bool(prop.master_record_id), "detail": f"Master ID: {prop.master_record_id}"},
            {"name": "Secondary Records Specified", "pass": len(prop.secondary_record_ids) > 0, "detail": f"{len(prop.secondary_record_ids)} secondary records"},
            {"name": "Salesforce Connection Active", "pass": has_active_conn, "detail": conn_detail},
            {"name": "Object Merge Supported", "pass": is_native or is_custom_consolidatable, "detail": f"SObject: {prop.s_object_type} ({'Native SOAP Merge' if is_native else 'Custom Consolidation'})"}
        ]

        all_pass = all(c["pass"] for c in checks)
        return {"pass": all_pass, "checks": checks}

    async def execute_proposal(
        self,
        proposal_id: str,
        user_confirmed: bool = False
    ) -> Dict[str, Any]:
        if user_confirmed is not True:
            raise PermissionError("APPROVAL_REQUIRED: Explicit user confirmation (userConfirmed=true) is required before execution")

        active = self.token_storage.get_active_authorization()
        if not active or not active.org_id:
            raise PermissionError("NOT_CONNECTED: Salesforce organization is not connected")
        if active.is_mock:
            raise PermissionError("MOCK_ORG_FORBIDDEN: Proposal execution is forbidden on mock org fixtures")

        raw_prop = self.proposals.get(proposal_id)
        if not raw_prop:
            raise KeyError(f"Proposal {proposal_id} not found")

        if not raw_prop.org_id or raw_prop.org_id != active.org_id:
            raise PermissionError(
                f"CROSS_ORG_PROPOSAL: Proposal {proposal_id} belongs to org {raw_prop.org_id}, not active org {active.org_id}"
            )
        prop = raw_prop

        if prop.status in (ProposalStatus.EXECUTED, ProposalStatus.EXECUTING):
            raise ValueError(f"PROPOSAL_ALREADY_EXECUTED: Proposal {proposal_id} is already {prop.status}")
        if prop.status in (ProposalStatus.REJECTED, ProposalStatus.CANCELLED):
            raise PermissionError(f"APPROVAL_REQUIRED: Proposal {proposal_id} was {prop.status} and cannot be executed")

        # Approval gate: required unless Developer Testing Mode is ON (never allowed on Production)
        if prop.status != ProposalStatus.APPROVED and not self.is_developer_testing_mode():
            raise PermissionError("APPROVAL_REQUIRED: Proposal must be approved before execution")

        if prop.type != "MERGE":
            raise ValueError(
                f"UNSUPPORTED_PROPOSAL_TYPE: Proposal type '{prop.type}' cannot be executed directly; "
                "use POST /api/resolution/apply-cleanup for live field cleanup mutations."
            )

        if not (prop.cluster_id and str(prop.cluster_id).strip()):
            raise ValueError("CLUSTER_ID_REQUIRED: Proposal is missing an explicit clusterId")
        if not prop.master_record_id or not prop.secondary_record_ids or prop.master_record_id in prop.secondary_record_ids:
            raise ValueError("INVALID_MERGE_REQUEST: Proposal must specify a masterRecordId and distinct secondaryRecordIds")

        prop.status = ProposalStatus.EXECUTING
        tx_id = f"TX-PROP-{secrets.token_hex(6).upper()}"
        org_id = active.org_id
        t0 = time.time()

        try:
            res = await self.soap_merge_client.execute_native_merge(
                s_object_type=prop.s_object_type,
                master_record_id=prop.master_record_id,
                secondary_record_ids=prop.secondary_record_ids,
                surviving_fields=prop.surviving_fields
            )
            duration_ms = int(res.get("durationMs") or ((time.time() - t0) * 1000))
            prop.status = ProposalStatus.EXECUTED
            prop.executed_at = datetime.now(timezone.utc).isoformat()
            audit_logged = False
            try:
                self.audit_store.record_transaction({
                    "transactionId": tx_id,
                    "orgId": org_id,
                    "sObjectType": res.get("sObjectType") or prop.s_object_type,
                    "masterRecordId": prop.master_record_id or "",
                    "duplicateRecordIds": list(res.get("mergedRecordIds") or prop.secondary_record_ids),
                    "status": res.get("status", "SUCCESS"),
                    "source": res.get("source", "SALESFORCE_LIVE"),
                    "isMock": bool(res.get("isMock", False)),
                    "operationType": "PROPOSAL_MERGE",
                    "durationMs": duration_ms,
                    "fieldChanges": list(prop.field_changes or []),
                })
                audit_logged = True
            except Exception:
                audit_logged = False
            enriched = {**res, "transactionId": tx_id, "auditLogged": audit_logged}
            prop.execution_result = enriched
            return enriched
        except Exception as e:
            duration_ms = int((time.time() - t0) * 1000)
            prop.status = ProposalStatus.FAILED
            prop.execution_result = {"error": str(e), "transactionId": tx_id}
            try:
                self.audit_store.record_transaction({
                    "transactionId": tx_id,
                    "orgId": org_id,
                    "sObjectType": prop.s_object_type,
                    "masterRecordId": prop.master_record_id or "",
                    "duplicateRecordIds": list(prop.secondary_record_ids or []),
                    "status": "FAILED",
                    "source": "SALESFORCE_LIVE",
                    "isMock": bool(active and active.is_mock),
                    "operationType": "PROPOSAL_MERGE",
                    "errorMessage": str(e),
                    "durationMs": duration_ms,
                    "fieldChanges": [],
                })
            except Exception:
                pass
            raise


proposal_engine = ApprovalGatedExecutionEngine()
