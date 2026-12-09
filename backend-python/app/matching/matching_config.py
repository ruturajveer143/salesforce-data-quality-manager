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
    for key, default_val in DEFAULT_MATCHING_CONFIG.items():
        if key in raw and raw[key] is not None:
            try:
                val = int(raw[key])
                cfg[key] = max(0, min(100, val))
            except Exception:
                cfg[key] = default_val
    return cfg


_CONFIG_CACHE: Dict[str, Any] = {"env": object(), "path": None, "mtime_ns": None, "checked_at": 0.0, "config": None}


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
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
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
