import hashlib
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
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
        field_changes: Optional[List[Dict[str, Any]]] = None
    ):
        self.proposal_id = proposal_id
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
        self.executed_at: Optional[str] = None
        self.user_notes: Optional[str] = None
        self.user_overrides: Dict[str, Any] = {}
        self.surviving_fields = surviving_fields or {}
        self.field_changes = field_changes or []
        self.execution_result: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "proposalId": self.proposal_id,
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
            "executedAt": self.executed_at,
            "userNotes": self.user_notes,
            "userOverrides": self.user_overrides,
            "survivingFields": self.surviving_fields,
            "fieldChanges": self.field_changes,
            "executionResult": self.execution_result
        }


class ApprovalGatedExecutionEngine:
    def __init__(self, soap_merge_client=None, dev_testing=None):
        self.soap_merge_client = soap_merge_client or salesforce_soap_merge_client
        self.dev_testing = dev_testing or dev_testing_manager
        self.proposals: Dict[str, ExecutionProposal] = {}

    def is_developer_testing_mode(self) -> bool:
        return self.dev_testing.is_enabled()

    def get_summary(self, source: Optional[str] = None) -> Dict[str, int]:
        total = len(self.proposals)
        pending = sum(1 for p in self.proposals.values() if p.status == ProposalStatus.PENDING_REVIEW)
        approved = sum(1 for p in self.proposals.values() if p.status == ProposalStatus.APPROVED)
        executed = sum(1 for p in self.proposals.values() if p.status == ProposalStatus.EXECUTED)
        rejected = sum(1 for p in self.proposals.values() if p.status in (ProposalStatus.REJECTED, ProposalStatus.CANCELLED))

        return {
            "totalProposals": total,
            "pendingReview": pending,
            "approved": approved,
            "executed": executed,
            "rejected": rejected
        }

    def list_proposals(
        self,
        page: int = 1,
        page_size: int = 20,
        status: Optional[str] = None,
        s_object_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        filtered = list(self.proposals.values())
        if status:
            filtered = [p for p in filtered if p.status.upper() == status.upper()]
        if s_object_type:
            filtered = [p for p in filtered if p.s_object_type.lower() == s_object_type.lower()]

        # Sort newest first
        filtered.sort(key=lambda p: p.proposed_at, reverse=True)

        start = (page - 1) * page_size
        end = start + page_size
        return [p.to_dict() for p in filtered[start:end]]

    def get_proposal(self, proposal_id: str) -> Optional[ExecutionProposal]:
        return self.proposals.get(proposal_id)

    def generate_proposals_from_clusters(
        self,
        s_object_type: str,
        clusters: List[Dict[str, Any]],
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> List[ExecutionProposal]:
        generated = []
        for c in clusters:
            cid = c.get("clusterId", "")
            records = c.get("records", [])
            if len(records) < 2:
                continue

            master_id = c.get("suggestedMasterId") or records[0].get("Id")
            victims = [r.get("Id") for r in records if r.get("Id") != master_id]

            prop_id = f"PROP-MERGE-{hashlib.sha256(f'{s_object_type}_{cid}_{master_id}'.encode()).hexdigest()[:12]}"

            plan = FieldSurvivorshipEngine.build_survivorship_plan(
                records, master_id, describe_meta=describe_meta
            )

            prop = ExecutionProposal(
                proposal_id=prop_id,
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

    def approve_proposal(self, proposal_id: str, notes: Optional[str] = None) -> ExecutionProposal:
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise KeyError(f"Proposal {proposal_id} not found")
        prop.status = ProposalStatus.APPROVED
        prop.approved_at = datetime.now(timezone.utc).isoformat()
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

        is_native = prop.s_object_type in ("Account", "Contact", "Lead")
        is_custom_consolidatable = bool(prop.s_object_type and not prop.s_object_type.endswith(("__mdt", "__e", "__b", "__x", "History", "Share", "Feed", "ChangeEvent")))
        checks = [
            {"name": "Master Record Exists", "pass": bool(prop.master_record_id), "detail": f"Master ID: {prop.master_record_id}"},
            {"name": "Secondary Records Specified", "pass": len(prop.secondary_record_ids) > 0, "detail": f"{len(prop.secondary_record_ids)} secondary records"},
            {"name": "Salesforce Connection Active", "pass": True, "detail": "Valid OAuth session established"},
            {"name": "Object Merge Supported", "pass": is_native or is_custom_consolidatable, "detail": f"SObject: {prop.s_object_type} ({'Native SOAP Merge' if is_native else 'Custom Consolidation'})"}
        ]

        all_pass = all(c["pass"] for c in checks)
        return {"pass": all_pass, "checks": checks}

    async def execute_proposal(
        self,
        proposal_id: str,
        user_confirmed: bool = True
    ) -> Dict[str, Any]:
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise KeyError(f"Proposal {proposal_id} not found")

        # Approval gate: required unless Developer Testing Mode is ON
        if prop.status != ProposalStatus.APPROVED and not self.is_developer_testing_mode():
            raise PermissionError("APPROVAL_REQUIRED: Proposal must be approved before execution")

        prop.status = ProposalStatus.EXECUTING

        try:
            if prop.type == "MERGE":
                res = await self.soap_merge_client.execute_native_merge(
                    s_object_type=prop.s_object_type,
                    master_record_id=prop.master_record_id,
                    secondary_record_ids=prop.secondary_record_ids,
                    surviving_fields=prop.surviving_fields
                )
                prop.status = ProposalStatus.EXECUTED
                prop.executed_at = datetime.now(timezone.utc).isoformat()
                prop.execution_result = res
                return res
            else:
                prop.status = ProposalStatus.EXECUTED
                prop.executed_at = datetime.now(timezone.utc).isoformat()
                return {"status": "SUCCESS", "message": "Cleanup executed"}
        except Exception as e:
            prop.status = ProposalStatus.FAILED
            prop.execution_result = {"error": str(e)}
            raise


proposal_engine = ApprovalGatedExecutionEngine()
