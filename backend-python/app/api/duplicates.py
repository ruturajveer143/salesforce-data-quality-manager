from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from app.matching.blocking import BlockingConfig
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.field_eligibility import get_eligible_matching_fields_from_describe, normalize_selected_fields
from app.matching.matching_config import (
    get_matching_config,
    reset_matching_config,
    update_matching_config,
)
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.quality.rules import DataQualityEngine
from app.salesforce.record_service import evaluate_object_capabilities, salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage

router = APIRouter(tags=["Duplicates & Intelligence"])

# In-memory scan caches
SCAN_CLUSTERS_CACHE: Dict[str, List[Dict[str, Any]]] = {}
SCAN_ISSUES_CACHE: Dict[str, List[Dict[str, Any]]] = {}
SCAN_STATS_CACHE: Dict[str, Dict[str, Any]] = {}
SCAN_SELECTED_FIELDS_CACHE: Dict[str, List[str]] = {}


def _invalidate_scan_caches(key_or_prefix: Optional[str] = None) -> None:
    if key_or_prefix:
        if key_or_prefix.endswith(":"):
            for store in (SCAN_CLUSTERS_CACHE, SCAN_ISSUES_CACHE, SCAN_STATS_CACHE, SCAN_SELECTED_FIELDS_CACHE):
                for k in [k for k in list(store.keys()) if k.startswith(key_or_prefix)]:
                    store.pop(k, None)
        else:
            for store in (SCAN_CLUSTERS_CACHE, SCAN_ISSUES_CACHE, SCAN_STATS_CACHE, SCAN_SELECTED_FIELDS_CACHE):
                store.pop(key_or_prefix, None)
                # Also pop matching org-scoped entries ending with :canonical if plain canonical passed
                for k in [k for k in list(store.keys()) if k.endswith(f":{key_or_prefix}")]:
                    store.pop(k, None)
    else:
        SCAN_CLUSTERS_CACHE.clear()
        SCAN_ISSUES_CACHE.clear()
        SCAN_STATS_CACHE.clear()
        SCAN_SELECTED_FIELDS_CACHE.clear()


salesforce_record_service.register_cache_invalidation_hook(_invalidate_scan_caches)


