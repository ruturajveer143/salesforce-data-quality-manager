import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote
import httpx
from app.matching.field_eligibility import (
    build_field_meta_map,
    is_survivorship_eligible_field,
    is_system_or_technical_field,
    lookup_field_meta,
)
from app.core.config import settings
from app.salesforce.domain_util import validate_sf_id, validate_sobject_name
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.token_storage import oauth_token_storage


STANDARD_OBJECT_FIELDS = {
    "Account": [
        "Id", "Name", "Type", "ParentId", "Phone", "Website", "Industry",
        "AnnualRevenue", "NumberOfEmployees", "Rating", "Description",
        "BillingStreet", "BillingCity", "BillingState", "BillingPostalCode", "BillingCountry",
        "ShippingStreet", "ShippingCity", "ShippingState", "ShippingPostalCode", "ShippingCountry",
        "CreatedDate", "LastModifiedDate",
    ],
    "Contact": [
        "Id", "Salutation", "FirstName", "LastName", "Name", "AccountId", "ReportsToId",
        "Title", "Department", "Email", "Phone", "MobilePhone", "HomePhone", "OtherPhone",
        "MailingStreet", "MailingCity", "MailingState", "MailingPostalCode", "MailingCountry",
        "Description", "CreatedDate", "LastModifiedDate",
    ],
    "Lead": [
        "Id", "FirstName", "LastName", "Name", "Company", "Title", "Status", "LeadSource",
        "Email", "Phone", "MobilePhone", "Website", "Industry", "AnnualRevenue",
        "NumberOfEmployees", "Rating", "Street", "City", "State", "PostalCode", "Country",
        "Description", "CreatedDate", "LastModifiedDate",
    ],
}

CORE_STANDARD_PRIORITY = [
    "Account", "Contact", "Lead", "Opportunity", "Case", "Campaign", "Individual"
]

AUXILIARY_UNSUPPORTED_SUFFIXES = (
    "History", "Share", "Feed", "Tag", "ChangeEvent", "__History",
    "__Share", "__Feed", "__Tag", "__ChangeEvent", "__e", "__b", "__x", "__mdt",
)

SCALAR_QUERYABLE_TYPES = {
    "string", "email", "phone", "url", "picklist", "textarea",
    "int", "double", "currency", "date", "datetime", "boolean", "percent",
}


def _classify_namespace(name: str, is_custom: bool) -> Optional[str]:
    if "__" not in name:
        return None
    parts = name.split("__")
    # Managed package objects typically have <ns>__<Object>__c or <ns>__<Object>__mdt
    if len(parts) >= 3 and parts[0]:
        return parts[0]
    if is_custom and len(parts) == 2 and parts[1] not in ("c", "mdt", "e", "b", "x", "kav"):
        return parts[0]
    return None


NATIVE_MERGE_OBJECTS = frozenset({"Account", "Contact", "Lead"})

# Person accounts inherit a distinct data model behind the Account/Contact split: consolidating
# them requires a migration plan, so they are never silently opt-in eligible.
INDIVIDUAL_CONSOLIDATION_REFUSED = frozenset({"individual"})


def is_custom_consolidation_opted_in(obj_name: str, allowlist: Optional[frozenset] = None) -> bool:
    """
    Non-native consolidation is only permitted for:
      * custom objects (``*__c``) - the product's documented custom-object merge path, or
      * standard objects explicitly opted in via DQM_CUSTOM_CONSOLIDATION_OBJECTS.

    Standard objects without a native merge (Opportunity, Case, Campaign, Contract, ...) are
    never silently consolidated: deleting their duplicates would cascade-delete master-detail
    children (Finding B-1).
    """
    clean = (obj_name or "").strip()
    if not clean:
        return False
    if clean.lower() in INDIVIDUAL_CONSOLIDATION_REFUSED:
        return False
    if clean in NATIVE_MERGE_OBJECTS:
        return True
    if clean.lower().endswith("__c"):
        return True
    tokens = allowlist if allowlist is not None else settings.custom_consolidation_allowlist
    return clean.lower() in (tokens or frozenset())


