"""
Isolated synthetic pytest configuration.

Redirects DQM_DIR to an ephemeral temp directory before any app module is imported,
and seeds a strictly synthetic Developer Edition org (00D000000000001AAA) plus
synthetic Account fixtures so tests run 100% offline with zero real Salesforce
credentials or customer data.

Offline HTTP interception happens strictly at the httpx.AsyncClient.get boundary
for the synthetic test host so real production record_service.query_records()
SOQL validation, field selection, limit clamping, and caching ALWAYS execute.
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import tempfile
import time
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse

_PYTEST_DQM_DIR = tempfile.mkdtemp(prefix="dqm_pytest_")
os.environ["DQM_DIR"] = _PYTEST_DQM_DIR
# Wave 2 (X-1) gates mock org fixtures + seeded sample records behind DQM_DEV_MODE=1 (off by
# default in production). The offline test suite exercises those paths, so it opts in explicitly.
os.environ.setdefault("DQM_DEV_MODE", "1")
atexit.register(shutil.rmtree, _PYTEST_DQM_DIR, ignore_errors=True)

import httpx
import pytest

SYNTHETIC_DEV_ORG_ID = "00D000000000001AAA"
SYNTHETIC_DEV_INSTANCE_URL = "https://synthetic-dev-ed.develop.my.salesforce.com"
SYNTHETIC_DEV_TOKEN = "synthetic_test_access_token_not_real"

_SOQL_FROM_RE = re.compile(r"\bFROM\s+([A-Za-z][A-Za-z0-9_]*)", re.IGNORECASE)
_SOQL_LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)", re.IGNORECASE)


def _synthetic_accounts() -> List[Dict[str, Any]]:
    return [
        {
            "Id": "0018W000024fQoGQAU",
            "Name": "Acme Innovations Inc",
            "Phone": "+14155550101",
            "Website": "https://acme-innovations.example.com",
            "BillingCity": "San Francisco",
            "Industry": "Technology",
            "AnnualRevenue": 5000000,
        },
        {
            "Id": "0018W000024fQoHQAU",
            "Name": "Acme Innovations",
            "Phone": "415-555-0101",
            "Website": "",
            "BillingCity": "San Francisco",
            "Industry": "Technology",
            "AnnualRevenue": None,
        },
        {
            "Id": "0018W000024fQoIQAU",
            "Name": "Globex Systems LLC",
            "Phone": "+12125550199",
            "Website": "https://globex-systems.example.com",
            "BillingCity": "New York",
            "Industry": "Manufacturing",
            "AnnualRevenue": 12000000,
        },
        {
            "Id": "0018W000024fQoJQAU",
            "Name": "Globex Systems",
            "Phone": "(212) 555-0199",
            "Website": "https://globex-alt.example.com",
            "BillingCity": "New York",
            "Industry": "Manufacturing",
            "AnnualRevenue": None,
        },
    ]


def _seed_synthetic_dev_org() -> None:
    from app.salesforce.record_service import evaluate_object_capabilities, salesforce_record_service
    from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage

    auth = oauth_token_storage.find_org_by_id(SYNTHETIC_DEV_ORG_ID)
    if not auth:
        auth = OrgAuthorization(SYNTHETIC_DEV_ORG_ID, SYNTHETIC_DEV_INSTANCE_URL, "DEVELOPER")
        auth.org_name = "Synthetic Developer Org"
        auth.is_mock = False
        auth.encrypted_refresh_token = oauth_token_storage.encrypt("synthetic_refresh_token_not_real") or ""
        oauth_token_storage.authorized_orgs[SYNTHETIC_DEV_ORG_ID] = auth
    auth.instance_url = SYNTHETIC_DEV_INSTANCE_URL
    auth.environment = "DEVELOPER"
    auth.organization_type = "Developer Edition"
    auth.is_sandbox = False
    auth.is_mock = False
    auth.token_status = "VALID"
    auth.last_oauth_error = None
    # Finding B-5: approvals must be attributable to the authenticated Salesforce identity.
    auth.user_id = "005000000000001AAA"
    auth.username = "synthetic.integration@example.com"
    auth.set_session_tokens(SYNTHETIC_DEV_TOKEN, 7200)
    oauth_token_storage.set_active_org_id(SYNTHETIC_DEV_ORG_ID)

    # Seed global object catalog and describe metadata cache for offline tests
    raw_catalog = [
        {"name": "Account", "label": "Account", "queryable": True, "updateable": True, "deletable": True, "mergeable": True, "custom": False},
        {"name": "Contact", "label": "Contact", "queryable": True, "updateable": True, "deletable": True, "mergeable": True, "custom": False},
        {"name": "Lead", "label": "Lead", "queryable": True, "updateable": True, "deletable": True, "mergeable": True, "custom": False},
    ]
    salesforce_record_service.global_describe_cache[SYNTHETIC_DEV_ORG_ID] = [
        evaluate_object_capabilities(item) for item in raw_catalog
    ]
    salesforce_record_service.global_describe_timestamp[SYNTHETIC_DEV_ORG_ID] = time.time()

    for sobj in ("Account", "Contact", "Lead"):
        ck = f"{SYNTHETIC_DEV_ORG_ID}:{sobj}"
        if ck not in salesforce_record_service.describe_cache:
            salesforce_record_service.describe_cache[ck] = salesforce_record_service._offline_describe_fallback(sobj)

    acct_key = f"{SYNTHETIC_DEV_ORG_ID}:Account"
    if not salesforce_record_service.live_record_cache.get(acct_key):
        salesforce_record_service.set_cached_records("Account", _synthetic_accounts(), org_id=SYNTHETIC_DEV_ORG_ID)


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def _install_offline_synthetic_http_guard():
    """
    Seeds synthetic org 00D000000000001AAA and serves synthetic Salesforce REST GET
    responses strictly at the httpx transport boundary so real production SOQL
    construction, validation, limit clamping, and caching code always executes.
    """
    from app.salesforce.record_service import salesforce_record_service

    _seed_synthetic_dev_org()
    orig_get = httpx.AsyncClient.get

    async def _offline_safe_get(self, url, *args, **kwargs):
        url_str = str(url)
        if url_str.startswith(SYNTHETIC_DEV_INSTANCE_URL + "/services/data/"):
            parsed = urlparse(url_str)
            if parsed.path.endswith("/query"):
                soql = (parse_qs(parsed.query).get("q") or [""])[0]
                m_obj = _SOQL_FROM_RE.search(soql)
                sobj = m_obj.group(1) if m_obj else "Account"
                canonical = salesforce_record_service.canonicalize_object(sobj)
                ck = f"{SYNTHETIC_DEV_ORG_ID}:{canonical}"
                recs = list(salesforce_record_service.live_record_cache.get(ck) or [])
                if not recs and canonical == "Account":
                    recs = _synthetic_accounts()
                m_lim = _SOQL_LIMIT_RE.search(soql)
                if m_lim:
                    recs = recs[: max(1, int(m_lim.group(1)))]
                req = httpx.Request("GET", url_str)
                return httpx.Response(
                    200,
                    json={"totalSize": len(recs), "done": True, "records": recs},
                    request=req,
                )
            # Single-record REST GET: /services/data/v60.0/sobjects/{sObject}/{Id}
            parts = parsed.path.strip("/").split("/")
            if len(parts) >= 5 and parts[-3] == "sobjects":
                sobj, rid = parts[-2], parts[-1]
                canonical = salesforce_record_service.canonicalize_object(sobj)
                ck = f"{SYNTHETIC_DEV_ORG_ID}:{canonical}"
                recs = list(salesforce_record_service.live_record_cache.get(ck) or [])
                match = next((dict(r) for r in recs if r.get("Id") == rid), None)
                req = httpx.Request("GET", url_str)
                if match is not None:
                    return httpx.Response(200, json=match, request=req)
                return httpx.Response(404, json=[{"errorCode": "NOT_FOUND"}], request=req)
        return await orig_get(self, url, *args, **kwargs)

    httpx.AsyncClient.get = _offline_safe_get
    yield
    httpx.AsyncClient.get = orig_get


@pytest.fixture(autouse=True)
def _ensure_clean_active_synthetic_org():
    """Ensures each test starts with the synthetic dev org seeded and safe defaults restored."""
    from app.execution.dev_testing import dev_testing_manager
    from app.salesforce.token_storage import oauth_token_storage

    _seed_synthetic_dev_org()
    dev_testing_manager.reset_for_org_switch()
    yield
    if SYNTHETIC_DEV_ORG_ID not in oauth_token_storage.authorized_orgs:
        _seed_synthetic_dev_org()
    oauth_token_storage.set_active_org_id(SYNTHETIC_DEV_ORG_ID)
    dev_testing_manager.reset_for_org_switch()