async def _ensure_object_scanned(
    s_object_type: str,
    default_region: str = "US",
    force_refresh: bool = False,
    enforce_explicit_country_code: bool = False,
    blocking_config: Optional[BlockingConfig] = None,
    selected_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    canonical = salesforce_record_service.canonicalize_object(s_object_type)
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if (active and active.org_id) else "DISCONNECTED"
    cache_key = f"{org_id}:{canonical}"
    selected_norm = normalize_selected_fields(selected_fields) or []

    cache_matches_fields = (
        selected_fields is None
        or SCAN_SELECTED_FIELDS_CACHE.get(cache_key, []) == selected_norm
    )

    if (
        not force_refresh
        and cache_matches_fields
        and cache_key in SCAN_CLUSTERS_CACHE
        and cache_key in SCAN_ISSUES_CACHE
    ):
        return {
            "clusters": SCAN_CLUSTERS_CACHE[cache_key],
            "issues": SCAN_ISSUES_CACHE[cache_key],
            "records": salesforce_record_service.get_cached_records(canonical, org_id=org_id),
            "blockingStats": SCAN_STATS_CACHE.get(cache_key, {}),
            "selectedFieldsUsed": SCAN_SELECTED_FIELDS_CACHE.get(cache_key, []),
        }

    # Fetch object Describe metadata for field eligibility (never score system/auto-number/calculated fields)
    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(canonical)
    except Exception:
        describe_meta = None

    # Query records (ensure any user-selected fields are retrieved in SOQL)
    res = await salesforce_record_service.query_records(
        s_object_type=canonical,
        limit=200,
        force_refresh=force_refresh,
        selected_fields=selected_norm or None,
    )
    records = res.get("records", [])

    # Seed offline/mock sample fixture records ONLY in development (DQM_DEV_MODE=1) and only when
    # disconnected or pointed at a mock fixture org (Wave 2 / X-1: never in a production install).
    from app.core.config import settings as _settings

    if not records and (not active or active.is_mock) and _settings.dev_mode:
        if canonical == "Account":
            records = [
                {
                    "Id": "0018W000024fQoGQAU",
                    "Name": "Acme Global Solutions Inc",
                    "Phone": "5550192834",
                    "Website": "https://acmeglobal.com",
                    "BillingStreet": "100 Market St",
                    "BillingCity": "San Francisco",
                    "BillingState": "CA",
                    "BillingPostalCode": "94105",
                    "BillingCountry": "USA",
                    "CreatedDate": "2024-01-10T08:00:00.000Z"
                },
                {
                    "Id": "0018W000024fQoHQAU",
                    "Name": "ACME Global Solutions",
                    "Phone": "555-019-2834",
                    "Website": "acmeglobal.com",
                    "BillingStreet": "100 Market Street",
                    "BillingCity": "San Francisco",
                    "BillingState": "California",
                    "BillingPostalCode": "94105",
                    "BillingCountry": "United States",
                    "CreatedDate": "2024-02-15T09:30:00.000Z"
                },
                {
                    "Id": "0018W000024fQoIQAU",
                    "Name": "Apex Precision Logistics LLC",
                    "Phone": "(800) 555-0144",
                    "Website": "apexlogistics.com",
                    "BillingStreet": "450 Logistics Way",
                    "BillingCity": "Dallas",
                    "BillingState": "TX",
                    "BillingPostalCode": "75201",
                    "BillingCountry": "USA",
                    "CreatedDate": "2024-01-20T10:00:00.000Z"
                },
                {
                    "Id": "0018W000024fQoJQAU",
                    "Name": "Apex Precision Logistics",
                    "Phone": "8005550144",
                    "Website": "https://apexlogistics.com",
                    "BillingStreet": "450 Logistics Way",
                    "BillingCity": "Dallas",
                    "BillingState": "Texas",
                    "BillingPostalCode": "75201",
                    "BillingCountry": "US",
                    "CreatedDate": "2024-03-01T11:00:00.000Z"
                }
            ]
            salesforce_record_service.set_cached_records(canonical, records, org_id=org_id)
        elif canonical == "Contact":
            records = [
                {
                    "Id": "0038W000010aBcDEAU",
                    "FirstName": "Sarah",
                    "LastName": "Connor",
                    "Name": "Sarah Connor",
                    "Email": "sconnor@cyberdyne.com",
                    "Phone": "5550189922",
                    "Title": "Operations Director",
                    "CreatedDate": "2024-01-15T08:00:00.000Z"
                },
                {
                    "Id": "0038W000010aBcDFAT",
                    "FirstName": "Sara",
                    "LastName": "Connor",
                    "Name": "Sara Connor",
                    "Email": "sconnor@cyberdyne.com",
                    "Phone": "555-018-9922",
                    "Title": "Operations Lead",
                    "CreatedDate": "2024-02-18T10:00:00.000Z"
                }
            ]
            salesforce_record_service.set_cached_records(canonical, records, org_id=org_id)
        elif canonical == "Lead":
            records = [
                {
                    "Id": "00Q8W00000aBcDEAU",
                    "FirstName": "David",
                    "LastName": "Miller",
                    "Name": "David Miller",
                    "Company": "Zenith Cloud",
                    "Email": "dmiller@zenithcloud.io",
                    "Phone": "5550123456",
                    "CreatedDate": "2024-01-05T08:00:00.000Z"
                },
                {
                    "Id": "00Q8W00000aBcDFAT",
                    "FirstName": "Dave",
                    "LastName": "Miller",
                    "Name": "Dave Miller",
                    "Company": "Zenith Cloud Inc",
                    "Email": "dave.miller@zenithcloud.io",
                    "Phone": "555-012-3456",
                    "CreatedDate": "2024-02-01T09:00:00.000Z"
                }
            ]
            salesforce_record_service.set_cached_records(canonical, records, org_id=org_id)

    eligible_fields = get_eligible_matching_fields_from_describe(describe_meta)
    obj_caps = evaluate_object_capabilities(describe_meta) if describe_meta else None
    if describe_meta and (describe_meta.get("queryable") is False or (obj_caps and not obj_caps.get("duplicateDetectionSupported"))):
        clusters = []
        block_stats = {
            "totalRecords": len(records),
            "candidatePairsCount": 0,
            "clustersCount": 0,
            "unsupportedReason": (obj_caps or {}).get("unsupportedReason") or "Object does not support duplicate detection",
            "eligibleMatchingFields": [],
        }
    elif describe_meta and not eligible_fields:
        clusters = []
        block_stats = {
            "totalRecords": len(records),
            "candidatePairsCount": 0,
            "clustersCount": 0,
            "unsupportedReason": "Object has no eligible business matching fields (system/auto-number/calculated fields excluded)",
            "eligibleMatchingFields": [],
        }
    else:
        clusters, block_stats = DuplicateClusteringEngine.cluster_records(
            records,
            canonical,
            blocking_config=blocking_config,
            return_stats=True,
            describe_meta=describe_meta,
            selected_fields=selected_norm or None,
        )
        block_stats["eligibleMatchingFields"] = [f["name"] for f in eligible_fields] if eligible_fields else []
        block_stats["selectedFieldsUsed"] = selected_norm

    issues = DataQualityEngine.audit_quality_issues(
        records,
        canonical,
        default_region,
        describe_meta=describe_meta,
        enforce_explicit_country_code=enforce_explicit_country_code,
    )

    SCAN_CLUSTERS_CACHE[cache_key] = clusters
    SCAN_ISSUES_CACHE[cache_key] = issues
    SCAN_STATS_CACHE[cache_key] = block_stats
    SCAN_SELECTED_FIELDS_CACHE[cache_key] = selected_norm

    return {
        "clusters": clusters,
        "issues": issues,
        "records": records,
        "blockingStats": block_stats,
        "selectedFieldsUsed": selected_norm,
    }


@router.post("/api/scan")
async def scan_salesforce_records(request: Request):
    s_object_type = "Account"
    default_region = "US"
    force_refresh = True
    enforce_explicit = False
    blocking_cfg = None
    selected_fields: Optional[List[str]] = None

    try:
        body = await request.json()
        s_object_type = body.get("sObjectType") or "Account"
        default_region = body.get("defaultRegion") or "US"
        enforce_explicit = bool(body.get("enforceExplicitCountryCode"))
        if "forceRefresh" in body:
            force_refresh = bool(body.get("forceRefresh"))
        if isinstance(body.get("selectedFields"), list):
            selected_fields = normalize_selected_fields(body.get("selectedFields")) or []
        strategies = body.get("blockingStrategies")
        max_block = int(body.get("maxBlockSize") or 200)
        if strategies or body.get("maxBlockSize"):
            blocking_cfg = BlockingConfig.from_list(strategies, max_block_size=max_block)
    except Exception:
        pass

    data = await _ensure_object_scanned(
        s_object_type,
        default_region,
        force_refresh,
        enforce_explicit_country_code=enforce_explicit,
        blocking_config=blocking_cfg,
        selected_fields=selected_fields,
    )
    clusters = data["clusters"]
    issues = data["issues"]
    records = data.get("records", [])

    duplicate_records_count = sum(len(c.get("records", [])) for c in clusters)
    clusters_count = len(clusters)
    issues_count = len(issues)

    return {
        "sObjectType": salesforce_record_service.canonicalize_object(s_object_type),
        "totalRecords": len(records),
        "duplicateCount": duplicate_records_count,
        "duplicateRecordCount": duplicate_records_count,
        "clustersCount": clusters_count,
        "duplicateClusterCount": clusters_count,
        "qualityIssuesCount": issues_count,
        "qualityIssueCount": issues_count,
        "selectedFieldsUsed": data.get("selectedFieldsUsed", []),
        "blockingStats": data.get("blockingStats", {}),
        "clusters": clusters,
        "issues": issues,
    }


@router.get("/api/duplicates/{s_object_type}")
async def get_duplicates_for_object(
    s_object_type: str,
    source: Optional[str] = Query(None),
    default_region: str = Query("US", alias="defaultRegion"),
    enforce_explicit_country_code: bool = Query(False, alias="enforceExplicitCountryCode"),
    selected_fields: Optional[str] = Query(None, alias="selectedFields"),
):
    parsed_fields: Optional[List[str]] = None
    if selected_fields is not None:
        parsed_fields = [f.strip() for f in selected_fields.split(",") if f.strip()]
    data = await _ensure_object_scanned(
        s_object_type,
        default_region,
        force_refresh=False,
        enforce_explicit_country_code=enforce_explicit_country_code,
        selected_fields=parsed_fields,
    )
    return data["clusters"]


@router.get("/api/matching/config")
async def get_matching_config_endpoint():
    return {"weights": get_matching_config()}


@router.post("/api/matching/config")
async def update_matching_config_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    weights = update_matching_config(body.get("weights") if isinstance(body.get("weights"), dict) else body)
    SCAN_CLUSTERS_CACHE.clear()
    return {"status": "UPDATED", "weights": weights}


@router.post("/api/matching/config/reset")
async def reset_matching_config_endpoint():
    weights = reset_matching_config()
    SCAN_CLUSTERS_CACHE.clear()
    return {"status": "RESET", "weights": weights}


@router.post("/api/duplicates/explain")
async def explain_duplicate_match(request: Request):
    """
    Returns exact field-by-field explainability for a duplicate pair reconciled
    directly with RapidIdentityMatcher.evaluate_detailed.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}

    s_object_type = body.get("sObjectType") or "Account"
    canonical = salesforce_record_service.canonicalize_object(s_object_type)
    scan_id = body.get("scanId")
    cluster_id = body.get("clusterId")
    master_id = body.get("masterRecordId")
    secondary_id = body.get("secondaryRecordId")
    master_rec = body.get("masterRecord")
    secondary_rec = body.get("secondaryRecord")

    describe_meta = None
    try:
        describe_meta = await salesforce_record_service.describe_object(canonical)
    except Exception:
        describe_meta = None

    active = oauth_token_storage.get_active_authorization()
    if scan_id and not active:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
        )
    org_id = active.org_id if active else None
    cache_key = f"{org_id}:{canonical}" if org_id else None
    cluster_conf = None

    matched_cluster = None
    if scan_id and cluster_id:
        owned_job = _get_owned_scan_job(str(scan_id))
        if not owned_job:
            return JSONResponse(
                status_code=404,
                content={"error": f"Scan job '{scan_id}' not found", "code": "SCAN_JOB_NOT_FOUND"},
            )
        job_sobj = owned_job.get("sObjectType")
        if job_sobj and salesforce_record_service.canonicalize_object(str(job_sobj)) != canonical:
            return JSONResponse(
                status_code=400,
                content={"error": f"Scan job '{scan_id}' is for {job_sobj}, not {canonical}", "code": "SCAN_OBJECT_MISMATCH"},
            )
        try:
            from app.scanning.job_manager import scan_job_manager
            matched_cluster = scan_job_manager.get_cluster(str(scan_id), str(cluster_id))
        except Exception:
            matched_cluster = None
    elif cache_key and cluster_id:
        cached_clusters = SCAN_CLUSTERS_CACHE.get(cache_key) or []
        matched_cluster = next((c for c in cached_clusters if c.get("clusterId") == cluster_id), None)
    if matched_cluster:
        cluster_conf = matched_cluster.get("confidenceScore")
        rec_map = {r.get("Id"): r for r in matched_cluster.get("records", []) if r.get("Id")}
        if master_id and master_id in rec_map:
            master_rec = rec_map[master_id]
        if secondary_id and secondary_id in rec_map:
            secondary_rec = rec_map[secondary_id]

    if not master_rec and master_id:
        master_rec = await salesforce_record_service.get_record(canonical, master_id)
    if not secondary_rec and secondary_id:
        secondary_rec = await salesforce_record_service.get_record(canonical, secondary_id)

    selected_fields = normalize_selected_fields(body.get("selectedFields"))
    if selected_fields is None and matched_cluster and matched_cluster.get("selectedFieldsUsed"):
        selected_fields = normalize_selected_fields(matched_cluster.get("selectedFieldsUsed"))
    elif selected_fields is None and cache_key and SCAN_SELECTED_FIELDS_CACHE.get(cache_key):
        selected_fields = normalize_selected_fields(SCAN_SELECTED_FIELDS_CACHE.get(cache_key))

    result, explanation = RapidIdentityMatcher.evaluate_detailed(
        master_rec or {},
        secondary_rec or {},
        describe_meta=describe_meta,
        selected_fields=selected_fields,
    )

    return {
        "sObjectType": canonical,
        "clusterId": cluster_id,
        "clusterConfidenceScore": cluster_conf,
        "backendConfidenceScore": result.confidence_score,
        "classification": result.classification,
        "nameSimilarity": result.name_similarity,
        "matchingSignals": result.matching_signals,
        **explanation,
    }


@router.get("/api/quality-issues/{s_object_type}/previews")
async def get_quality_issues_previews(
    s_object_type: str,
    source: Optional[str] = Query(None),
    default_region: str = Query("US", alias="defaultRegion"),
    enforce_explicit_country_code: bool = Query(False, alias="enforceExplicitCountryCode"),
):
    data = await _ensure_object_scanned(
        s_object_type,
        default_region,
        force_refresh=False,
        enforce_explicit_country_code=enforce_explicit_country_code,
    )
    return data["issues"]


SAMPLE_SCAN_LIMIT = 200
SAMPLE_BADGE = "Sample (Oldest 200 Records)"
COMPLETED_SCAN_STATES = ("COMPLETED", "COMPLETED_WITH_WARNINGS")


def _latest_completed_full_scan(org_id: Optional[str], canonical: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Finding F-3: the dashboard is backed by the most recent *completed full scan* for the active
    object, never by a hardcoded Account sample and never by the legacy 200-record quick scan.
    """
    if not org_id or not canonical:
        return None
    try:
        from app.scanning.job_manager import scan_job_manager

        jobs = scan_job_manager.list_jobs(org_id=org_id) or []
    except Exception:
        return None
    target = canonical.strip().lower()
    for job in jobs:  # list_jobs is newest-first
        if str(job.get("sObjectType") or "").strip().lower() != target:
            continue
        if str(job.get("state") or "").upper() not in COMPLETED_SCAN_STATES:
            continue
        return job
    return None


def _resolve_dashboard_object(requested: Optional[str]) -> str:
    """Resolves the object a dashboard request is about, defaulting to the active object (never a
    hardcoded Account when the client already told us which object it is looking at)."""
    if requested and str(requested).strip():
        return salesforce_record_service.canonicalize_object(requested)
    try:
        from app.scanning.job_manager import scan_job_manager

        active = oauth_token_storage.get_active_authorization()
        org_id = active.org_id if (active and active.org_id) else None
        if org_id:
            for job in scan_job_manager.list_jobs(org_id=org_id) or []:
                if str(job.get("state") or "").upper() in COMPLETED_SCAN_STATES and job.get("sObjectType"):
                    return salesforce_record_service.canonicalize_object(job["sObjectType"])
    except Exception:
        pass
    return "Account"


async def _dashboard_payload(s_object_type: Optional[str] = None) -> Dict[str, Any]:
    canonical = _resolve_dashboard_object(s_object_type)
    active = oauth_token_storage.get_active_authorization()
    active_org_id = active.org_id if active else None

    job = _latest_completed_full_scan(active_org_id, canonical)
    if job:
        from app.scanning.job_manager import scan_job_manager

        scan_id = job.get("scanId")
        try:
            stats = scan_job_manager.get_stats(scan_id)
        except Exception:
            stats = {}
        try:
            quality = scan_job_manager.get_quality_previews(scan_id)
        except Exception:
            quality = {}
        clusters = scan_job_manager.get_all_clusters(scan_id) if scan_id else []
        records_processed = int(stats.get("recordsProcessed") or stats.get("recordsRetrieved") or 0)
        total_expected = int(stats.get("totalExpectedRecords") or records_processed or 0)
        # Only a scan that actually covered the whole object counts as a "full scan".
        is_full = total_expected == 0 or records_processed >= total_expected
        if is_full:
            intel = DataQualityEngine.calculate_quality_intelligence(
                [], clusters, (quality.get("previews") or [])
            )
            return {
                "activeOrgId": active_org_id,
                "environment": active.environment if active else "DISCONNECTED",
                "sObjectType": canonical,
                "source": "FULL_SCAN",
                "scanId": scan_id,
                "scanCompletedAt": job.get("completedAt") or job.get("updatedAt"),
                "isSample": False,
                "sampleLimit": None,
                "sampleBadge": None,
                "totalRecordsScanned": records_processed,
                "duplicateClusters": int(stats.get("duplicateGroupsFound") or len(clusters)),
                "qualityIssuesCount": int(stats.get("qualityIssuesFound") or quality.get("totalCount") or 0),
                "overallQualityScore": intel["overallScore"],
                "completenessScore": intel["completenessScore"],
                "uniquenessScore": intel["uniquenessScore"],
            }

    # Fallback: the bounded 200-record sample. Explicitly labelled so it is never mistaken for a
    # full-population result.
    data = await _ensure_object_scanned(canonical)
    clusters = data.get("clusters", [])
    issues = data.get("issues", [])
    records = data.get("records", [])
    intel = DataQualityEngine.calculate_quality_intelligence(records, clusters, issues)
    return {
        "activeOrgId": active_org_id,
        "environment": active.environment if active else "DISCONNECTED",
        "sObjectType": canonical,
        "source": "SAMPLE",
        "scanId": None,
        "scanCompletedAt": None,
        "isSample": True,
        "sampleLimit": SAMPLE_SCAN_LIMIT,
        "sampleBadge": SAMPLE_BADGE,
        "totalRecordsScanned": intel["totalRecords"],
        "duplicateClusters": len(clusters),
        "qualityIssuesCount": len(issues),
        "overallQualityScore": intel["overallScore"],
        "completenessScore": intel["completenessScore"],
        "uniquenessScore": intel["uniquenessScore"],
    }


@router.get("/api/quality/intelligence")
async def get_overall_quality_intelligence(sObjectType: Optional[str] = Query(None, alias="sObjectType")):
    payload = await _dashboard_payload(sObjectType)
    return payload


@router.get("/api/quality/intelligence/{s_object_type}")
async def get_object_quality_intelligence(s_object_type: str):
    return await _dashboard_payload(s_object_type)


@router.get("/api/dashboard/stats")
async def get_dashboard_stats(sObjectType: Optional[str] = Query(None, alias="sObjectType")):
    return await _dashboard_payload(sObjectType)


# =========================================================================
# Large-Scale Background Scan Jobs, Pagination & API Limit Telemetry API
# =========================================================================


@router.get("/api/salesforce/api-usage")
async def get_salesforce_api_usage():
    from app.scanning.api_limit_guard import api_limit_guard
    active = oauth_token_storage.get_active_authorization()
    org_id = active.org_id if active else "DISCONNECTED"
    return api_limit_guard.get_usage_snapshot(org_id)


@router.get("/api/scan/jobs")
async def list_scan_jobs():
    from app.scanning.job_manager import scan_job_manager
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return {"jobs": []}
    return {"jobs": scan_job_manager.list_jobs(org_id=active.org_id)}


@router.post("/api/scan/jobs")
async def create_scan_job(request: Request):
    from app.scanning.job_manager import ScanJobConflictError, scan_job_manager
    try:
        body = await request.json()
    except Exception:
        body = {}

    s_object_type = body.get("sObjectType") or body.get("objectName") or "Account"
    default_region = body.get("defaultRegion") or "US"
    enforce_explicit = bool(body.get("enforceExplicitCountryCode"))
    selected_fields = normalize_selected_fields(body.get("selectedFields")) if isinstance(body.get("selectedFields"), list) else None
    blocking_strategies = body.get("blockingStrategies") if isinstance(body.get("blockingStrategies"), list) else None
    max_block_size = int(body.get("maxBlockSize") or 50)
    retrieval_strategy = str(body.get("retrievalStrategy") or body.get("strategy") or "AUTO").upper()
    chunk_size = int(body.get("chunkSize") or 2000)
    bulk_threshold = int(body.get("bulkThreshold") or 5000)
    max_records = int(body["maxRecords"]) if body.get("maxRecords") else None

    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return JSONResponse(
            status_code=401,
            content={"error": "Salesforce organization is not connected", "code": "NOT_CONNECTED"},
        )
    org_id = active.org_id

    try:
        job = scan_job_manager.start_job(
            s_object_type=s_object_type,
            org_id=org_id,
            default_region=default_region,
            enforce_explicit_country_code=enforce_explicit,
            selected_fields=selected_fields,
            blocking_strategies=blocking_strategies,
            max_block_size=max_block_size,
            retrieval_strategy=retrieval_strategy,
            chunk_size=chunk_size,
            bulk_threshold=bulk_threshold,
            max_records=max_records,
        )
        return JSONResponse(status_code=202, content=job)
    except ScanJobConflictError as ce:
        return JSONResponse(status_code=409, content={"error": str(ce), "status": "CONFLICT"})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


def _get_owned_scan_job(scan_id: str) -> Optional[Dict[str, Any]]:
    """Enforces active-org isolation for background scan jobs (fails closed when disconnected)."""
    active = oauth_token_storage.get_active_authorization()
    if not active or not active.org_id:
        return None
    from app.scanning.job_manager import scan_job_manager
    job = scan_job_manager.get_job(scan_id)
    if not job:
        return None
    job_org = job.get("orgId")
    if not job_org or job_org == "DISCONNECTED" or job_org != active.org_id:
        return None
    return job


@router.get("/api/scan/jobs/{scan_id}")
async def get_scan_job_status(scan_id: str):
    job = _get_owned_scan_job(scan_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    return job


@router.post("/api/scan/jobs/{scan_id}/cancel")
async def cancel_scan_job(scan_id: str):
    from app.scanning.job_manager import scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    job = await scan_job_manager.cancel_job(scan_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    return job


@router.post("/api/scan/jobs/{scan_id}/resume")
async def resume_scan_job(scan_id: str, request: Request):
    from app.scanning.api_limit_guard import SalesforceLimitExceededError
    from app.scanning.job_manager import ScanJobConflictError, scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    try:
        body = await request.json()
    except Exception:
        body = {}
    bypass = bool(body.get("forceCooldown", False))
    try:
        job = await scan_job_manager.resume_job(scan_id, bypass_cooldown=bypass)
        return job
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    except ScanJobConflictError as ce:
        return JSONResponse(status_code=409, content={"error": str(ce), "status": "CONFLICT"})
    except SalesforceLimitExceededError as le:
        return JSONResponse(status_code=429, content={"error": str(le), "retryAfterSeconds": le.retry_after_seconds, "status": "PAUSED_LIMIT"})
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.delete("/api/scan/jobs/{scan_id}")
async def cleanup_scan_job(scan_id: str):
    from app.scanning.job_manager import ScanJobConflictError, scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan workspace '{scan_id}' not found"})
    try:
        ok = scan_job_manager.cleanup_job(scan_id)
        if not ok:
            return JSONResponse(status_code=404, content={"error": f"Scan workspace '{scan_id}' not found"})
        return {"status": "CLEANED_UP", "scanId": scan_id}
    except ScanJobConflictError as ce:
        return JSONResponse(status_code=409, content={"error": str(ce)})


@router.get("/api/scan/jobs/{scan_id}/results")
async def get_scan_job_results(
    scan_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200, alias="pageSize"),
    sort_by: str = Query("score_desc", alias="sortBy"),
    min_score: Optional[int] = Query(None, ge=0, le=100, alias="minScore"),
    classification: Optional[str] = Query(None),
):
    from app.scanning.job_manager import scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    try:
        return scan_job_manager.get_results_page(
            scan_id=scan_id,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            min_score=min_score,
            classification=classification,
        )
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})


@router.get("/api/scan/jobs/{scan_id}/records")
async def get_scan_job_records(
    scan_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200, alias="pageSize"),
):
    from app.scanning.job_manager import scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    try:
        return scan_job_manager.get_records_page(scan_id=scan_id, page=page, page_size=page_size)
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})


@router.get("/api/scan/jobs/{scan_id}/quality")
async def get_scan_job_quality(scan_id: str):
    from app.scanning.job_manager import scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    try:
        return scan_job_manager.get_quality_previews(scan_id)
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})


@router.get("/api/scan/jobs/{scan_id}/stats")
async def get_scan_job_stats(scan_id: str):
    from app.scanning.job_manager import scan_job_manager
    if not _get_owned_scan_job(scan_id):
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
    try:
        return scan_job_manager.get_stats(scan_id)
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"Scan job '{scan_id}' not found"})
