import pytest
import httpx
from app.main import app
from app.core.config import settings
from app.core.security import session_manager
from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.rapid_matcher import RapidIdentityMatcher, MatchClassification
from app.matching.survivorship import FieldSurvivorshipEngine
from app.quality.rules import DataQualityEngine


def test_rapid_matcher_acme_pair():
    r1 = {
        "Id": "0018W000024fQoGQAU",
        "Name": "Acme Global Solutions Inc",
        "Phone": "5550192834",
        "Website": "https://acmeglobal.com"
    }
    r2 = {
        "Id": "0018W000024fQoHQAU",
        "Name": "ACME Global Solutions",
        "Phone": "555-019-2834",
        "Website": "acmeglobal.com"
    }

    match = RapidIdentityMatcher.evaluate(r1, r2)
    assert match.is_duplicate_or_review_candidate is True
    assert match.classification == MatchClassification.CONFIRMED_DUPLICATE
    assert match.confidence_score >= 85
    assert "High Name Similarity" in match.matching_signals or "Fuzzy Name Match" in match.matching_signals
    assert "Exact Phone Match" in match.matching_signals


def test_rapid_matcher_legal_suffix_conflict():
    r1 = {
        "Id": "0018W000024fQoGQAU",
        "Name": "Acme Global Corp",
        "Phone": "5550192834"
    }
    r2 = {
        "Id": "0018W000024fQoHQAU",
        "Name": "Acme Global LLC",
        "Phone": "5550192834"
    }

    match = RapidIdentityMatcher.evaluate(r1, r2)
    assert match.classification == MatchClassification.REVIEW_REQUIRED
    assert any("Conflicting legal entity suffix" in r for r in match.negative_reasons)


def test_field_survivorship_selection():
    records = [
        {
            "Id": "0018W000024fQoHQAU",
            "Name": "ACME Global Solutions",
            "Phone": "555-019-2834",
            "BillingCity": "San Francisco",
            "CreatedDate": "2024-02-15T09:30:00.000Z"
        },
        {
            "Id": "0018W000024fQoGQAU",
            "Name": "Acme Global Solutions Inc",
            "Phone": "5550192834",
            "Website": "https://acmeglobal.com",
            "BillingStreet": "100 Market St",
            "BillingCity": "San Francisco",
            "BillingState": "CA",
            "CreatedDate": "2024-01-10T08:00:00.000Z"
        }
    ]

    master_id, reason = FieldSurvivorshipEngine.select_suggested_master(records)
    assert master_id == "0018W000024fQoGQAU"
    assert "highest field completeness" in reason

    plan = FieldSurvivorshipEngine.build_survivorship_plan(records, master_id)
    assert plan["masterRecordId"] == master_id
    assert plan["survivingFields"]["Website"] == "https://acmeglobal.com"


@pytest.mark.anyio
async def test_scan_and_duplicates_endpoints():
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        # 1. POST /api/scan
        res_scan = await client.post(
            "/api/scan",
            json={"sObjectType": "Account", "defaultRegion": "US"},
            headers=headers
        )
        assert res_scan.status_code == 200
        scan_data = res_scan.json()
        assert scan_data["sObjectType"] == "Account"
        assert scan_data["totalRecords"] >= 2
        assert scan_data["clustersCount"] >= 1

        # 2. GET /api/duplicates/Account
        res_dups = await client.get("/api/duplicates/Account?source=LIVE", headers=headers)
        assert res_dups.status_code == 200
        clusters = res_dups.json()
        assert isinstance(clusters, list)
        assert len(clusters) >= 1
        c1 = clusters[0]
        assert "clusterId" in c1
        assert "confidenceScore" in c1
        assert "suggestedMasterId" in c1
        assert "records" in c1
        assert len(c1["records"]) >= 2

        # 3. GET /api/quality-issues/Account/previews
        res_issues = await client.get("/api/quality-issues/Account/previews?source=LIVE", headers=headers)
        assert res_issues.status_code == 200
        issues = res_issues.json()
        assert isinstance(issues, list)

        # 4. GET /api/dashboard/stats
        res_dash = await client.get("/api/dashboard/stats", headers=headers)
        assert res_dash.status_code == 200
        stats = res_dash.json()
        assert "activeOrgId" in stats
        assert "overallQualityScore" in stats
        assert stats["overallQualityScore"] > 0


def test_configurable_blocking_strategies_and_deduplication():
    records = [
        {"Id": "001A", "Name": "Blue Ridge Labs", "Email": "info@blueridge.io", "Phone": "(415) 555-0199", "Company": "Blue Ridge Labs LLC"},
        {"Id": "001B", "Name": "Blue Ridge Labs Inc", "Email": "info@blueridge.io", "Phone": "+14155550199", "Company": "Blue Ridge Labs"},
        {"Id": "001C", "Name": "Other Corp", "Email": "sales@other.org", "Phone": "800-555-0001", "Company": "Other Corp"},
    ]
    # Shared email + phone + name blocks must produce only ONE deduplicated pair (0, 1)
    pairs, stats = CandidateBlockingEngine.generate_candidates(records, BlockingConfig.from_list(["EMAIL", "PHONE", "NAME", "COMPANY", "COMPOSITE"]))
    assert pairs == [(0, 1)]
    assert stats["candidatePairsCount"] == 1

    # Email-only strategy still discovers pair (0, 1) via normalized email block
    pairs_email, _ = CandidateBlockingEngine.generate_candidates(records, BlockingConfig.from_list(["EMAIL"]))
    assert pairs_email == [(0, 1)]


def test_complete_linkage_prevents_transitive_false_positives():
    # A matches B (same phone/name), B matches C (same email), A and C share neither phone nor email nor domain
    r_a = {"Id": "001_A", "Name": "Alpha Corp", "Phone": "4155551111"}
    r_b = {"Id": "001_B", "Name": "Alpha Corp", "Phone": "4155551111", "Email": "shared@beta.test"}
    r_c = {"Id": "001_C", "Name": "Gamma Completely Different", "Email": "shared@beta.test"}

    # Verify pairwise properties: A~B and B~C, but NOT A~C
    assert RapidIdentityMatcher.evaluate(r_a, r_b).is_duplicate_or_review_candidate is True
    assert RapidIdentityMatcher.evaluate(r_b, r_c).is_duplicate_or_review_candidate is True
    assert RapidIdentityMatcher.evaluate(r_a, r_c).is_duplicate_or_review_candidate is False

    clusters = DuplicateClusteringEngine.cluster_records([r_a, r_b, r_c], "Account")
    # Complete-linkage clique constraint guarantees A and C are NEVER merged into the same cluster
    for cl in clusters:
        ids = {r["Id"] for r in cl["records"]}
        assert not ({"001_A", "001_C"}.issubset(ids))

