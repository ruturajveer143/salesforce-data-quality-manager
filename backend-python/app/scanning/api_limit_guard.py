"""Salesforce API usage monitoring, adaptive throttling, concurrency locking, and limit protection."""

from __future__ import annotations

import asyncio
import random
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Deque, Dict, Optional, Tuple

import httpx

SFORCE_LIMIT_RE = re.compile(r"api-usage\s*=\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)
BULK_BATCH_RE = re.compile(r"DailyBulkApiBatches\s*=\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)


class SalesforceLimitExceededError(RuntimeError):
    """Raised on HTTP 429 or Salesforce REQUEST_LIMIT_EXCEEDED."""

    def __init__(self, message: str, retry_after_seconds: float = 300.0, code: str = "REQUEST_LIMIT_EXCEEDED"):
        super().__init__(message)
        self.retry_after_seconds = max(5.0, float(retry_after_seconds))
        self.code = code


class SalesforceAuthExpiredError(PermissionError):
    """Raised when OAuth token is expired/revoked and silent refresh fails."""


class SalesforcePermissionError(PermissionError):
    """Raised on non-limit HTTP 403 / insufficient object or API permission."""


class TransientSalesforceError(RuntimeError):
    """Raised when transient 5xx / timeout retries are exhausted safely."""


def parse_retry_after(headers: Any, default_seconds: float = 120.0) -> float:
    if not headers:
        return default_seconds
    raw = None
    for k, v in headers.items():
        if str(k).lower() == "retry-after":
            raw = str(v).strip()
            break
    if not raw:
        return default_seconds
    try:
        secs = float(raw)
        return max(1.0, min(3600.0, secs))
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(1.0, min(3600.0, delta))
    except Exception:
        return default_seconds


def response_indicates_limit_exceeded(status_code: int, body_text: str = "") -> bool:
    if status_code == 429:
        return True
    upper = (body_text or "").upper()
    return (
        "REQUEST_LIMIT_EXCEEDED" in upper
        or "API_CURRENTLY_DISABLED" in upper
        or "CONCURRENT_REQUEST_LIMIT_EXCEEDED" in upper
    )


@dataclass
class OrgApiUsageState:
    org_id: str
    dqm_requests_total: int = 0
    scan_requests_total: int = 0
    recent_timestamps: Deque[float] = field(default_factory=deque)
    last_request_at: Optional[float] = None

    # Org-wide Salesforce API usage (NEVER guessed; None when unavailable)
    org_usage_known: bool = False
    org_usage_used: Optional[int] = None
    org_usage_max: Optional[int] = None
    org_usage_source: str = "UNAVAILABLE"  # HEADER | LIMITS_API | UNAVAILABLE
    org_usage_reason: Optional[str] = "No Salesforce response headers or /limits telemetry observed yet"
    last_limits_probe_at: float = 0.0

    # Adaptive pacing state
    base_interval_ms: float = 100.0
    current_interval_ms: float = 100.0
    consecutive_successes: int = 0
    throttle_events: int = 0
    paused_until: float = 0.0
    paused_reason: Optional[str] = None
    last_pace_at: float = 0.0

    def prune_recent(self, now: Optional[float] = None) -> None:
        t = now or time.time()
        cutoff = t - 60.0
        while self.recent_timestamps and self.recent_timestamps[0] < cutoff:
            self.recent_timestamps.popleft()

    @property
    def org_usage_pct(self) -> Optional[float]:
        if not self.org_usage_known or self.org_usage_used is None or not self.org_usage_max:
            return None
        return round((self.org_usage_used / self.org_usage_max) * 100.0, 2)

    @property
    def warning_state(self) -> str:
        now = time.time()
        if self.paused_until > now:
            return "PAUSED_LIMIT"
        pct = self.org_usage_pct
        if pct is not None:
            if pct >= 85.0:
                return "CRITICAL"
            if pct >= 70.0:
                return "WARNING"
            return "THROTTLED" if self.current_interval_ms > self.base_interval_ms * 1.5 else "OK"
        if self.current_interval_ms > self.base_interval_ms * 1.5:
            return "THROTTLED"
        return "UNKNOWN"

    def to_dict(self) -> Dict[str, Any]:
        now = time.time()
        self.prune_recent(now)
        pct = self.org_usage_pct
        remaining = (
            max(0, self.org_usage_max - self.org_usage_used)
            if (self.org_usage_known and self.org_usage_used is not None and self.org_usage_max is not None)
            else None
        )
        return {
            "orgId": self.org_id,
            "dqmRequestsTotal": self.dqm_requests_total,
            "scanRequestsTotal": self.scan_requests_total,
            "recentRequestRatePerMin": len(self.recent_timestamps),
            "lastApiRequestAt": (
                datetime.fromtimestamp(self.last_request_at, timezone.utc).isoformat()
                if self.last_request_at
                else None
            ),
            "orgUsageAvailable": self.org_usage_known,
            "orgUsageUsed": self.org_usage_used,
            "orgUsageMax": self.org_usage_max,
            "orgUsageRemaining": remaining,
            "orgUsagePct": pct,
            "orgUsageSource": self.org_usage_source,
            "orgUsageNote": self.org_usage_reason,
            "currentIntervalMs": round(self.current_interval_ms, 1),
            "throttleEvents": self.throttle_events,
            "warningState": self.warning_state,
            "pausedUntil": (
                datetime.fromtimestamp(self.paused_until, timezone.utc).isoformat()
                if self.paused_until > now
                else None
            ),
            "pausedReason": self.paused_reason if self.paused_until > now else None,
        }


class SalesforceApiLimitGuard:
    """
    Central coordinator for Salesforce API request budgeting, adaptive pacing,
    Sforce-Limit-Info header inspection, cooldown pausing, and single-large-scan-per-org locking.
    """

    def __init__(
        self,
        base_interval_ms: float = 100.0,
        max_interval_ms: float = 5000.0,
        limits_probe_cooldown_seconds: float = 120.0,
        max_transient_retries: int = 3,
        max_concurrent_large_scans_per_org: int = 1,
        proactive_pause_pct: Optional[float] = None,
    ):
        # Wave 2 / F-4: configurable proactive pause threshold (default 80% of daily API usage).
        import os as _os

        if proactive_pause_pct is None:
            raw = _os.environ.get("DQM_API_PROACTIVE_PAUSE_PCT")
            try:
                proactive_pause_pct = float(raw) if raw not in (None, "") else 80.0
            except (TypeError, ValueError):
                proactive_pause_pct = 80.0
        self.proactive_pause_pct = min(100.0, max(1.0, float(proactive_pause_pct)))
        self.base_interval_ms = max(0.0, float(base_interval_ms))
        self.max_interval_ms = max(self.base_interval_ms, float(max_interval_ms))
        self.limits_probe_cooldown_seconds = float(limits_probe_cooldown_seconds)
        self.max_transient_retries = max(0, int(max_transient_retries))
        self.max_concurrent_large_scans_per_org = max(1, int(max_concurrent_large_scans_per_org))

        self._lock = threading.RLock()
        self._org_states: Dict[str, OrgApiUsageState] = {}
        self._async_locks: Dict[str, asyncio.Lock] = {}
        self._active_scans_by_org: Dict[str, Dict[str, float]] = {}

    def _get_state(self, org_id: Optional[str]) -> OrgApiUsageState:
        oid = (org_id or "DISCONNECTED").strip() or "DISCONNECTED"
        with self._lock:
            st = self._org_states.get(oid)
            if st is None:
                st = OrgApiUsageState(
                    org_id=oid,
                    base_interval_ms=self.base_interval_ms,
                    current_interval_ms=self.base_interval_ms,
                )
                self._org_states[oid] = st
            return st

    def _get_async_lock(self, org_id: Optional[str]) -> asyncio.Lock:
        oid = (org_id or "DISCONNECTED").strip() or "DISCONNECTED"
        with self._lock:
            # Bind lock per running loop cleanly if multiple pytest event loops are created sequentially
            try:
                loop = asyncio.get_running_loop()
                key = f"{oid}:{id(loop)}"
            except RuntimeError:
                key = oid
            lk = self._async_locks.get(key)
            if lk is None:
                lk = asyncio.Lock()
                self._async_locks[key] = lk
            return lk

    def try_acquire_scan_slot(self, org_id: str, scan_id: str) -> Tuple[bool, Optional[str]]:
        oid = (org_id or "DISCONNECTED").strip() or "DISCONNECTED"
        with self._lock:
            active = self._active_scans_by_org.setdefault(oid, {})
            if scan_id in active:
                return True, None
            if len(active) >= self.max_concurrent_large_scans_per_org:
                other_id = next(iter(active.keys()))
                return False, other_id
            active[scan_id] = time.time()
            return True, None

    def release_scan_slot(self, org_id: str, scan_id: str) -> None:
        oid = (org_id or "DISCONNECTED").strip() or "DISCONNECTED"
        with self._lock:
            active = self._active_scans_by_org.get(oid)
            if active:
                active.pop(scan_id, None)

    def get_usage_snapshot(self, org_id: Optional[str]) -> Dict[str, Any]:
        return self._get_state(org_id).to_dict()

    def ensure_write_allowed(self, org_id: Optional[str], operation: str = "WRITE") -> None:
        """
        Wave 2 / F-4: every mutation (REST PATCH, sObject Collections, SOAP merge, reparent, delete)
        must pass through the same guard as scans.

        Raises SalesforceLimitExceededError when the org is in cooldown or when the proactive usage
        threshold is reached, so a destructive write is never the request that exhausts the org.
        """
        st = self._get_state(org_id)
        now = time.time()
        if st.paused_until > now:
            wait_secs = round(st.paused_until - now, 1)
            raise SalesforceLimitExceededError(
                st.paused_reason or f"Salesforce API limit cooldown active ({wait_secs}s remaining).",
                retry_after_seconds=wait_secs,
            )
        pct = st.org_usage_pct
        if pct is not None and pct >= self.proactive_pause_pct:
            raise SalesforceLimitExceededError(
                f"Proactive API pause: org daily API usage is {pct:.1f}% "
                f"(threshold {self.proactive_pause_pct:.0f}%). {operation} blocked until usage drops.",
                retry_after_seconds=300.0,
                code="PROACTIVE_API_PAUSE",
            )

    def proactive_state(self, org_id: Optional[str]) -> Dict[str, Any]:
        st = self._get_state(org_id)
        pct = st.org_usage_pct
        return {
            "thresholdPct": self.proactive_pause_pct,
            "usagePct": pct,
            "writeBlocked": bool(pct is not None and pct >= self.proactive_pause_pct),
            "pausedUntil": st.paused_until or None,
        }

    def record_headers(self, org_id: Optional[str], headers: Any, is_scan: bool = False) -> None:
        st = self._get_state(org_id)
        now = time.time()
        with self._lock:
            st.dqm_requests_total += 1
            if is_scan:
                st.scan_requests_total += 1
            st.last_request_at = now
            st.recent_timestamps.append(now)
            st.prune_recent(now)

            if headers:
                limit_val = None
                for k, v in headers.items():
                    if str(k).lower() == "sforce-limit-info":
                        limit_val = str(v)
                        break
                if limit_val:
                    m = SFORCE_LIMIT_RE.search(limit_val)
                    if m:
                        used = int(m.group(1))
                        max_lim = int(m.group(2))
                        if max_lim > 0:
                            st.org_usage_known = True
                            st.org_usage_used = used
                            st.org_usage_max = max_lim
                            st.org_usage_source = "HEADER"
                            st.org_usage_reason = "Observed via Salesforce Sforce-Limit-Info response header"
                            self._adjust_pacing_from_usage_unlocked(st)

    def _adjust_pacing_from_usage_unlocked(self, st: OrgApiUsageState) -> None:
        pct = st.org_usage_pct
        if pct is None:
            return
        if pct >= 85.0:
            st.current_interval_ms = max(st.current_interval_ms, min(self.max_interval_ms, 2000.0))
        elif pct >= 70.0:
            st.current_interval_ms = max(st.current_interval_ms, min(self.max_interval_ms, 600.0))
        elif st.consecutive_successes >= 5 and st.current_interval_ms > st.base_interval_ms:
            st.current_interval_ms = max(st.base_interval_ms, st.current_interval_ms * 0.85)

    def _on_success(self, org_id: Optional[str], headers: Any, is_scan: bool) -> None:
        st = self._get_state(org_id)
        with self._lock:
            st.consecutive_successes += 1
            if st.consecutive_successes >= 4 and st.current_interval_ms > st.base_interval_ms:
                st.current_interval_ms = max(st.base_interval_ms, st.current_interval_ms * 0.85)
        self.record_headers(org_id, headers, is_scan=is_scan)

    def _on_transient_throttle(self, org_id: Optional[str], headers: Any = None, is_scan: bool = False) -> None:
        st = self._get_state(org_id)
        with self._lock:
            st.consecutive_successes = 0
            st.throttle_events += 1
            next_ms = max(self.base_interval_ms * 2, st.current_interval_ms * 2, 250.0)
            st.current_interval_ms = min(self.max_interval_ms, next_ms)
        if headers is not None:
            self.record_headers(org_id, headers, is_scan=is_scan)

    def _on_limit_exceeded(self, org_id: Optional[str], retry_after_secs: float, reason: str) -> None:
        st = self._get_state(org_id)
        with self._lock:
            st.consecutive_successes = 0
            st.throttle_events += 1
            st.current_interval_ms = self.max_interval_ms
            st.paused_until = time.time() + max(5.0, retry_after_secs)
            st.paused_reason = reason

    async def probe_org_limits_if_allowed(
        self,
        org_id: str,
        instance_url: str,
        token: str,
        client: httpx.AsyncClient,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Queries /services/data/v60.0/limits/ sparingly (respecting cooldown) to populate org usage if authorized."""
        st = self._get_state(org_id)
        now = time.time()
        if not force and (now - st.last_limits_probe_at) < self.limits_probe_cooldown_seconds:
            return st.to_dict()
        st.last_limits_probe_at = now
        url = f"{instance_url.rstrip('/')}/services/data/v60.0/limits/"
        try:
            resp = await client.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
            self.record_headers(org_id, resp.headers, is_scan=False)
            if resp.status_code == 200:
                payload = resp.json()
                daily = payload.get("DailyApiRequests") if isinstance(payload, dict) else None
                if isinstance(daily, dict) and isinstance(daily.get("Max"), int) and isinstance(daily.get("Remaining"), int):
                    max_val = int(daily["Max"])
                    rem_val = max(0, int(daily["Remaining"]))
                    used_val = max(0, max_val - rem_val)
                    with self._lock:
                        st.org_usage_known = True
                        st.org_usage_used = used_val
                        st.org_usage_max = max_val
                        st.org_usage_source = "LIMITS_API"
                        st.org_usage_reason = "Observed via Salesforce /services/data/v60.0/limits/ DailyApiRequests"
                        self._adjust_pacing_from_usage_unlocked(st)
            elif resp.status_code == 403 and not st.org_usage_known:
                with self._lock:
                    st.org_usage_source = "UNAVAILABLE"
                    st.org_usage_reason = "Salesforce /limits endpoint requires View Setup/API limits permission (unavailable for user)"
        except Exception as exc:
            if not st.org_usage_known:
                with self._lock:
                    st.org_usage_source = "UNAVAILABLE"
                    st.org_usage_reason = f"Unable to read Salesforce org limits ({type(exc).__name__})"
        return st.to_dict()

    async def request_with_protection(
        self,
        org_id: str,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        json_body: Any = None,
        client: Optional[httpx.AsyncClient] = None,
        token_refresher: Optional[Callable[[], Any]] = None,
        is_scan: bool = True,
        timeout_seconds: float = 30.0,
    ) -> httpx.Response:
        """
        Executes a Salesforce HTTP call with adaptive request pacing, cooldown guards,
        HTTP 429 / REQUEST_LIMIT_EXCEEDED circuit-breaking, single OAuth refresh on 401,
        and bounded jittered exponential backoff on transient 5xx/timeouts.
        """
        st = self._get_state(org_id)
        now = time.time()
        if st.paused_until > now:
            wait_secs = round(st.paused_until - now, 1)
            raise SalesforceLimitExceededError(
                st.paused_reason or f"Salesforce API limit cooldown active ({wait_secs}s remaining).",
                retry_after_seconds=wait_secs,
            )

        own_client = client is None
        http_client = client or httpx.AsyncClient(timeout=timeout_seconds)
        req_headers = dict(headers or {})
        refreshed_once = False
        attempt = 0

        try:
            while True:
                # Shared per-org pacing gate prevents burst concurrency
                async with self._get_async_lock(org_id):
                    now = time.time()
                    if st.paused_until > now:
                        wait_secs = round(st.paused_until - now, 1)
                        raise SalesforceLimitExceededError(
                            st.paused_reason or f"Salesforce API limit cooldown active ({wait_secs}s remaining).",
                            retry_after_seconds=wait_secs,
                        )
                    min_gap_sec = st.current_interval_ms / 1000.0
                    elapsed = now - st.last_pace_at
                    if elapsed < min_gap_sec:
                        await asyncio.sleep(min_gap_sec - elapsed)
                    st.last_pace_at = time.time()

                    try:
                        resp = await http_client.request(method, url, headers=req_headers, json=json_body)
                    except (httpx.TimeoutException, httpx.NetworkError, httpx.TransportError) as net_exc:
                        self._on_transient_throttle(org_id, headers=None, is_scan=is_scan)
                        if attempt >= self.max_transient_retries:
                            raise TransientSalesforceError(
                                f"Salesforce network/timeout after {attempt + 1} attempts: {net_exc}"
                            ) from net_exc
                        delay = min(15.0, (0.6 * (2 ** attempt)) * random.uniform(0.75, 1.25))
                        attempt += 1
                        await asyncio.sleep(delay)
                        continue

                body_preview = ""
                if resp.status_code >= 400:
                    try:
                        body_preview = resp.text[:800]
                    except Exception:
                        body_preview = ""

                # 1. API limit reached -> NEVER continuously retry
                if response_indicates_limit_exceeded(resp.status_code, body_preview):
                    retry_after = parse_retry_after(resp.headers, default_seconds=300.0)
                    msg = f"Salesforce API limit reached (HTTP {resp.status_code}): {body_preview or 'REQUEST_LIMIT_EXCEEDED'}"
                    self.record_headers(org_id, resp.headers, is_scan=is_scan)
                    self._on_limit_exceeded(org_id, retry_after, msg)
                    raise SalesforceLimitExceededError(msg, retry_after_seconds=retry_after)

                # 2. OAuth expired -> single silent refresh
                if resp.status_code == 401 and token_refresher is not None and not refreshed_once:
                    self.record_headers(org_id, resp.headers, is_scan=is_scan)
                    new_token = await token_refresher()
                    if new_token:
                        refreshed_once = True
                        req_headers["Authorization"] = f"Bearer {new_token}"
                        continue
                    raise SalesforceAuthExpiredError("Salesforce OAuth session expired or was revoked. Reconnect required.")
                if resp.status_code == 401:
                    self.record_headers(org_id, resp.headers, is_scan=is_scan)
                    raise SalesforceAuthExpiredError("Salesforce OAuth session unauthorized (HTTP 401).")

                # 3. Permission / capability error
                if resp.status_code == 403:
                    self.record_headers(org_id, resp.headers, is_scan=is_scan)
                    raise SalesforcePermissionError(f"Salesforce permission denied (HTTP 403): {body_preview}")

                # 4. Transient 5xx errors -> jittered backoff, bounded retries
                if resp.status_code >= 500:
                    self._on_transient_throttle(org_id, headers=resp.headers, is_scan=is_scan)
                    if attempt >= self.max_transient_retries:
                        raise TransientSalesforceError(
                            f"Salesforce temporary server error (HTTP {resp.status_code}) after {attempt + 1} attempts: {body_preview}"
                        )
                    retry_hdr = parse_retry_after(resp.headers, default_seconds=0.0) if any(
                        str(k).lower() == "retry-after" for k in resp.headers.keys()
                    ) else 0.0
                    delay = retry_hdr if retry_hdr > 0 else min(20.0, (0.8 * (2 ** attempt)) * random.uniform(0.75, 1.3))
                    attempt += 1
                    await asyncio.sleep(delay)
                    continue

                self._on_success(org_id, resp.headers, is_scan=is_scan)
                return resp
        finally:
            if own_client:
                await http_client.aclose()


api_limit_guard = SalesforceApiLimitGuard()
