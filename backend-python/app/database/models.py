import json
from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class MergeTransactionModel(Base):
    __tablename__ = "merge_transactions"

    transaction_id = Column(String(64), primary_key=True)
    org_id = Column(String(32), nullable=False, index=True)
    sobject_type = Column(String(64), nullable=False)
    master_record_id = Column(String(32), nullable=False)
    duplicate_record_ids = Column(Text, nullable=False, default="[]")  # JSON
    status = Column(String(32), nullable=False, default="SUCCESS")
    source = Column(String(32), nullable=False, default="SALESFORCE_LIVE")
    is_mock = Column(Boolean, nullable=False, default=False)
    salesforce_sync_status = Column(String(32), nullable=False, default="NOT_SYNCED")
    remote_log_id = Column(String(64), nullable=True)
    error_message = Column(Text, nullable=True)
    duration_ms = Column(Integer, default=150)
    created_at = Column(String(64), nullable=False)
    started_at = Column(String(64), nullable=True)
    completed_at = Column(String(64), nullable=True)

    field_entries = relationship("FieldAuditEntryModel", back_populates="transaction", cascade="all, delete-orphan")

    def to_dict(self) -> dict:
        dup_ids = []
        try:
            dup_ids = json.loads(self.duplicate_record_ids)
        except Exception:
            pass

        return {
            "transactionId": self.transaction_id,
            "orgId": self.org_id,
            "sObjectType": self.sobject_type,
            "masterRecordId": self.master_record_id,
            "duplicateRecordIds": dup_ids,
            "status": self.status,
            "source": self.source,
            "isMock": self.is_mock,
            "salesforceSyncStatus": self.salesforce_sync_status,
            "remoteLogId": self.remote_log_id,
            "salesforceRecordId": self.remote_log_id,
            "errorMessage": self.error_message,
            "durationMs": self.duration_ms,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "completedAt": self.completed_at,
            "fieldChanges": [e.to_dict() for e in self.field_entries]
        }


class FieldAuditEntryModel(Base):
    __tablename__ = "field_audit_entries"

    entry_id = Column(Integer, primary_key=True, autoincrement=True)
    transaction_id = Column(String(64), ForeignKey("merge_transactions.transaction_id", ondelete="CASCADE"), nullable=False, index=True)
    field_name = Column(String(128), nullable=False)
    source_record_id = Column(String(64), nullable=True)
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    is_override = Column(Boolean, default=False)

    transaction = relationship("MergeTransactionModel", back_populates="field_entries")

    def to_dict(self) -> dict:
        return {
            "fieldName": self.field_name,
            "sourceRecordId": self.source_record_id,
            "oldValue": self.old_value,
            "newValue": self.new_value,
            "isOverride": self.is_override
        }


class OperationalEventModel(Base):
    __tablename__ = "operational_events"

    operation_id = Column(String(64), primary_key=True)
    org_id = Column(String(32), nullable=False, index=True)
    timestamp = Column(String(64), nullable=False)
    sobject_type = Column(String(64), nullable=False)
    operation_type = Column(String(64), nullable=False)
    record_ids_representation = Column(Text, nullable=False)
    storage_mode = Column(String(64), default="SALESFORCE_18_CHAR_ID")
    fields_modified = Column(Text, default="None")
    status = Column(String(32), default="SUCCESS")

    def to_dict(self) -> dict:
        return {
            "operationId": self.operation_id,
            "orgId": self.org_id,
            "timestamp": self.timestamp,
            "sobjectType": self.sobject_type,
            "operationType": self.operation_type,
            "recordIdsRepresentation": self.record_ids_representation,
            "storageMode": self.storage_mode,
            "fieldsModified": self.fields_modified,
            "status": self.status
        }


