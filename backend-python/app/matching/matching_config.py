"""Configurable field weights and penalties for rule-based duplicate matching."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional
from app.core.config import settings

DEFAULT_MATCHING_CONFIG: Dict[str, int] = {
    "nameWeight": 50,
    "phoneWeight": 45,
    "emailWeight": 45,
    "domainWeight": 20,
    "addressWeight": 25,
    "secondaryFieldWeight": 25,
    "legalSuffixPenalty": 25,
    "geographicPenalty": 20,
}


#: Finding D-2: non-native (custom object) consolidation requires an explicit admin-configured
#: matching field set per object. Stored next to the weights so it survives restarts.
_CUSTOM_MATCHING_FIELDS_KEY = "customObjectMatchingFields"

_DIR_CACHE: Dict[str, Any] = {"env": object(), "dir": None}


def _config_path():
    env_val = os.environ.get("DQM_DIR")
    if _DIR_CACHE["env"] == env_val and _DIR_CACHE["dir"] is not None:
        return _DIR_CACHE["dir"] / "matching-config.json"
    d = settings.dqm_dir
    _DIR_CACHE["env"] = env_val
    _DIR_CACHE["dir"] = d
    return d / "matching-config.json"


def sanitize_matching_config(raw: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    cfg = dict(DEFAULT_MATCHING_CONFIG)
    if not isinstance(raw, dict):
        return cfg
    raw = {k: v for k, v in raw.items() if k != _CUSTOM_MATCHING_FIELDS_KEY}
    for key, default_val in DEFAULT_MATCHING_CONFIG.items():
        if key in raw and raw[key] is not None:
            try:
                val = int(raw[key])
                cfg[key] = max(0, min(100, val))
            except Exception:
                cfg[key] = default_val
    return cfg


_CONFIG_CACHE: Dict[str, Any] = {"env": object(), "path": None, "mtime_ns": None, "checked_at": 0.0, "config": None}

#: Per-object admin field selections, guarded by its own lock-free copy of the same cache entry.
_CUSTOM_FIELDS_CACHE: Dict[str, Any] = {"env": object(), "path": None, "mtime_ns": None, "values": None}


def _read_config_file() -> Dict[str, Any]:
    """Reads the raw (unsanitised) config document, returning {} when absent/unreadable."""
    path = _config_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def get_custom_object_matching_fields() -> Dict[str, list]:
    """
    Returns {SObjectType: [fieldName, ...]} — the operator's explicit matching schemas for objects
    that have no native Salesforce merge. An empty/missing entry means the object is NOT eligible
    for non-native consolidation (findings D-2 / B-1).
    """
    raw = _read_config_file().get(_CUSTOM_MATCHING_FIELDS_KEY)
    out: Dict[str, list] = {}
    if isinstance(raw, dict):
        for obj, fields in raw.items():
            name = str(obj or "").strip()
            if not name or not isinstance(fields, (list, tuple)):
                continue
            cleaned = [str(f).strip() for f in fields if str(f or "").strip()]
            if cleaned:
                out[name] = cleaned
    return out


def set_custom_object_matching_fields(value: Dict[str, Any]) -> Dict[str, list]:
    """Persists (merging) the per-object matching field selections supplied by the admin."""
    current = _read_config_file()
    existing = current.get(_CUSTOM_MATCHING_FIELDS_KEY)
    merged: Dict[str, list] = dict(existing) if isinstance(existing, dict) else {}
    for obj, fields in (value or {}).items():
        name = str(obj or "").strip()
        if not name:
            continue
        if not isinstance(fields, (list, tuple)):
            continue
        cleaned = [str(f).strip() for f in fields if str(f or "").strip()]
        if cleaned:
            merged[name] = cleaned
        else:
            merged.pop(name, None)
    current[_CUSTOM_MATCHING_FIELDS_KEY] = merged
    path = _config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass
    # Force the weights cache to re-read on next access.
    _CONFIG_CACHE["mtime_ns"] = None
    return get_custom_object_matching_fields()


def get_matching_fields_for_object(s_object_type: str) -> Optional[list]:
    """
    Explicit matching schema for one object, or None when the admin has not configured it.
    Lookup is case-insensitive on the API name.
    """
    target = str(s_object_type or "").strip().lower()
    if not target:
        return None
    for obj, fields in get_custom_object_matching_fields().items():
        if obj.lower() == target:
            return fields
    return None


def requires_configured_matching_fields(s_object_type: str) -> bool:
    """Non-native/custom objects need an explicit admin field set (standard objects never do)."""
    name = str(s_object_type or "").strip()
    if not name:
        return False
    return name.endswith("__c") or name not in {"Account", "Contact", "Lead"}


def get_matching_config() -> Dict[str, int]:
    now = time.monotonic()
    env_val = os.environ.get("DQM_DIR")
    if (
        _CONFIG_CACHE["config"] is not None
        and _CONFIG_CACHE["env"] == env_val
        and (now - float(_CONFIG_CACHE.get("checked_at") or 0.0)) < 1.0
    ):
        return dict(_CONFIG_CACHE["config"])
    path = _config_path()
    path_str = str(path)
    try:
        if path.is_file():
            mtime_ns = path.stat().st_mtime_ns
            if (
                _CONFIG_CACHE["path"] == path_str
                and _CONFIG_CACHE["mtime_ns"] == mtime_ns
                and _CONFIG_CACHE["config"] is not None
            ):
                _CONFIG_CACHE["checked_at"] = now
                return dict(_CONFIG_CACHE["config"])
            data = json.loads(path.read_text(encoding="utf-8"))
            clean = sanitize_matching_config(data)
            _CONFIG_CACHE["env"] = env_val
            _CONFIG_CACHE["path"] = path_str
            _CONFIG_CACHE["mtime_ns"] = mtime_ns
            _CONFIG_CACHE["checked_at"] = now
            _CONFIG_CACHE["config"] = clean
            return dict(clean)
    except Exception:
        pass
    _CONFIG_CACHE["env"] = env_val
    _CONFIG_CACHE["path"] = path_str
    _CONFIG_CACHE["mtime_ns"] = None
    _CONFIG_CACHE["checked_at"] = now
    _CONFIG_CACHE["config"] = dict(DEFAULT_MATCHING_CONFIG)
    return dict(DEFAULT_MATCHING_CONFIG)


def update_matching_config(payload: Dict[str, Any]) -> Dict[str, int]:
    current = get_matching_config()
    merged = {**current, **(payload or {})}
    clean = sanitize_matching_config(merged)
    path = _config_path()
    mtime_ns = None
    try:
        # Preserve the admin's per-object matching field sets across weight updates.
        doc: Dict[str, Any] = dict(clean)
        existing_fields = _read_config_file().get(_CUSTOM_MATCHING_FIELDS_KEY)
        if isinstance(existing_fields, dict) and existing_fields:
            doc[_CUSTOM_MATCHING_FIELDS_KEY] = existing_fields
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        mtime_ns = path.stat().st_mtime_ns
    except Exception:
        pass
    # Immediately refresh in-memory cache so subsequent scans never see stale weights
    _CONFIG_CACHE["env"] = os.environ.get("DQM_DIR")
    _CONFIG_CACHE["path"] = str(path)
    _CONFIG_CACHE["mtime_ns"] = mtime_ns
    _CONFIG_CACHE["checked_at"] = time.monotonic()
    _CONFIG_CACHE["config"] = dict(clean)
    return dict(clean)


def reset_matching_config() -> Dict[str, int]:
    return update_matching_config(DEFAULT_MATCHING_CONFIG)
