import math
from typing import Optional
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from app.matching.field_eligibility import get_eligible_field_descriptors, normalize_selected_fields
from app.matching.survivorship import FieldSurvivorshipEngine
from app.salesforce.record_service import salesforce_record_service

router = APIRouter(prefix="/api/salesforce", tags=["Salesforce Records"])


@router.get("/objects")
async def list_salesforce_objects(
    q: Optional[str] = Query(None),
    refresh: bool = Query(False),
    includeUnsupported: bool = Query(True),
):
    """
    Dynamically discovers Salesforce objects for the active org via Global Describe,
    distinguishing queryable, duplicate-eligible, merge-supported, and unsupported objects.
    """
    try:
        return await salesforce_record_service.list_global_objects(
            query=q,
            refresh=refresh,
            include_unsupported=includeUnsupported,
        )
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.get("/describe/{s_object_type}")
@router.get("/objects/{s_object_type}/describe")
async def describe_salesforce_object(s_object_type: str):
    try:
        desc = await salesforce_record_service.describe_object(s_object_type)
        return desc
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.get("/objects/{s_object_type}/eligible-fields")
@router.get("/describe/{s_object_type}/eligible-fields")
async def list_eligible_matching_fields(s_object_type: str):
    try:
        canonical = salesforce_record_service.canonicalize_object(s_object_type)
        desc = await salesforce_record_service.describe_object(canonical)
        caps = await salesforce_record_service.get_object_capabilities(canonical)
        fields = get_eligible_field_descriptors(desc)
        return {
            "sObjectType": canonical,
            "objectLabel": desc.get("label") or canonical,
            "duplicateDetectionSupported": bool(caps.get("duplicateDetectionSupported", True)) and len(fields) > 0,
            "unsupportedReason": caps.get("unsupportedReason"),
            "fieldCount": len(fields),
            "fields": fields,
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/lookups/resolve")
async def resolve_record_lookups(request: Request):
    try:
        body = await request.json()
        s_object_type = body.get("sObjectType") or body.get("objectName") or "Account"
        records = body.get("records") or []
        if not isinstance(records, list):
            records = []
        lookup_names = await salesforce_record_service.resolve_lookup_names(s_object_type, records)
        return {"sObjectType": s_object_type, "lookupNames": lookup_names}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.api_route("/records/query", methods=["GET", "POST"])
async def query_records_endpoint(request: Request):
    s_object_type = "Account"
    limit = 200
    offset = 0
    page = 1
    page_size = 20
    force_refresh = False
    selected_fields = None

    if request.method == "POST":
        try:
            body = await request.json()
            s_object_type = body.get("sObjectType") or body.get("objectName") or "Account"
            action = str(body.get("action") or "").upper()
            force_refresh = action == "REFRESH" or bool(body.get("forceRefresh", False))
            page = max(1, int(body.get("page") or 1))
            page_size = max(1, min(2000, int(body.get("pageSize") or 20)))
            limit = int(body.get("limit") or max(200, page * page_size))
            offset = int(body.get("offset") or 0)
            if isinstance(body.get("selectedFields"), list):
                selected_fields = normalize_selected_fields(body.get("selectedFields"))
        except Exception:
            pass
    else:
        params = request.query_params
        s_object_type = params.get("sObjectType") or params.get("objectName") or "Account"
        page = max(1, int(params.get("page") or 1))
        page_size = max(1, min(2000, int(params.get("pageSize") or 20)))
        limit = int(params.get("limit") or max(200, page * page_size))
        offset = int(params.get("offset") or 0)
        force_refresh = str(params.get("refresh") or "").lower() == "true"

    try:
        res = await salesforce_record_service.query_records(
            s_object_type=s_object_type,
            limit=limit,
            offset=offset,
            force_refresh=force_refresh,
            selected_fields=selected_fields,
        )
        all_recs = res.get("records", [])
        total_records = res.get("totalSize", len(all_recs))
        if request.method == "POST":
            start = (page - 1) * page_size
            end = start + page_size
            paged = all_recs[start:end]
        else:
            paged = all_recs
        total_pages = max(1, math.ceil(len(all_recs) / page_size)) if all_recs else 1
        caps = await salesforce_record_service.get_object_capabilities(s_object_type)
        return {
            "sObjectType": res.get("sObjectType", s_object_type),
            "totalSize": total_records,
            "totalRecords": total_records,
            "page": page,
            "pageSize": page_size,
            "totalPages": total_pages,
            "hasNext": page < total_pages,
            "hasPrev": page > 1,
            "done": res.get("done", True),
            "records": paged,
            "capabilities": caps,
        }
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.get("/records/{s_object_type}")
async def list_records_for_object(
    s_object_type: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=2000, alias="pageSize"),
    source: Optional[str] = Query(None),
):
    try:
        res = await salesforce_record_service.query_records(
            s_object_type=s_object_type,
            limit=max(200, page_size * page),
        )
        all_recs = res.get("records", [])
        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size
        return all_recs[start_idx:end_idx]
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"error": str(pe)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.post("/records/completeness")
async def analyze_records_completeness(request: Request):
    try:
        body = await request.json()
        s_object_type = body.get("sObjectType") or body.get("objectName") or "Account"
        master_rec = body.get("masterRecord") or {}
        sec_rec = body.get("secondaryRecord") or {}
        desc = await salesforce_record_service.describe_object(s_object_type)
        analysis = FieldSurvivorshipEngine.analyze_pair_completeness(
            master_rec, sec_rec, describe_meta=desc
        )
        return {"sObjectType": s_object_type, **analysis}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@router.get("/record/{s_object_type}/{record_id}")
async def get_single_record(s_object_type: str, record_id: str, refresh: bool = Query(False)):
    rec = await salesforce_record_service.get_record(s_object_type, record_id, force_refresh=refresh)
    if rec:
        return rec
    return JSONResponse(
        status_code=404,
        content={"error": f"Record {record_id} not found on {s_object_type}"},
    )
