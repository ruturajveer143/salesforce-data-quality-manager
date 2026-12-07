from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from app.matching.survivorship import FieldSurvivorshipEngine
from app.recovery.snapshot_service import snapshot_service
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage


class DataRecoveryService:
    def __init__(self, snap_service=None, record_service=None):
        self.snapshot_service = snap_service or snapshot_service
        self.record_service = record_service or salesforce_record_service

    async def compare_snapshot_against_live(
        self,
        org_id: str,
        snapshot_id: str
    ) -> Dict[str, Any]:
        snap = self.snapshot_service.get_snapshot(org_id, snapshot_id)
        if not snap:
            raise KeyError(f"Snapshot {snapshot_id} not found")

        s_obj = snap.get("sObjectType", "Account")
        snap_records = snap.get("records", [])

        # Fetch current live records
        res = await self.record_service.query_records(s_obj, limit=200, force_refresh=True)
        live_records_map = {r["Id"]: r for r in res.get("records", []) if "Id" in r}

        diffs: List[Dict[str, Any]] = []

        for sr in snap_records:
            rid = sr.get("Id")
            if not rid:
                continue

            r_name = str(sr.get("Name", rid))
            live_rec = live_records_map.get(rid)

            if not live_rec:
                # Record is deleted or merged
                diffs.append({
                    "recordId": rid,
                    "recordName": r_name,
                    "fieldName": "RECORD_STATUS",
                    "snapshotValue": "ACTIVE",
                    "liveValue": "DELETED_OR_MERGED",
                    "hasDrift": True,
                    "status": "MISSING_FROM_SALESFORCE"
                })
                continue

            # Compare fields
            for f, snap_val in sr.items():
                if FieldSurvivorshipEngine.is_system_read_only(f):
                    continue
                live_val = live_rec.get(f)

                # Normalize strings for comparison
                s_str = str(snap_val or "").strip()
                l_str = str(live_val or "").strip()

                if s_str != l_str:
                    diffs.append({
                        "recordId": rid,
                        "recordName": r_name,
                        "fieldName": f,
                        "snapshotValue": snap_val,
                        "liveValue": live_val,
                        "hasDrift": True,
                        "status": "FIELD_DRIFT"
                    })

        return {
            "snapshotId": snapshot_id,
            "sObjectType": s_obj,
            "totalSnapshotRecords": len(snap_records),
            "diffsCount": len(diffs),
            "diffs": diffs
        }

    async def execute_recovery_plan(
        self,
        org_id: str,
        snapshot_id: str,
        selected_restorations: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        snap = self.snapshot_service.get_snapshot(org_id, snapshot_id)
        if not snap:
            raise KeyError(f"Snapshot {snapshot_id} not found")

        s_obj = snap.get("sObjectType", "Account")

        # Group restorations by recordId
        records_to_patch: Dict[str, Dict[str, Any]] = {}
        for item in selected_restorations:
            rid = item.get("recordId")
            field = item.get("fieldName")
            val = item.get("snapshotValue")
            if rid and field and not FieldSurvivorshipEngine.is_system_read_only(field):
                if rid not in records_to_patch:
                    records_to_patch[rid] = {}
                records_to_patch[rid][field] = val

        restored_records = []
        for rid, fields in records_to_patch.items():
            success = await self.record_service.update_record(s_obj, rid, fields)
            if success:
                restored_records.append(rid)

        return {
            "status": "SUCCESS",
            "snapshotId": snapshot_id,
            "sObjectType": s_obj,
            "restoredRecordsCount": len(restored_records),
            "restoredRecordIds": restored_records,
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "message": f"Successfully restored {len(restored_records)} record(s) from snapshot {snapshot_id}"
        }


data_recovery_service = DataRecoveryService()
