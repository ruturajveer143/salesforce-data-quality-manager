import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from app.core.config import settings
from app.salesforce.record_service import salesforce_record_service

SAFE_ORG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
SAFE_SNAPSHOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,100}$")


def _restrict_file_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass


class SnapshotService:
    def __init__(self, root_snapshots_dir: Optional[Path] = None, record_service=None):
        self.root_snapshots_dir = root_snapshots_dir or settings.snapshots_dir
        self.record_service = record_service or salesforce_record_service

    def _get_org_snapshot_dir(self, org_id: str, create: bool = True) -> Path:
        safe_org = (org_id or "default_org").strip()
        if not SAFE_ORG_ID_RE.fullmatch(safe_org):
            raise ValueError(f"Invalid orgId for snapshot storage: {org_id!r}")
        root_resolved = self.root_snapshots_dir.resolve()
        org_dir = (root_resolved / safe_org).resolve()
        if not org_dir.is_relative_to(root_resolved) or org_dir == root_resolved:
            raise ValueError(f"Unsafe snapshot org directory path: {org_id!r}")
        if create:
            org_dir.mkdir(parents=True, exist_ok=True)
        return org_dir

    def _resolve_snapshot_file(self, org_id: str, snapshot_id: str, create_dir: bool = False) -> Path:
        clean_id = (snapshot_id or "").strip()
        if not SAFE_SNAPSHOT_ID_RE.fullmatch(clean_id):
            raise ValueError(f"Invalid snapshotId: {snapshot_id!r}")
        org_dir = self._get_org_snapshot_dir(org_id, create=create_dir)
        snap_file = (org_dir / f"{clean_id}.json").resolve()
        if not snap_file.is_relative_to(org_dir) or snap_file.parent != org_dir:
            raise ValueError(f"Unsafe snapshot file path: {snapshot_id!r}")
        return snap_file

    def create_snapshot(
        self,
        org_id: str,
        s_object_type: str,
        name: Optional[str] = None,
        selected_fields: Optional[List[str]] = None,
        records: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        canonical = self.record_service.canonicalize_object(s_object_type)
        safe_obj_tag = re.sub(r"[^A-Za-z0-9_]", "_", canonical.upper())[:40]
        ts = int(time.time())
        suffix = secrets.token_hex(3).upper()
        snap_id = f"SNAP-{safe_obj_tag}-{ts}-{suffix}"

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

        # Write to JSON file with restrictive POSIX permissions
        snap_file = self._resolve_snapshot_file(org_id, snap_id, create_dir=True)
        snap_file.write_text(json.dumps(snapshot_dict, indent=2), encoding="utf-8")
        _restrict_file_permissions(snap_file)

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
        org_dir = self._get_org_snapshot_dir(org_id, create=True)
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
        try:
            snap_file = self._resolve_snapshot_file(org_id, snapshot_id, create_dir=False)
        except ValueError:
            return None
        if snap_file.is_file():
            try:
                return json.loads(snap_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return None

    def delete_snapshot(self, org_id: str, snapshot_id: str) -> bool:
        try:
            snap_file = self._resolve_snapshot_file(org_id, snapshot_id, create_dir=False)
        except ValueError:
            return False
        if snap_file.is_file():
            snap_file.unlink()
            return True
        return False


snapshot_service = SnapshotService()
