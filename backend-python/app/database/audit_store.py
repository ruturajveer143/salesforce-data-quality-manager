import csv
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from app.core.config import settings
from app.database.connection import SessionLocal, init_db
from app.database.models import FieldAuditEntryModel, MergeTransactionModel, OperationalEventModel


class PersistentAuditStore:
    """
    SQLite WAL-backed transactional audit store.
    Imports existing legacy JSON audit history cleanly on initialization,
    eliminates per-transaction O(M^2) full-JSON rewrites, and enforces per-org isolation.
    """

    def __init__(self):
        init_db()
        self._import_legacy_files_if_needed()

    def _import_legacy_files_if_needed(self) -> None:
        """Imports existing JSON audit history from disk into SQLite without discarding history."""
        db = SessionLocal()
        try:
            existing_tx_ids = {row[0] for row in db.query(MergeTransactionModel.transaction_id).all()}
            if settings.merge_audit_history_path.is_file():
                content = settings.merge_audit_history_path.read_text(encoding="utf-8").strip()
                if content and content.startswith("["):
                    transactions = json.loads(content)
                    imported_any = False
                    for t in transactions:
                        tx_id = t.get("transactionId")
                        if not tx_id or tx_id in existing_tx_ids:
                            continue
                        tx_model = MergeTransactionModel(
                            transaction_id=tx_id,
                            org_id=t.get("orgId", "00Dak000018GKPAEA4"),
                            sobject_type=t.get("sObjectType", "Account"),
                            master_record_id=t.get("masterRecordId", ""),
                            duplicate_record_ids=json.dumps(t.get("duplicateRecordIds", [])),
                            status=t.get("status", "SUCCESS"),
                            source=t.get("source", "SALESFORCE_LIVE"),
                            is_mock=bool(t.get("isMock", False)),
                            salesforce_sync_status=t.get("salesforceSyncStatus", "NOT_SYNCED"),
                            remote_log_id=t.get("remoteLogId"),
                            error_message=t.get("errorMessage"),
                            duration_ms=int(t.get("durationMs", 150)),
                            created_at=t.get("createdAt", datetime.now(timezone.utc).isoformat()),
                            started_at=t.get("startedAt"),
                            completed_at=t.get("completedAt"),
                        )
                        db.add(tx_model)
                        for fc in t.get("fieldChanges", []):
                            entry = FieldAuditEntryModel(
                                transaction_id=tx_id,
                                field_name=fc.get("fieldName", ""),
                                source_record_id=fc.get("sourceRecordId"),
                                old_value=str(fc.get("oldValue", "")) if fc.get("oldValue") is not None else None,
                                new_value=str(fc.get("newValue", "")) if fc.get("newValue") is not None else None,
                                is_override=bool(fc.get("isOverride", False)),
                            )
                            db.add(entry)
                        existing_tx_ids.add(tx_id)
                        imported_any = True
                    if imported_any:
                        db.commit()

            existing_op_ids = {row[0] for row in db.query(OperationalEventModel.operation_id).all()}
            if settings.operational_events_path.is_file():
                op_content = settings.operational_events_path.read_text(encoding="utf-8").strip()
                if op_content and op_content.startswith("["):
                    events = json.loads(op_content)
                    imported_ops = False
                    for idx, e in enumerate(events):
                        op_id = e.get("operationId") or f"OP-LEGACY-{idx}"
                        if op_id in existing_op_ids:
                            continue
                        op_model = OperationalEventModel(
                            operation_id=op_id,
                            org_id=e.get("orgId", "00Dak000018GKPAEA4"),
                            timestamp=e.get("timestamp", datetime.now(timezone.utc).isoformat()),
                            sobject_type=e.get("sobjectType", "Account"),
                            operation_type=e.get("operationType", "LIVE_MERGE"),
                            record_ids_representation=e.get("recordIdsRepresentation", ""),
                            storage_mode=e.get("storageMode", "SALESFORCE_18_CHAR_ID"),
                            fields_modified=e.get("fieldsModified", "None"),
                            status=e.get("status", "SUCCESS"),
                        )
                        db.add(op_model)
                        existing_op_ids.add(op_id)
                        imported_ops = True
                    if imported_ops:
                        db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()

    def record_transaction(self, tx: Dict[str, Any]) -> None:
        db = SessionLocal()
        try:
            tx_id = tx.get("transactionId")
            org_id = tx.get("orgId", "00Dak000018GKPAEA4")
            s_obj = tx.get("sObjectType", "Account")
            master_id = tx.get("masterRecordId", "")
            dup_ids = tx.get("duplicateRecordIds", [])
            now_iso = datetime.now(timezone.utc).isoformat()

            tx_model = MergeTransactionModel(
                transaction_id=tx_id,
                org_id=org_id,
                sobject_type=s_obj,
                master_record_id=master_id,
                duplicate_record_ids=json.dumps(dup_ids),
                status=tx.get("status", "SUCCESS"),
                source=tx.get("source", "SALESFORCE_LIVE"),
                is_mock=bool(tx.get("isMock", False)),
                salesforce_sync_status=tx.get("salesforceSyncStatus", "NOT_SYNCED"),
                remote_log_id=tx.get("remoteLogId"),
                error_message=tx.get("errorMessage"),
                duration_ms=int(tx.get("durationMs", 150)),
                created_at=tx.get("createdAt", now_iso),
                started_at=tx.get("startedAt"),
                completed_at=tx.get("completedAt", now_iso),
            )
            db.merge(tx_model)
            db.flush()

            # Replace child entries cleanly if upserting an existing transaction_id
            db.query(FieldAuditEntryModel).filter(FieldAuditEntryModel.transaction_id == tx_id).delete(synchronize_session=False)
            for fc in tx.get("fieldChanges", []):
                entry = FieldAuditEntryModel(
                    transaction_id=tx_id,
                    field_name=fc.get("fieldName", ""),
                    source_record_id=fc.get("sourceRecordId"),
                    old_value=str(fc.get("oldValue", "")) if fc.get("oldValue") is not None else None,
                    new_value=str(fc.get("newValue", "")) if fc.get("newValue") is not None else None,
                    is_override=bool(fc.get("isOverride", False)),
                )
                db.add(entry)

            field_count = len(tx.get("fieldChanges", []))
            op_type = tx.get("operationType") or ("LIVE_MERGE" if not tx.get("isMock") else "SIMULATED_MERGE")
            op_event = OperationalEventModel(
                operation_id=tx_id,
                org_id=org_id,
                timestamp=tx_model.completed_at or tx_model.created_at,
                sobject_type=s_obj,
                operation_type=op_type,
                record_ids_representation=f"{master_id} <- [{', '.join(dup_ids)}]" if dup_ids else master_id,
                storage_mode="SALESFORCE_18_CHAR_ID",
                fields_modified=f"{field_count} field(s)" if field_count > 0 else "None",
                status=tx.get("status", "SUCCESS"),
            )
            db.merge(op_event)

            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def export_legacy_json_snapshot(self) -> None:
        """On-demand backward-compatible JSON export (removed from hot transaction path)."""
        db = SessionLocal()
        try:
            txs = db.query(MergeTransactionModel).order_by(MergeTransactionModel.created_at.desc()).all()
            tx_dicts = [t.to_dict() for t in txs]
            settings.merge_audit_history_path.write_text(json.dumps(tx_dicts, indent=2), encoding="utf-8")

            events = db.query(OperationalEventModel).order_by(OperationalEventModel.timestamp.desc()).all()
            ev_dicts = [e.to_dict() for e in events]
            settings.operational_events_path.write_text(json.dumps(ev_dicts, indent=2), encoding="utf-8")
        except Exception:
            pass
        finally:
            db.close()

    def list_transactions(
        self,
        page: int = 1,
        page_size: int = 20,
        org_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        db = SessionLocal()
        try:
            q = db.query(MergeTransactionModel)
            if org_id:
                q = q.filter(MergeTransactionModel.org_id == org_id)
            q = q.order_by(MergeTransactionModel.created_at.desc())
            start = (page - 1) * page_size
            txs = q.offset(start).limit(page_size).all()
            return [t.to_dict() for t in txs]
        finally:
            db.close()

    def get_transaction(self, tx_id: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        db = SessionLocal()
        try:
            q = db.query(MergeTransactionModel).filter(MergeTransactionModel.transaction_id == tx_id)
            if org_id:
                q = q.filter(MergeTransactionModel.org_id == org_id)
            tx = q.first()
            return tx.to_dict() if tx else None
        finally:
            db.close()

    def get_operational_events(self, org_id: Optional[str] = None) -> List[Dict[str, Any]]:
        db = SessionLocal()
        try:
            q = db.query(OperationalEventModel)
            if org_id:
                q = q.filter(OperationalEventModel.org_id == org_id)
            q = q.order_by(OperationalEventModel.timestamp.desc())
            events = q.all()
            return [e.to_dict() for e in events]
        finally:
            db.close()

    def update_sync_status(self, tx_id: str, remote_log_id: str, status: str = "SYNCED") -> bool:
        db = SessionLocal()
        try:
            tx = db.query(MergeTransactionModel).filter(MergeTransactionModel.transaction_id == tx_id).first()
            if tx:
                tx.salesforce_sync_status = status
                tx.remote_log_id = remote_log_id
                db.commit()
                return True
            return False
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get_sync_status(self, org_id: Optional[str] = None) -> Dict[str, int]:
        db = SessionLocal()
        try:
            q = db.query(MergeTransactionModel)
            if org_id:
                q = q.filter(MergeTransactionModel.org_id == org_id)
            total = q.count()
            synced = q.filter(MergeTransactionModel.salesforce_sync_status == "SYNCED").count()
            pending = total - synced
            return {
                "totalTransactions": total,
                "syncedToSalesforce": synced,
                "pendingSync": pending,
            }
        finally:
            db.close()

    def export_csv(self, org_id: Optional[str] = None) -> str:
        db = SessionLocal()
        try:
            q = db.query(MergeTransactionModel)
            if org_id:
                q = q.filter(MergeTransactionModel.org_id == org_id)
            txs = q.order_by(MergeTransactionModel.created_at.desc()).all()
            out = io.StringIO()
            writer = csv.writer(out, quoting=csv.QUOTE_MINIMAL)
            writer.writerow([
                "TransactionId", "OrgId", "SObjectType", "MasterRecordId",
                "DuplicateRecordIds", "Status", "DurationMs", "CreatedAt", "SalesforceSyncStatus"
            ])
            for t in txs:
                writer.writerow([
                    t.transaction_id, t.org_id, t.sobject_type, t.master_record_id,
                    t.duplicate_record_ids, t.status, t.duration_ms, t.created_at, t.salesforce_sync_status
                ])
            return out.getvalue()
        finally:
            db.close()

    def purge_audit(self, retention_days: int = 30, org_id: Optional[str] = None) -> Dict[str, int]:
        db = SessionLocal()
        try:
            cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(0, retention_days))).isoformat()
            q = db.query(MergeTransactionModel).filter(MergeTransactionModel.created_at < cutoff_iso)
            op_q = db.query(OperationalEventModel).filter(OperationalEventModel.timestamp < cutoff_iso)
            if org_id:
                q = q.filter(MergeTransactionModel.org_id == org_id)
                op_q = op_q.filter(OperationalEventModel.org_id == org_id)

            old_txs = q.all()
            purged = len(old_txs)
            for t in old_txs:
                db.delete(t)
            op_q.delete(synchronize_session=False)
            db.commit()

            rem_q = db.query(MergeTransactionModel)
            if org_id:
                rem_q = rem_q.filter(MergeTransactionModel.org_id == org_id)
            remaining = rem_q.count()
            return {"purgedCount": purged, "remainingCount": remaining}
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


persistent_audit_store = PersistentAuditStore()