def evaluate_object_capabilities(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Derives clear query/duplicate/merge capability flags from Salesforce Global Describe metadata."""
    name = str(raw.get("name") or "").strip()
    label = str(raw.get("label") or name).strip()
    custom = bool(raw.get("custom", False))
    namespace_prefix = raw.get("namespacePrefix") or _classify_namespace(name, custom)

    queryable = bool(raw.get("queryable", False))
    retrieveable = bool(raw.get("retrieveable", queryable))
    createable = bool(raw.get("createable", False))
    updateable = bool(raw.get("updateable", False))
    deletable = bool(raw.get("deletable", False))
    sf_mergeable = bool(raw.get("mergeable", False))
    deprecated = bool(raw.get("deprecatedAndHidden", False))

    if namespace_prefix:
        obj_type = f"Managed ({namespace_prefix})"
    elif custom:
        obj_type = "Custom"
    else:
        obj_type = "Standard"

    is_aux = any(name.endswith(sfx) for sfx in AUXILIARY_UNSUPPORTED_SUFFIXES)

    unsupported_reasons: List[str] = []
    if deprecated:
        unsupported_reasons.append("Deprecated or hidden Salesforce object")
    if not queryable:
        if name.endswith("__e"):
            unsupported_reasons.append("Platform Event objects are non-queryable via SOQL")
        else:
            unsupported_reasons.append("Object is not queryable by the authenticated user")
    elif not retrieveable:
        unsupported_reasons.append("Object records cannot be retrieved by current user permissions")

    if queryable and name.endswith("__mdt"):
        unsupported_reasons.append("Custom Metadata Types are read-only metadata configuration records")
    elif queryable and is_aux:
        unsupported_reasons.append("System history/share/feed/event object is not eligible for deduplication or merge")

    dup_supported = queryable and retrieveable and not deprecated and not is_aux

    native_merge = bool(sf_mergeable and name in NATIVE_MERGE_OBJECTS and updateable and deletable)
    if not dup_supported:
        merge_supported = False
        merge_strategy = "UNSUPPORTED"
    elif native_merge:
        merge_supported = True
        merge_strategy = "NATIVE_SOAP"
    elif updateable and deletable and is_custom_consolidation_opted_in(name):
        merge_supported = True
        merge_strategy = "CUSTOM_CONSOLIDATION"
    elif updateable and deletable:
        merge_supported = False
        merge_strategy = "UNSUPPORTED"
        unsupported_reasons.append(
            f"{name} has no native Salesforce merge. Custom consolidation must be explicitly "
            "opted in via DQM_CUSTOM_CONSOLIDATION_OBJECTS because deleting losing records can "
            "cascade-delete related child records."
        )
    else:
        merge_supported = False
        merge_strategy = "UNSUPPORTED"
        missing_perms = []
        if not updateable:
            missing_perms.append("not updateable")
        if not deletable:
            missing_perms.append("not deletable")
        unsupported_reasons.append(
            f"Merge disabled due to object capabilities/permissions ({', '.join(missing_perms)})"
        )

    if sf_mergeable and not native_merge and merge_strategy == "CUSTOM_CONSOLIDATION":
        merge_strategy = "CUSTOM_CONSOLIDATION"

    return {
        "name": name,
        "label": label,
        "labelPlural": raw.get("labelPlural") or label,
        "keyPrefix": raw.get("keyPrefix"),
        "custom": custom,
        "managed": bool(namespace_prefix),
        "namespacePrefix": namespace_prefix,
        "type": obj_type,
        "queryable": queryable,
        "retrieveable": retrieveable,
        "createable": createable,
        "updateable": updateable,
        "deletable": deletable,
        "mergeable": sf_mergeable,
        "nativeMergeSupported": native_merge,
        "duplicateDetectionSupported": dup_supported,
        "mergeSupported": merge_supported,
        "mergeStrategy": merge_strategy,
        "unsupportedReason": "; ".join(unsupported_reasons) if unsupported_reasons else None,
    }


class SalesforceLiveRecordService:
    def __init__(self, oauth_service=None, token_storage=None):
        self.oauth_service = oauth_service or salesforce_oauth_service
        self.token_storage = token_storage or oauth_token_storage
        self.global_describe_cache: Dict[str, List[Dict[str, Any]]] = {}
        self.global_describe_timestamp: Dict[str, float] = {}
        self.describe_cache: Dict[str, Dict] = {}
        self.live_record_cache: Dict[str, List[Dict[str, Any]]] = {}
        self.live_cache_timestamp: Dict[str, float] = {}
        self.lookup_name_cache: Dict[str, str] = {}
        self._cache_invalidation_hooks: List[Any] = []

    def canonicalize_object(self, s_object_type: Optional[str]) -> str:
        if not s_object_type:
            return "Account"
        t = s_object_type.strip()
        tl = t.lower()
        if tl == "account":
            return "Account"
        elif tl == "contact":
            return "Contact"
        elif tl == "lead":
            return "Lead"
        return t

    def _current_org_id(self, org_id: Optional[str] = None) -> str:
        if org_id:
            return org_id.strip()
        active = self.token_storage.get_active_authorization()
        return active.org_id if (active and active.org_id) else "DISCONNECTED"

    def _cache_key(self, s_object_type: str, org_id: Optional[str] = None) -> str:
        canonical = self.canonicalize_object(s_object_type)
        oid = self._current_org_id(org_id)
        return f"{oid}:{canonical}"

    def get_cached_records(self, s_object_type: str, org_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.live_record_cache.get(self._cache_key(s_object_type, org_id), [])

    def set_cached_records(self, s_object_type: str, records: List[Dict[str, Any]], org_id: Optional[str] = None) -> None:
        key = self._cache_key(s_object_type, org_id)
        self.live_record_cache[key] = records
        self.live_cache_timestamp[key] = time.time()

    def register_cache_invalidation_hook(self, hook) -> None:
        if hook not in self._cache_invalidation_hooks:
            self._cache_invalidation_hooks.append(hook)

    def clear_cache(self, s_object_type: Optional[str] = None, org_id: Optional[str] = None) -> None:
        canonical = self.canonicalize_object(s_object_type) if s_object_type else None
        oid = self._current_org_id(org_id) if (org_id or canonical) else None
        if canonical and oid:
            key = f"{oid}:{canonical}"
            self.live_record_cache.pop(key, None)
            self.live_cache_timestamp.pop(key, None)
            self.describe_cache.pop(key, None)
            hook_arg = key
        elif org_id:
            prefix = f"{org_id}:"
            for store in (
                self.live_record_cache,
                self.live_cache_timestamp,
                self.describe_cache,
                self.lookup_name_cache,
            ):
                for k in [k for k in list(store.keys()) if k.startswith(prefix)]:
                    store.pop(k, None)
            self.global_describe_cache.pop(org_id, None)
            self.global_describe_timestamp.pop(org_id, None)
            hook_arg = prefix
        else:
            self.live_record_cache.clear()
            self.live_cache_timestamp.clear()
            self.describe_cache.clear()
            self.lookup_name_cache.clear()
            self.global_describe_cache.clear()
            self.global_describe_timestamp.clear()
            hook_arg = None
        for hook in self._cache_invalidation_hooks:
            try:
                hook(hook_arg)
            except Exception:
                pass

    def _build_offline_or_mock_objects(self, active) -> List[Dict[str, Any]]:
        raw_items = [
            {"name": "Account", "label": "Account", "labelPlural": "Accounts", "keyPrefix": "001", "custom": False, "queryable": True, "retrieveable": True, "createable": True, "updateable": True, "deletable": True, "mergeable": True},
            {"name": "Contact", "label": "Contact", "labelPlural": "Contacts", "keyPrefix": "003", "custom": False, "queryable": True, "retrieveable": True, "createable": True, "updateable": True, "deletable": True, "mergeable": True},
            {"name": "Lead", "label": "Lead", "labelPlural": "Leads", "keyPrefix": "00Q", "custom": False, "queryable": True, "retrieveable": True, "createable": True, "updateable": True, "deletable": True, "mergeable": True},
        ]
        if active and active.is_mock:
            if "SANDBOX" in (active.environment or "").upper():
                raw_items.append({"name": "Sandbox_Review__c", "label": "Sandbox Review", "labelPlural": "Sandbox Reviews", "keyPrefix": "a09", "custom": True, "queryable": True, "retrieveable": True, "createable": True, "updateable": True, "deletable": True, "mergeable": False})
            else:
                raw_items.append({"name": "Partner_Region__c", "label": "Partner Region", "labelPlural": "Partner Regions", "keyPrefix": "a08", "custom": True, "queryable": True, "retrieveable": True, "createable": True, "updateable": True, "deletable": True, "mergeable": False})
        return [evaluate_object_capabilities(item) for item in raw_items]

    async def list_global_objects(
        self,
        query: Optional[str] = None,
        refresh: bool = False,
        include_unsupported: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Dynamically discovers Salesforce objects via Global Describe (/sobjects/) scoped strictly to the active org ID.
        """
        active = self.token_storage.get_active_authorization()
        org_id = self._current_org_id(active.org_id if active else None)

        catalog: List[Dict[str, Any]]
        now = time.time()
        cached_ts = self.global_describe_timestamp.get(org_id, 0.0)

        if not refresh and org_id in self.global_describe_cache and (now - cached_ts < 300):
            catalog = self.global_describe_cache[org_id]
        elif active and active.is_mock:
            catalog = self._build_offline_or_mock_objects(active)
            self.global_describe_cache[org_id] = catalog
            self.global_describe_timestamp[org_id] = now
        else:
            token = await self.oauth_service.ensure_valid_access_token() if active else None
            if not token or not active:
                catalog = self._build_offline_or_mock_objects(active)
            else:
                url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/sobjects/"
                headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
                async with httpx.AsyncClient(timeout=30.0) as client:
                    resp = await client.get(url, headers=headers)
                    try:
                        from app.scanning.api_limit_guard import api_limit_guard
                        api_limit_guard.record_headers(org_id, resp.headers, is_scan=False)
                    except Exception:
                        pass
                    if resp.status_code != 200:
                        raise RuntimeError(f"Salesforce global describe failed (HTTP {resp.status_code}): {resp.text}")
                    raw_sobjects = resp.json().get("sobjects", [])
                catalog = [evaluate_object_capabilities(s) for s in raw_sobjects if s.get("name")]
                self.global_describe_cache[org_id] = catalog
                self.global_describe_timestamp[org_id] = time.time()

        # Filter out pure History/Share/Feed/ChangeEvent noise unless explicitly searched
        q_clean = (query or "").strip().lower()
        filtered: List[Dict[str, Any]] = []
        for obj in catalog:
            name = obj["name"]
            label = (obj.get("label") or "").lower()
            nl = name.lower()
            if not include_unsupported and not obj.get("queryable"):
                continue
            if q_clean:
                if q_clean not in nl and q_clean not in label:
                    continue
            else:
                is_noise = any(
                    name.endswith(sfx) for sfx in ("History", "Share", "Feed", "ChangeEvent", "Tag")
                )
                if is_noise:
                    continue
                if not obj.get("queryable") and not (obj.get("custom") or obj.get("managed")):
                    continue
            item = dict(obj)
            cached_recs = self.get_cached_records(name, org_id=org_id)
            item["recordCount"] = len(cached_recs) if cached_recs else 0
            item["orgId"] = org_id
            filtered.append(item)

        def _sort_key(o: Dict[str, Any]):
            name = o["name"]
            nl = name.lower()
            exact = 0 if q_clean and (nl == q_clean or (o.get("label") or "").lower() == q_clean) else 1
            starts = 0 if q_clean and (nl.startswith(q_clean) or (o.get("label") or "").lower().startswith(q_clean)) else 1
            core_rank = CORE_STANDARD_PRIORITY.index(name) if name in CORE_STANDARD_PRIORITY else 999
            tier = 0 if core_rank < 999 else (1 if (o.get("custom") and o.get("queryable")) else (2 if o.get("duplicateDetectionSupported") else 3))
            return (exact, starts, tier, core_rank, name)

        filtered.sort(key=_sort_key)
        return filtered[:300]

    async def get_object_capabilities(self, s_object_type: str) -> Optional[Dict[str, Any]]:
        canonical = self.canonicalize_object(s_object_type)
        items = await self.list_global_objects(query=canonical, include_unsupported=True)
        for it in items:
            if it["name"].lower() == canonical.lower():
                return it
        return None

    async def describe_object(self, s_object_type: str) -> Dict:
        canonical = self.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else None
        cache_key = self._cache_key(canonical, org_id)
        if cache_key in self.describe_cache:
            return self.describe_cache[cache_key]

        if active and active.is_mock:
            mock_desc = self._offline_describe_fallback(canonical)
            self.describe_cache[cache_key] = mock_desc
            return mock_desc

        token = await self.oauth_service.ensure_valid_access_token() if active else None
        if not token or not active:
            return self._offline_describe_fallback(canonical)

        canonical = validate_sobject_name(canonical)
        url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/sobjects/{canonical}/describe"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            try:
                from app.scanning.api_limit_guard import api_limit_guard
                api_limit_guard.record_headers(active.org_id, resp.headers, is_scan=False)
            except Exception:
                pass
            if resp.status_code == 200:
                data = resp.json()
                self.describe_cache[cache_key] = data
                return data
            raise RuntimeError(f"Salesforce describe failed (HTTP {resp.status_code}): {resp.text}")

    def _offline_describe_fallback(self, canonical: str) -> Dict[str, Any]:
        return {
            "name": canonical,
            "label": canonical,
            "custom": canonical.endswith("__c"),
            "queryable": True,
            "updateable": True,
            "deletable": True,
            "mergeable": canonical in ("Account", "Contact", "Lead"),
            "childRelationships": [],
            "fields": [
                {"name": "Id", "label": "Record ID", "type": "id", "updateable": False, "createable": False, "autoNumber": False, "calculated": False},
                {"name": "Name", "label": "Name", "type": "string", "updateable": True, "createable": True, "autoNumber": False, "calculated": False},
                {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True, "autoNumber": False, "calculated": False},
                {"name": "Email", "label": "Email", "type": "email", "updateable": True, "createable": True, "autoNumber": False, "calculated": False},
                {"name": "Website", "label": "Website", "type": "url", "updateable": True, "createable": True, "autoNumber": False, "calculated": False},
                {"name": "BillingCity", "label": "Billing City", "type": "string", "updateable": True, "createable": True, "autoNumber": False, "calculated": False},
                {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False, "autoNumber": False, "calculated": False},
                {"name": "LastModifiedDate", "label": "Last Modified Date", "type": "datetime", "updateable": False, "createable": False, "autoNumber": False, "calculated": False},
            ],
        }

    def _select_soql_fields_from_describe(
        self,
        canonical: str,
        desc: Optional[Dict[str, Any]],
        selected_fields: Optional[List[str]] = None,
    ) -> List[str]:
        if not desc or not isinstance(desc.get("fields"), list):
            return list(STANDARD_OBJECT_FIELDS.get(canonical, ["Id", "Name", "CreatedDate", "LastModifiedDate"]))

        fields_meta = desc.get("fields", [])
        valid_names = {f["name"] for f in fields_meta if f.get("name")}
        valid_lower = {f["name"].lower(): f["name"] for f in fields_meta if f.get("name")}
        selected: List[str] = []

        def add_field(fname: str) -> None:
            if fname in valid_names and fname not in selected:
                selected.append(fname)

        if canonical in STANDARD_OBJECT_FIELDS:
            for f in STANDARD_OBJECT_FIELDS[canonical]:
                add_field(f)
            # Ensure any explicitly chosen fields are included in SOQL before generic cap
            for sf in selected_fields or []:
                exact = valid_lower.get(str(sf).strip().lower())
                if exact:
                    add_field(exact)
            # Also include custom business fields on standard objects (e.g. emails, phones, names, numbers, dates, lookups)
            for f in fields_meta:
                fn = f.get("name", "")
                ft = str(f.get("type") or "").lower()
                if f.get("custom") and (ft in SCALAR_QUERYABLE_TYPES or ft == "multipicklist" or (ft == "reference" and (f.get("updateable") or f.get("createable")))) and len(selected) < 85:
                    add_field(fn)
            return selected or ["Id"]

        # Dynamic selection for custom, managed-package, and non-CRM standard objects
        add_field("Id")
        add_field("Name")
        for sf in selected_fields or []:
            exact = valid_lower.get(str(sf).strip().lower())
            if exact:
                add_field(exact)
        # Prioritize custom business fields first so custom objects never lose __c fields
        for pass_custom in (True, False):
            for f in fields_meta:
                if len(selected) >= 85:
                    break
                if bool(f.get("custom")) != pass_custom:
                    continue
                fn = f.get("name", "")
                ft = str(f.get("type") or "").lower()
                if ft in ("email", "phone", "url", "string", "picklist", "multipicklist", "combobox", "textarea", "int", "double", "currency", "date", "boolean", "percent"):
                    add_field(fn)
                elif ft == "reference" and not is_system_or_technical_field(fn, f) and (f.get("updateable") or f.get("createable")):
                    add_field(fn)
        add_field("CreatedDate")
        add_field("LastModifiedDate")
        return selected or ["Id"]

    async def query_records(
        self,
        s_object_type: str,
        limit: int = 200,
        offset: Optional[int] = None,
        force_refresh: bool = False,
        selected_fields: Optional[List[str]] = None,
    ) -> Dict:
        canonical = self.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        cache_key = self._cache_key(canonical, active.org_id if active else None)

        now = time.time()
        cached_ts = self.live_cache_timestamp.get(cache_key, 0)
        cached_recs = self.live_record_cache.get(cache_key)
        cache_missing_selected = False
        if selected_fields and cached_recs:
            sample_keys = {k.lower() for r in cached_recs[:5] for k in r.keys()}
            req_lower = {str(s).strip().lower() for s in selected_fields if s}
            if req_lower and not req_lower.issubset(sample_keys):
                cache_missing_selected = True

        if not force_refresh and not cache_missing_selected and cache_key in self.live_record_cache and (now - cached_ts < 300):
            records = self.live_record_cache[cache_key]
            return {
                "sObjectType": canonical,
                "totalSize": len(records),
                "done": True,
                "records": records,
            }

        if active and active.is_mock:
            records = self.live_record_cache.get(cache_key, [])
            return {
                "sObjectType": canonical,
                "totalSize": len(records),
                "done": True,
                "records": records,
            }

        token = await self.oauth_service.ensure_valid_access_token() if active else None
        if not token or not active:
            records = self.live_record_cache.get(cache_key, [])
            return {
                "sObjectType": canonical,
                "totalSize": len(records),
                "done": True,
                "records": records,
            }

        desc = await self.describe_object(canonical)
        if desc.get("queryable") is False:
            raise PermissionError(f"Salesforce object '{canonical}' is not queryable by the authenticated user.")

        fields_to_select = self._select_soql_fields_from_describe(
            canonical, desc, selected_fields=selected_fields
        )
        valid_fields = {f["name"] for f in desc.get("fields", []) if f.get("name")}
        field_list_str = ", ".join(fields_to_select)

        order_clause = ""
        if not canonical.endswith("__mdt"):
            if "CreatedDate" in valid_fields:
                order_clause = " ORDER BY CreatedDate ASC"
            elif "Id" in valid_fields:
                order_clause = " ORDER BY Id ASC"

        safe_limit = max(1, min(int(limit or 200), 50000))
        soql = f"SELECT {field_list_str} FROM {validate_sobject_name(canonical)}{order_clause} LIMIT {safe_limit}"
        url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/query?q={quote(soql)}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            try:
                from app.scanning.api_limit_guard import api_limit_guard
                api_limit_guard.record_headers(active.org_id, resp.headers, is_scan=False)
            except Exception:
                pass
            if resp.status_code == 200:
                data = resp.json()
                raw_records = list(data.get("records", []))
                next_url = data.get("nextRecordsUrl")
                while next_url and len(raw_records) < limit:
                    cursor_url = next_url if str(next_url).startswith("http") else f"{active.instance_url.rstrip('/')}{next_url}"
                    c_resp = await client.get(cursor_url, headers=headers)
                    try:
                        from app.scanning.api_limit_guard import api_limit_guard
                        api_limit_guard.record_headers(active.org_id, c_resp.headers, is_scan=False)
                    except Exception:
                        pass
                    if c_resp.status_code != 200:
                        break
                    c_data = c_resp.json()
                    raw_records.extend(c_data.get("records", []))
                    next_url = c_data.get("nextRecordsUrl")

                clean_records = []
                for r in raw_records[:limit]:
                    rec_copy = dict(r)
                    rec_copy.pop("attributes", None)
                    clean_records.append(rec_copy)

                self.live_record_cache[cache_key] = clean_records
                self.live_cache_timestamp[cache_key] = time.time()

                return {
                    "sObjectType": canonical,
                    "totalSize": data.get("totalSize", len(clean_records)),
                    "done": not bool(next_url) and data.get("done", True),
                    "records": clean_records,
                }
            raise RuntimeError(f"Salesforce SOQL query failed (HTTP {resp.status_code}): {resp.text}")

    async def get_record(self, s_object_type: str, record_id: str, force_refresh: bool = False) -> Optional[Dict]:
        canonical = self.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        cache_key = self._cache_key(canonical, active.org_id if active else None)
        if not force_refresh and cache_key in self.live_record_cache:
            for r in self.live_record_cache[cache_key]:
                if r.get("Id") == record_id:
                    return r

        if active and active.is_mock:
            for r in self.live_record_cache.get(cache_key, []):
                if r.get("Id") == record_id:
                    return r
            return None

        token = await self.oauth_service.ensure_valid_access_token() if active else None
        if not token or not active:
            return None

        canonical = validate_sobject_name(canonical)
        record_id = validate_sf_id(record_id, "recordId")
        url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/sobjects/{canonical}/{record_id}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            try:
                from app.scanning.api_limit_guard import api_limit_guard
                api_limit_guard.record_headers(active.org_id, resp.headers, is_scan=False)
            except Exception:
                pass
            if resp.status_code == 200:
                rec = resp.json()
                rec.pop("attributes", None)
                return rec
        return None

    async def update_record(self, s_object_type: str, record_id: str, fields: Dict[str, Any]) -> bool:
        canonical = self.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        if active and active.is_mock:
            raise PermissionError("Cannot execute live Salesforce mutation against a mock org fixture")
        token = await self.oauth_service.ensure_valid_access_token() if active else None
        if not token or not active:
            raise RuntimeError("Salesforce is not connected")

        desc_meta = None
        try:
            desc_meta = await self.describe_object(canonical)
        except Exception:
            desc_meta = None
        meta_map = build_field_meta_map(desc_meta)

        patch_payload = {}
        for k, v in fields.items():
            fmeta = lookup_field_meta(k, meta_map)
            if is_survivorship_eligible_field(k, fmeta):
                patch_payload[k] = v

        if not patch_payload:
            return True

        canonical = validate_sobject_name(canonical)
        record_id = validate_sf_id(record_id, "recordId")
        url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/sobjects/{canonical}/{record_id}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        # Wave 2 / F-4: all writes go through the API limit guard.
        from app.scanning.api_limit_guard import api_limit_guard

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await api_limit_guard.request_with_protection(
                org_id=active.org_id,
                method="PATCH",
                url=url,
                headers=headers,
                json_body=patch_payload,
                client=client,
                token_refresher=lambda: self.oauth_service.ensure_valid_access_token(),
                is_scan=False,
            )
            if resp.status_code in (200, 204):
                self.clear_cache(canonical)
                return True
            raise RuntimeError(f"Salesforce PATCH update failed (HTTP {resp.status_code}): {resp.text}")

    async def update_records_bulk(
        self,
        s_object_type: str,
        updates: List[Dict[str, Any]],
        max_per_call: int = 200,
    ) -> Dict[str, Any]:
        """
        Wave 2 / F-4: batches cleanup updates through the sObject Collections composite endpoint
        (``PATCH /services/data/vXX.X/composite/sobjects``, <=200 records per call).

        Describe metadata is resolved once for the whole batch and every call is routed through the
        shared API limit guard.
        """
        from app.scanning.api_limit_guard import api_limit_guard

        canonical = self.canonicalize_object(s_object_type)
        if not updates:
            return {"updatedCount": 0, "failedCount": 0, "batches": 0, "results": []}

        active = self.token_storage.get_active_authorization()
        if not active:
            raise RuntimeError("Salesforce is not connected")
        if active.is_mock:
            raise PermissionError("Cannot execute live Salesforce mutation against a mock org fixture")
        token = await self.oauth_service.ensure_valid_access_token()
        if not token:
            raise RuntimeError("Salesforce is not connected")

        # Describe is fetched (and cached) ONCE for the whole batch, never per record.
        try:
            desc_meta = await self.describe_object(canonical)
        except Exception:
            desc_meta = None
        meta_map = build_field_meta_map(desc_meta)

        api_version = str(getattr(active, "verified_api_version", "") or "v60.0")
        if not api_version.startswith("v"):
            api_version = "v60.0"
        url = f"{active.instance_url.rstrip('/')}/services/data/{api_version}/composite/sobjects"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        sanitized: List[Dict[str, Any]] = []
        for item in updates:
            raw_id = str(item.get("Id") or item.get("recordId") or "").strip()
            if not raw_id:
                raise ValueError("recordId cannot be null or empty")
            try:
                rid = validate_sf_id(raw_id, "recordId")
            except ValueError:
                # Keep the caller's error contract: one bad id must not raise through the whole batch.
                rid = raw_id
            fields = item.get("fields") or {}
            patch_payload = {
                k: v for k, v in fields.items()
                if is_survivorship_eligible_field(k, lookup_field_meta(k, meta_map))
            }
            if not patch_payload:
                continue
            sanitized.append({"id": rid, "fields": patch_payload})

        safe_canonical = validate_sobject_name(canonical)
        size = max(1, min(200, int(max_per_call)))
        results: List[Dict[str, Any]] = []
        updated = 0
        failed = 0
        batches = 0
        sendable = list(sanitized)

        async with httpx.AsyncClient(timeout=60.0) as client:
            for start in range(0, len(sendable), size):
                # Refuse the write entirely (never partially) if the org is over the pause threshold.
                api_limit_guard.ensure_write_allowed(active.org_id, operation="UPDATE_RECORDS_BULK")
                batch = sendable[start:start + size]
                batches += 1
                body = {
                    "allOrNone": False,
                    "records": [
                        {"attributes": {"type": safe_canonical}, "id": rec["id"], **rec["fields"]}
                        for rec in batch
                    ],
                }
                resp = await api_limit_guard.request_with_protection(
                    org_id=active.org_id,
                    method="PATCH",
                    url=url,
                    headers=headers,
                    json_body=body,
                    client=client,
                    token_refresher=lambda: self.oauth_service.ensure_valid_access_token(),
                    is_scan=False,
                )
                if resp.status_code not in (200, 201):
                    raise RuntimeError(
                        f"Salesforce sObject Collections update failed (HTTP {resp.status_code}): {resp.text}"
                    )
                payload = resp.json() if resp.content else []
                if isinstance(payload, dict):
                    payload = [payload]
                for entry, rec in zip(payload, batch):
                    ok = bool(entry.get("success")) if isinstance(entry, dict) else False
                    if ok:
                        updated += 1
                    else:
                        failed += 1
                    results.append({
                        "Id": rec["id"],
                        "success": ok,
                        "errors": (entry or {}).get("errors") if isinstance(entry, dict) else None,
                    })

        if updated:
            self.clear_cache(canonical)
        return {
            "updatedCount": updated,
            "failedCount": failed,
            "batches": batches,
            "batchSize": size,
            "results": results,
            "endpoint": "composite/sobjects",
        }

    @staticmethod
    def _extract_record_display_label(rec: Dict[str, Any]) -> Optional[str]:
        for key in ("Name", "CaseNumber", "Subject", "Title", "DeveloperName", "Label"):
            val = rec.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
        fn = str(rec.get("FirstName") or "").strip()
        ln = str(rec.get("LastName") or "").strip()
        full = f"{fn} {ln}".strip()
        return full or None

    async def resolve_lookup_names(
        self,
        s_object_type: str,
        records: List[Dict[str, Any]],
        desc: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        """
        Resolves Salesforce reference/lookup field IDs on records to friendly display names
        using nested relationship payloads, local caches, or lightweight batched SOQL queries.
        """
        if not records:
            return {}
        canonical = self.canonicalize_object(s_object_type)
        active = self.token_storage.get_active_authorization()
        org_id = self._current_org_id(active.org_id if active else None)

        if desc is None:
            try:
                desc = await self.describe_object(canonical)
            except Exception:
                desc = {}

        resolved: Dict[str, str] = {}
        ref_targets: Dict[str, List[str]] = {}
        sf_id_re = re.compile(r"^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$")

        ref_fields = [
            f
            for f in (desc.get("fields", []) if isinstance(desc, dict) else [])
            if str(f.get("type") or "").lower() == "reference"
            and f.get("name")
            and not is_system_or_technical_field(f.get("name"), f)
        ]

        # Seed display names from records themselves (self-lookups or nested __r objects)
        org_prefix = f"{org_id}:"
        cached_id_index: Dict[str, str] = {}
        for ck, crec_list in self.live_record_cache.items():
            if not ck.startswith(org_prefix):
                continue
            for cr in crec_list or []:
                cid = cr.get("Id")
                lbl = self._extract_record_display_label(cr)
                if cid and lbl:
                    cached_id_index[str(cid)] = lbl
        for r in records:
            rid = r.get("Id") or r.get("id")
            lbl = self._extract_record_display_label(r)
            if rid and lbl:
                cached_id_index[str(rid)] = lbl

        unresolved_by_target: Dict[str, List[str]] = {}

        for f in ref_fields:
            fname = f.get("name")
            rel_name = f.get("relationshipName")
            targets = [t for t in (f.get("referenceTo") or []) if t]
            ref_targets[fname] = targets

            for rec in records:
                raw_id = rec.get(fname)
                if not raw_id or not isinstance(raw_id, str):
                    continue
                raw_id = raw_id.strip()
                if not raw_id:
                    continue

                if rel_name and isinstance(rec.get(rel_name), dict):
                    nested_lbl = self._extract_record_display_label(rec[rel_name])
                    if nested_lbl:
                        resolved[raw_id] = nested_lbl
                        self.lookup_name_cache[f"{org_id}:{raw_id}"] = nested_lbl
                        continue

                cache_key = f"{org_id}:{raw_id}"
                if cache_key in self.lookup_name_cache:
                    resolved[raw_id] = self.lookup_name_cache[cache_key]
                    continue

                if raw_id in cached_id_index:
                    resolved[raw_id] = cached_id_index[raw_id]
                    self.lookup_name_cache[cache_key] = cached_id_index[raw_id]
                    continue

                if sf_id_re.match(raw_id) and targets:
                    target_obj = targets[0]
                    if len(targets) > 1 and org_id in self.global_describe_cache:
                        prefix_3 = raw_id[:3]
                        matched_obj = next(
                            (
                                o.get("name")
                                for o in self.global_describe_cache[org_id]
                                if o.get("keyPrefix") == prefix_3 and o.get("name") in targets
                            ),
                            None,
                        )
                        if matched_obj:
                            target_obj = matched_obj
                    unresolved_by_target.setdefault(target_obj, [])
                    if raw_id not in unresolved_by_target[target_obj]:
                        unresolved_by_target[target_obj].append(raw_id)

        if not unresolved_by_target or (active and active.is_mock):
            return resolved

        token = await self.oauth_service.ensure_valid_access_token() if active else None
        if not token or not active:
            return resolved

        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            for target_obj, id_list in unresolved_by_target.items():
                if not re.fullmatch(r"[A-Za-z0-9_]+", target_obj):
                    continue
                name_field = "Name"
                try:
                    tdesc = await self.describe_object(target_obj)
                    for tf in tdesc.get("fields", []):
                        if tf.get("nameField") is True and tf.get("name"):
                            name_field = tf["name"]
                            break
                except Exception:
                    name_field = "CaseNumber" if target_obj == "Case" else ("Subject" if target_obj in ("Task", "Event") else "Name")

                for idx in range(0, len(id_list), 50):
                    chunk = [cid for cid in id_list[idx : idx + 50] if sf_id_re.match(cid)]
                    if not chunk:
                        continue
                    in_clause = ", ".join(f"'{cid}'" for cid in chunk)
                    soql = f"SELECT Id, {name_field} FROM {target_obj} WHERE Id IN ({in_clause})"
                    url = f"{active.instance_url.rstrip('/')}/services/data/v60.0/query?q={quote(soql)}"
                    try:
                        resp = await client.get(url, headers=headers)
                        if resp.status_code == 200:
                            for row in resp.json().get("records", []):
                                rid = row.get("Id")
                                lbl = row.get(name_field) or self._extract_record_display_label(row)
                                if rid and lbl:
                                    lbl_str = str(lbl).strip()
                                    resolved[rid] = lbl_str
                                    self.lookup_name_cache[f"{org_id}:{rid}"] = lbl_str
                    except Exception:
                        continue

        return resolved


salesforce_record_service = SalesforceLiveRecordService()