class BulkMergeJobModel(Base):
    __tablename__ = "bulk_merge_jobs"

    job_id = Column(String(64), primary_key=True)
    org_id = Column(String(32), nullable=False, index=True)
    sobject_type = Column(String(64), nullable=False)
    policy_name = Column(String(64), nullable=False)
    policy_json = Column(Text, nullable=False, default="{}")
    status = Column(String(32), nullable=False, default="PENDING_APPROVAL", index=True)
    approval_required = Column(Boolean, nullable=False, default=True)
    approved_by = Column(String(128), nullable=True)
    approved_at = Column(String(64), nullable=True)
    approval_notes = Column(Text, nullable=True)
    total_clusters = Column(Integer, nullable=False, default=0)
    current_cluster_index = Column(Integer, nullable=False, default=0)
    successful_merges = Column(Integer, nullable=False, default=0)
    failed_merges = Column(Integer, nullable=False, default=0)
    skipped_merges = Column(Integer, nullable=False, default=0)
    uncertain_merges = Column(Integer, nullable=False, default=0)
    verified_merges = Column(Integer, nullable=False, default=0)
    created_at = Column(String(64), nullable=False)
    started_at = Column(String(64), nullable=True)
    completed_at = Column(String(64), nullable=True)
    error_summary = Column(Text, nullable=True)

    items = relationship("BulkMergeItemModel", back_populates="job", cascade="all, delete-orphan", order_by="BulkMergeItemModel.item_order")


class ExecutionProposalModel(Base):
    """Wave 2 / B-5: durable proposal + approval state so a restart never resurrects a pending gate."""
    __tablename__ = "execution_proposals"

    proposal_id = Column(String(64), primary_key=True)
    org_id = Column(String(32), nullable=True, index=True)
    scan_id = Column(String(64), nullable=True, index=True)
    s_object_type = Column(String(64), nullable=False)
    proposal_type = Column(String(32), nullable=False)
    cluster_id = Column(String(64), nullable=True)
    master_record_id = Column(String(32), nullable=True)
    secondary_record_ids_json = Column(Text, nullable=False, default="[]")
    confidence_score = Column(Integer, nullable=False, default=0)
    match_label = Column(String(32), nullable=False, default="review_required")
    risk_level = Column(String(32), nullable=False, default="MEDIUM")
    status = Column(String(32), nullable=False, default="PENDING_REVIEW", index=True)
    proposed_at = Column(String(64), nullable=True)
    approved_at = Column(String(64), nullable=True)
    approved_by = Column(String(128), nullable=True)
    executed_at = Column(String(64), nullable=True)
    user_notes = Column(Text, nullable=True)
    payload_json = Column(Text, nullable=False, default="{}")


class BulkMergeItemModel(Base):
    __tablename__ = "bulk_merge_items"

    item_id = Column(String(64), primary_key=True)
    job_id = Column(String(64), ForeignKey("bulk_merge_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True)
    item_order = Column(Integer, nullable=False, default=0)
    cluster_id = Column(String(64), nullable=False)
    master_record_id = Column(String(32), nullable=False)
    victim_record_ids_json = Column(Text, nullable=False, default="[]")
    merged_victim_ids_json = Column(Text, nullable=False, default="[]")
    confidence_score = Column(Integer, nullable=False, default=0)
    # Wave 2 / B-4: the matcher's label is persisted, and re-enforced on every restart.
    match_label = Column(String(32), nullable=False, default="review_required")
    hard_conflicts_json = Column(Text, nullable=False, default="[]")
    surviving_fields_json = Column(Text, nullable=False, default="{}")
    field_changes_json = Column(Text, nullable=False, default="[]")
    status = Column(String(32), nullable=False, default="PENDING")
    retry_count = Column(Integer, nullable=False, default=0)
    verification_status = Column(String(32), nullable=False, default="NOT_VERIFIED")
    error_message = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=False, default=0)
    executed_at = Column(String(64), nullable=True)
    transaction_id = Column(String(64), nullable=True)

    job = relationship("BulkMergeJobModel", back_populates="items")
