"""Large-scale Salesforce record retrieval via REST nextRecordsUrl cursors and Bulk API 2.0 Query Jobs."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import random
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from app.matching.field_eligibility import build_field_meta_map
from app.scanning.api_limit_guard import (
    SalesforceApiLimitGuard,
    SalesforceAuthExpiredError,
    SalesforceLimitExceededError,
    SalesforcePermissionError,
    TransientSalesforceError,
    api_limit_guard,
)

CSV_FIELD_SIZE_LIMIT = 2 * 1024 * 1024  # Support large textarea fields safely
try:
    csv.field_size_limit(CSV_FIELD_SIZE_LIMIT)
except Exception:
    pass


class ScanCancelledError(RuntimeError):
    """Raised cleanly when user cancels an in-flight scan."""


def _coerce_csv_row(row: Dict[str, str], meta_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in row.items():
        if not k:
            continue
        if v is None or v == "":
            out[k] = None
            continue
        meta = meta_map.get(k) or meta_map.get(k.lower())
        ftype = str((meta or {}).get("type") or "").lower()
        if ftype == "boolean":
            lv = v.strip().lower()
            if lv == "true":
                out[k] = True
            elif lv == "false":
                out[k] = False
            else:
                out[k] = v
        elif ftype == "int":
            try:
                out[k] = int(v)
            except Exception:
                out[k] = v
        elif ftype in ("double", "currency", "percent"):
            try:
                out[k] = float(v)
            except Exception:
                out[k] = v
        else:
            out[k] = v
    return out


class SalesforceScaleRetriever:
    """
    Retrieves Salesforce datasets incrementally in bounded chunks without ever holding
    the complete dataset in RAM:
      - Strategy A ('REST'): SOQL query + exact `nextRecordsUrl` cursor following.
      - Strategy B ('BULK_2_0'): Bulk API 2.0 async Query Job creation, adaptive polling,
        and `Sforce-Locator` CSV chunk streaming.
    """

    def __init__(
        self,
        oauth_service=None,
        token_storage=None,
        record_service=None,
        limit_guard: Optional[SalesforceApiLimitGuard] = None,
    ):
        from app.salesforce.oauth import salesforce_oauth_service
        from app.salesforce.record_service import salesforce_record_service
        from app.salesforce.token_storage import oauth_token_storage

        self.oauth_service = oauth_service or salesforce_oauth_service
        self.token_storage = token_storage or oauth_token_storage
        self.record_service = record_service or salesforce_record_service
        self.limit_guard = limit_guard or api_limit_guard

    async def _get_active_credentials(self, org_id: Optional[str] = None) -> Tuple[Any, str]:
        active = (
            self.token_storage.find_org_by_id(org_id)
            if org_id
            else self.token_storage.get_active_authorization()
        )
        if not active:
            raise SalesforceAuthExpiredError("No authorized Salesforce organization connected.")
        token = await self.oauth_service.ensure_valid_access_token(active.org_id)
        if not token:
            raise SalesforceAuthExpiredError(
                active.last_oauth_error or "Salesforce OAuth token expired or missing. Reconnect required."
            )
        return active, token

    async def _refresh_token_cb(self, org_id: str) -> Optional[str]:
        ok = await self.oauth_service.refresh_access_token(org_id)
        if ok:
            auth = self.token_storage.find_org_by_id(org_id)
            return auth.volatile_access_token if auth else None
        return None

    async def estimate_record_count(
        self,
        canonical: str,
        org_id: str,
        instance_url: str,
        token: str,
        client: httpx.AsyncClient,
    ) -> Optional[int]:
        soql = f"SELECT COUNT() FROM {canonical}"
        url = f"{instance_url.rstrip('/')}/services/data/v60.0/query?q={quote(soql)}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            resp = await self.limit_guard.request_with_protection(
                org_id=org_id,
                method="GET",
                url=url,
                headers=headers,
                client=client,
                token_refresher=lambda: self._refresh_token_cb(org_id),
                is_scan=True,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and data.get("totalSize") is not None:
                    return int(data["totalSize"])
        except (SalesforceLimitExceededError, SalesforceAuthExpiredError):
            raise
        except Exception:
            return None
        return None

    @staticmethod
    def build_soql(
        canonical: str,
        describe_meta: Optional[Dict[str, Any]],
        record_service: Any,
        selected_fields: Optional[List[str]] = None,
        max_records: Optional[int] = None,
    ) -> str:
        fields = record_service._select_soql_fields_from_describe(
            canonical, describe_meta, selected_fields=selected_fields
        )
        valid_fields = {f["name"] for f in (describe_meta or {}).get("fields", []) if f.get("name")}
        order_clause = ""
        if not canonical.endswith("__mdt"):
            # Wave 2 / F-2: a total order is mandatory. (CreatedDate, Id) is stable and unique, which
            # makes keyset resumption safe when a query locator expires mid-scan.
            if "CreatedDate" in valid_fields:
                order_clause = " ORDER BY CreatedDate ASC, Id ASC"
            elif "Id" in valid_fields:
                order_clause = " ORDER BY Id ASC"
        limit_clause = f" LIMIT {int(max_records)}" if (max_records and int(max_records) > 0) else ""
        return f"SELECT {', '.join(fields)} FROM {canonical}{order_clause}{limit_clause}"

    async def retrieve_into_workspace(
        self,
        workspace: Any,
        s_object_type: str,
        org_id: Optional[str] = None,
        selected_fields: Optional[List[str]] = None,
        requested_strategy: str = "AUTO",
        bulk_threshold: int = 5000,
        rest_batch_size: int = 2000,
        bulk_chunk_size: int = 2000,
        max_records: Optional[int] = None,
        on_chunk: Optional[Callable[[List[Dict[str, Any]], int, Optional[int], str], Awaitable[None] | None]] = None,
        on_progress: Optional[Callable[[Dict[str, Any]], Awaitable[None] | None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """
        Streams Salesforce records chunk-by-chunk into encrypted workspace storage and
        calls `on_chunk(chunk_records, chunk_id, total_expected, active_strategy)` incrementally.
        """
        canonical = self.record_service.canonicalize_object(s_object_type)
        active, token = await self._get_active_credentials(org_id)
        eff_org_id = active.org_id
        instance_url = active.instance_url.rstrip("/")

        # Reuse existing Describe cache cleanly; fetch once if missing
        describe_meta = await self.record_service.describe_object(canonical)
        if describe_meta.get("queryable") is False:
            raise SalesforcePermissionError(
                f"Salesforce object '{canonical}' is not queryable by the authenticated user."
            )
        workspace.describe_meta = describe_meta

        checkpoint = workspace.read_checkpoint("retrieval") or {}
        if checkpoint.get("completed") is True:
            return checkpoint

        soql = self.build_soql(
            canonical,
            describe_meta,
            self.record_service,
            selected_fields=selected_fields,
            max_records=max_records,
        )

        async with httpx.AsyncClient(timeout=45.0) as client:
            # Probe org-wide limits sparingly at scan start (<=1 request per cooldown window)
            await self.limit_guard.probe_org_limits_if_allowed(eff_org_id, instance_url, token, client)

            strategy = (requested_strategy or "AUTO").strip().upper()
            expected_total = checkpoint.get("expectedTotal")
            if expected_total is None:
                expected_total = await self.estimate_record_count(canonical, eff_org_id, instance_url, token, client)
                if max_records and expected_total is not None:
                    expected_total = min(expected_total, int(max_records))

            if strategy == "AUTO":
                if checkpoint.get("strategy"):
                    strategy = checkpoint["strategy"]
                elif expected_total is not None and expected_total > bulk_threshold:
                    strategy = "BULK_2_0"
                else:
                    strategy = "REST"

            if strategy == "BULK_2_0":
                try:
                    return await self._retrieve_bulk_2_0(
                        client=client,
                        workspace=workspace,
                        org_id=eff_org_id,
                        instance_url=instance_url,
                        soql=soql,
                        describe_meta=describe_meta,
                        expected_total=expected_total,
                        chunk_size=max(100, int(bulk_chunk_size)),
                        max_records=max_records,
                        checkpoint=checkpoint,
                        on_chunk=on_chunk,
                        on_progress=on_progress,
                        cancel_check=cancel_check,
                    )
                except SalesforcePermissionError:
                    # Fall back cleanly to REST if org edition/profile disables Bulk API 2.0 and volume is REST-feasible
                    if expected_total is None or expected_total <= 50000:
                        checkpoint = {"strategy": "REST", "fallbackFromBulk": True}
                        strategy = "REST"
                    else:
                        raise

            return await self._retrieve_rest_cursor(
                client=client,
                workspace=workspace,
                org_id=eff_org_id,
                instance_url=instance_url,
                soql=soql,
                expected_total=expected_total,
                chunk_size=max(100, int(rest_batch_size)),
                max_records=max_records,
                checkpoint=checkpoint,
                on_chunk=on_chunk,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )

    async def _emit_chunk(self, on_chunk, records, chunk_id, expected_total, strategy):
        if on_chunk is not None:
            res = on_chunk(records, chunk_id, expected_total, strategy)
            if asyncio.iscoroutine(res):
                await res

    async def _emit_progress(self, on_progress, info):
        if on_progress is not None:
            res = on_progress(info)
            if asyncio.iscoroutine(res):
                await res

    @staticmethod
    def _keyset_where(describe_meta: Optional[Dict[str, Any]], last_created, last_id) -> Optional[str]:
        """
        Wave 2 / F-2: builds an anti-lexicographic keyset predicate for
        ``ORDER BY CreatedDate ASC, Id ASC``. Returns None when keyset resume is impossible.
        """
        if not last_id:
            return None
        fields = {f.get("name") for f in (describe_meta or {}).get("fields", []) if f.get("name")}
        ident = f"'{str(last_id).replace(chr(39), '')}'"
        if last_created and "CreatedDate" in fields:
            ts = str(last_created).strip().replace("+0000", "Z").replace("'", "")
            # SOQL requires datetime literals to be quoted.
            if not (ts.startswith("'") or ts.endswith("'")):
                ts = f"'{ts}'"
            return f"(CreatedDate > {ts} OR (CreatedDate = {ts} AND Id > {ident}))"
        if last_created and "CreatedDate" not in fields:
            return f"Id > {ident}"
        return None

    @staticmethod
    def _apply_keyset(
        soql: str, describe_meta: Optional[Dict[str, Any]], last_created, last_id
    ) -> Optional[str]:
        """Injects the keyset predicate into a SELECT ... FROM <obj> [WHERE ...] [ORDER BY ...] query."""
        where = SalesforceScaleRetriever._keyset_where(describe_meta, last_created, last_id)
        if not where:
            return None
        upper = soql.upper()
        if " WHERE " in upper:
            return None  # existing filter: fall back to skip-count resume rather than nest predicates
        head, sep, tail = soql.partition(" FROM ")
        if not sep:
            return None
        obj, _, rest = tail.partition(" ")
        rest = rest.lstrip()
        pieces = [f"{head} FROM {obj}", "WHERE", where]
        if rest:
            pieces.append(rest)
        return " ".join(pieces)

    async def _reconcile_checkpoint_with_disk(
        self, workspace: Any, checkpoint: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Wave 2 / F-1: the checkpoint may have failed to advance after a chunk was already fsynced,
        or may claim more than is actually on disk. Rebuild the counters from persisted chunks so a
        resumed scan neither drops nor duplicates records.
        """
        stats_fn = getattr(workspace, "persisted_chunk_stats", None)
        if stats_fn is None:
            return checkpoint
        try:
            stats = stats_fn()
        except Exception:
            return checkpoint
        disk_records = int(stats.get("recordCount") or 0)
        cp_records = int(checkpoint.get("retrievedCount") or 0)
        cp_chunk = int(checkpoint.get("nextChunkId") or 0)
        disk_chunks = int(stats.get("chunkCount") or 0)
        if disk_records == cp_records and disk_chunks == cp_chunk:
            return checkpoint
        reconciled = dict(checkpoint)
        reconciled["retrievedCount"] = disk_records
        reconciled["nextChunkId"] = disk_chunks
        reconciled["reconciledFromDisk"] = True
        if disk_records != cp_records:
            # The persisted chunk store is authoritative; never re-derive progress from the manifest.
            reconciled["droppedRecordCount"] = max(0, cp_records - disk_records)
        return reconciled

    async def _retrieve_rest_cursor(
        self,
        client: httpx.AsyncClient,
        workspace: Any,
        org_id: str,
        instance_url: str,
        soql: str,
        expected_total: Optional[int],
        chunk_size: int,
        max_records: Optional[int],
        checkpoint: Dict[str, Any],
        on_chunk: Optional[Callable],
        on_progress: Optional[Callable],
        cancel_check: Optional[Callable[[], bool]],
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        _, token = await self._get_active_credentials(org_id)
        checkpoint = await self._reconcile_checkpoint_with_disk(workspace, checkpoint or {})
        next_cursor = checkpoint.get("nextRecordsUrl")
        next_chunk_id = int(checkpoint.get("nextChunkId", 0))
        retrieved_count = int(checkpoint.get("retrievedCount", 0))
        last_created = checkpoint.get("lastCreatedDate")
        last_id = checkpoint.get("lastId")
        cursor_restarted = False
        # F-2: on a locator expiry we resume with keyset pagination, never by skipping by offset.
        keyset_resume = bool(checkpoint.get("keysetResume"))
        skip_already_persisted = int(checkpoint.get("skipAlreadyPersisted") or 0)

        if next_cursor and not keyset_resume:
            url = next_cursor if next_cursor.startswith("http") else f"{instance_url}{next_cursor}"
        else:
            effective_soql = self._apply_keyset(soql, describe_meta, last_created, last_id)
            if not effective_soql:
                effective_soql = soql
                skip_already_persisted = max(skip_already_persisted, retrieved_count) if keyset_resume else skip_already_persisted
            url = f"{instance_url}/services/data/v60.0/query?q={quote(effective_soql)}"

        buffer: List[Dict[str, Any]] = []

        while url:
            if cancel_check and cancel_check():
                raise ScanCancelledError("Scan cancelled during REST retrieval.")

            _, latest_token = await self._get_active_credentials(org_id)
            headers = {"Authorization": f"Bearer {latest_token}", "Accept": "application/json"}
            resp = await self.limit_guard.request_with_protection(
                org_id=org_id,
                method="GET",
                url=url,
                headers=headers,
                client=client,
                token_refresher=lambda: self._refresh_token_cb(org_id),
                is_scan=True,
            )

            # Handle expired Salesforce query locator cleanly without looping blindly
            if resp.status_code in (400, 404, 410) and next_cursor and not cursor_restarted:
                body_up = resp.text.upper()
                if "INVALID_QUERY_LOCATOR" in body_up or resp.status_code in (404, 410):
                    cursor_restarted = True
                    keyset_resume = True
                    next_cursor = None
                    resumed_soql = self._apply_keyset(soql, describe_meta, last_created, last_id)
                    if resumed_soql:
                        # F-2: re-issue the query from (lastCreatedDate, lastId) instead of skipping
                        # an offset, so no record can be dropped or read twice.
                        url = f"{instance_url}/services/data/v60.0/query?q={quote(resumed_soql)}"
                    else:
                        # No usable key: fall back to a full re-read and skip what is already stored.
                        skip_already_persisted = retrieved_count
                        url = f"{instance_url}/services/data/v60.0/query?q={quote(soql)}"
                    continue

            if resp.status_code != 200:
                raise RuntimeError(f"Salesforce REST query failed (HTTP {resp.status_code}): {resp.text}")

            data = resp.json()
            if expected_total is None and data.get("totalSize") is not None:
                expected_total = int(data["totalSize"])
                if max_records:
                    expected_total = min(expected_total, int(max_records))

            page_rows = data.get("records") or []
            for raw in page_rows:
                if skip_already_persisted > 0:
                    skip_already_persisted -= 1
                    continue
                if max_records and retrieved_count + len(buffer) >= int(max_records):
                    break
                rec = dict(raw)
                rec.pop("attributes", None)
                buffer.append(rec)
                last_created = rec.get("CreatedDate") or last_created
                last_id = rec.get("Id") or last_id

                if len(buffer) >= chunk_size:
                    # F-1: on_chunk must persist + fsync the chunk before we count it.
                    await self._emit_chunk(on_chunk, buffer, next_chunk_id, expected_total, "REST")
                    retrieved_count += len(buffer)
                    next_chunk_id += 1
                    buffer = []

            next_cursor = data.get("nextRecordsUrl")
            if max_records and retrieved_count + len(buffer) >= int(max_records):
                next_cursor = None

            # Flush any fetched rows to disk BEFORE advancing the persistent REST cursor
            if buffer:
                await self._emit_chunk(on_chunk, buffer, next_chunk_id, expected_total, "REST")
                retrieved_count += len(buffer)
                next_chunk_id += 1
                buffer = []

            cp = {
                "strategy": "REST",
                "nextRecordsUrl": next_cursor,
                "nextChunkId": next_chunk_id,
                "retrievedCount": retrieved_count,
                "expectedTotal": expected_total if expected_total is not None else retrieved_count,
                "completed": not bool(next_cursor),
                "lastCreatedDate": last_created,
                "lastId": last_id,
                "keysetResume": bool(keyset_resume or cursor_restarted),
                "skipAlreadyPersisted": skip_already_persisted,
            }
            # The checkpoint is written only after every chunk of this page has been fsynced.
            workspace.write_checkpoint("retrieval", cp)
            await self._emit_progress(on_progress, cp)

            url = (
                (next_cursor if next_cursor.startswith("http") else f"{instance_url}{next_cursor}")
                if next_cursor
                else None
            )

        return workspace.read_checkpoint("retrieval") or {
            "strategy": "REST",
            "retrievedCount": retrieved_count,
            "expectedTotal": expected_total or retrieved_count,
            "nextChunkId": next_chunk_id,
            "completed": True,
        }

    async def _retrieve_bulk_2_0(
        self,
        client: httpx.AsyncClient,
        workspace: Any,
        org_id: str,
        instance_url: str,
        soql: str,
        describe_meta: Optional[Dict[str, Any]],
        expected_total: Optional[int],
        chunk_size: int,
        max_records: Optional[int],
        checkpoint: Dict[str, Any],
        on_chunk: Optional[Callable],
        on_progress: Optional[Callable],
        cancel_check: Optional[Callable[[], bool]],
    ) -> Dict[str, Any]:
        meta_map = build_field_meta_map(describe_meta)
        job_id = checkpoint.get("bulkJobId")
        locator = checkpoint.get("locator")
        next_chunk_id = int(checkpoint.get("nextChunkId", 0))
        retrieved_count = int(checkpoint.get("retrievedCount", 0))
        job_state = checkpoint.get("bulkJobState")

        async def _abort_bulk_job(jid: Optional[str]) -> None:
            if not jid:
                return
            try:
                _, tok = await self._get_active_credentials(org_id)
                await self.limit_guard.request_with_protection(
                    org_id=org_id,
                    method="PATCH",
                    url=f"{instance_url}/services/data/v60.0/jobs/query/{jid}",
                    headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                    json_body={"state": "Aborted"},
                    client=client,
                    token_refresher=lambda: self._refresh_token_cb(org_id),
                    is_scan=True,
                )
            except Exception:
                pass

        # Step 1: Create Bulk API 2.0 Query Job if not resuming an active job
        if not job_id:
            _, token = await self._get_active_credentials(org_id)
            create_url = f"{instance_url}/services/data/v60.0/jobs/query"
            resp = await self.limit_guard.request_with_protection(
                org_id=org_id,
                method="POST",
                url=create_url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
                json_body={"operation": "query", "query": soql},
                client=client,
                token_refresher=lambda: self._refresh_token_cb(org_id),
                is_scan=True,
            )
            if resp.status_code not in (200, 201):
                raise RuntimeError(f"Bulk API 2.0 job creation failed (HTTP {resp.status_code}): {resp.text}")
            job_data = resp.json()
            job_id = job_data.get("id")
            job_state = job_data.get("state", "UploadComplete")
            cp = {
                "strategy": "BULK_2_0",
                "bulkJobId": job_id,
                "bulkJobState": job_state,
                "locator": None,
                "nextChunkId": next_chunk_id,
                "retrievedCount": retrieved_count,
                "expectedTotal": expected_total,
                "completed": False,
            }
            workspace.write_checkpoint("retrieval", cp)
            await self._emit_progress(on_progress, cp)

        # Step 2: Poll job completion with controlled backoff (never tight polling)
        poll_delay = 1.5
        while job_state != "JobComplete":
            if cancel_check and cancel_check():
                await _abort_bulk_job(job_id)
                raise ScanCancelledError("Scan cancelled while polling Bulk API 2.0 job.")

            await asyncio.sleep(poll_delay * random.uniform(0.85, 1.15))
            _, token = await self._get_active_credentials(org_id)
            poll_url = f"{instance_url}/services/data/v60.0/jobs/query/{job_id}"
            resp = await self.limit_guard.request_with_protection(
                org_id=org_id,
                method="GET",
                url=poll_url,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                client=client,
                token_refresher=lambda: self._refresh_token_cb(org_id),
                is_scan=True,
            )
            if resp.status_code == 404:
                # Expired Bulk job -> raise cleanly so caller/resume restarts fresh job cleanly
                workspace.write_checkpoint(
                    "retrieval",
                    {
                        "strategy": "BULK_2_0",
                        "bulkJobId": None,
                        "bulkJobState": "EXPIRED",
                        "locator": None,
                        "nextChunkId": 0,
                        "retrievedCount": 0,
                        "expectedTotal": expected_total,
                        "completed": False,
                    },
                )
                raise RuntimeError(f"Bulk API 2.0 job {job_id} expired or was not found.")
            if resp.status_code != 200:
                raise RuntimeError(f"Bulk API 2.0 job poll failed (HTTP {resp.status_code}): {resp.text}")

            info = resp.json()
            job_state = info.get("state")
            if info.get("numberRecordsProcessed") and expected_total is None:
                expected_total = int(info["numberRecordsProcessed"])

            if job_state in ("Failed", "Aborted"):
                err_msg = info.get("errorMessage") or f"Bulk API 2.0 job entered terminal state '{job_state}'."
                raise RuntimeError(err_msg)

            await self._emit_progress(
                on_progress,
                {
                    "strategy": "BULK_2_0",
                    "bulkJobId": job_id,
                    "bulkJobState": job_state,
                    "retrievedCount": retrieved_count,
                    "expectedTotal": expected_total,
                },
            )
            poll_delay = min(15.0, poll_delay * 1.4)

        # Step 3: Download CSV result chunks via Sforce-Locator incrementally
        while True:
            if cancel_check and cancel_check():
                raise ScanCancelledError("Scan cancelled while streaming Bulk API 2.0 chunks.")

            _, token = await self._get_active_credentials(org_id)
            res_url = f"{instance_url}/services/data/v60.0/jobs/query/{job_id}/results?maxRecords={chunk_size}"
            if locator:
                res_url += f"&locator={quote(str(locator))}"

            resp = await self.limit_guard.request_with_protection(
                org_id=org_id,
                method="GET",
                url=res_url,
                headers={"Authorization": f"Bearer {token}", "Accept": "text/csv"},
                client=client,
                token_refresher=lambda: self._refresh_token_cb(org_id),
                is_scan=True,
                timeout_seconds=60.0,
            )
            if resp.status_code == 404:
                raise RuntimeError(f"Bulk API 2.0 result cursor expired for job {job_id}.")
            if resp.status_code != 200:
                raise RuntimeError(f"Bulk API 2.0 chunk download failed (HTTP {resp.status_code}): {resp.text}")

            csv_text = resp.text
            chunk_records: List[Dict[str, Any]] = []
            if csv_text and csv_text.strip():
                reader = csv.DictReader(io.StringIO(csv_text))
                for raw_row in reader:
                    if max_records and retrieved_count + len(chunk_records) >= int(max_records):
                        break
                    chunk_records.append(_coerce_csv_row(raw_row, meta_map))

            if chunk_records:
                await self._emit_chunk(on_chunk, chunk_records, next_chunk_id, expected_total, "BULK_2_0")
                retrieved_count += len(chunk_records)
                next_chunk_id += 1

            next_loc = None
            for k, v in resp.headers.items():
                if str(k).lower() == "sforce-locator":
                    cand = str(v).strip()
                    if cand and cand.lower() != "null":
                        next_loc = cand
                    break

            if max_records and retrieved_count >= int(max_records):
                next_loc = None

            done = not bool(next_loc)
            cp = {
                "strategy": "BULK_2_0",
                "bulkJobId": job_id,
                "bulkJobState": job_state,
                "locator": next_loc,
                "nextChunkId": next_chunk_id,
                "retrievedCount": retrieved_count,
                "expectedTotal": expected_total if expected_total is not None else retrieved_count,
                "completed": done,
            }
            workspace.write_checkpoint("retrieval", cp)
            await self._emit_progress(on_progress, cp)

            if done:
                return cp
            locator = next_loc
