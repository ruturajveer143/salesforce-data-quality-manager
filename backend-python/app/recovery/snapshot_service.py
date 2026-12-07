import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from app.core.config import settings
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage


class SnapshotService:
    def __init__(self, root_snapshots_dir: Optional[Path] = None, record_service=None):
        self.root_snapshots_dir = root_snapshots_dir or settings.snapshots_dir
        self.record_service = record_service or salesforce_record_service

    def _get_org_snapshot_dir(self, org_id: str) -> Path:
        safe_org = (org_id or "default_org").strip()
        org_dir = self.root_snapshots_dir / safe_org
        org_dir.mkdir(parents=True, exist_ok=True)
        return org_dir

    def create_snapshot(
        self,
        org_id: str,
        s_object_type: str,
        name: Optional[str] = None,
        selected_fields: Optional[List[str]] = None,
        records: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        canonical = self.record_service.canonicalize_object(s_object_type)
        ts = int(time.time())
        snap_id = f"SNAP-{canonical.upper()}-{ts}"

        snap_name = name.strip() if name and name.strip() else f"{canonical} Pre-Merge Snapshot {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}"

        recs = records or []
        fields = selected_fields or (list(recs[0].keys()) if recs else ["Id", "Name"])

        snapshot_dict = {
            "snapshotId": snap_id,
            "orgId": org_id,
            "sObjectType": canonical,
            "name": snap_name,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "recordCount": len(recs),
            "fields": fields,
            "records": recs
        }

        # Write to JSON file
        org_dir = self._get_org_snapshot_dir(org_id)
        snap_file = org_dir / f"{snap_id}.json"
        snap_file.write_text(json.dumps(snapshot_dict, indent=2), encoding="utf-8")

        return {
            "snapshotId": snap_id,
            "orgId": org_id,
            "sObjectType": canonical,
            "name": snap_name,
            "createdAt": snapshot_dict["createdAt"],
            "recordCount": len(recs),
            "fields": fields
        }

    def list_snapshots(
        self,
        org_id: str,
        s_object_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        org_dir = self._get_org_snapshot_dir(org_id)
        if not org_dir.is_dir():
            return []

        results = []
        for snap_file in sorted(org_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(snap_file.read_text(encoding="utf-8"))
                if not s_object_type or data.get("sObjectType", "").lower() == s_object_type.lower():
                    results.append({
                        "snapshotId": data.get("snapshotId"),
                        "orgId": data.get("orgId"),
                        "sObjectType": data.get("sObjectType"),
                        "name": data.get("name"),
                        "createdAt": data.get("createdAt"),
                        "recordCount": data.get("recordCount", len(data.get("records", []))),
                        "fields": data.get("fields", [])
                    })
            except Exception:
                pass

        return results

    def get_snapshot(self, org_id: str, snapshot_id: str) -> Optional[Dict[str, Any]]:
        org_dir = self._get_org_snapshot_dir(org_id)
        snap_file = org_dir / f"{snapshot_id}.json"
        if snap_file.is_file():
            try:
                return json.loads(snap_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return None

    def delete_snapshot(self, org_id: str, snapshot_id: str) -> bool:
        org_dir = self._get_org_snapshot_dir(org_id)
        snap_file = org_dir / f"{snapshot_id}.json"
        if snap_file.is_file():
            snap_file.unlink()
            return True
        return False


snapshot_service = SnapshotService()
