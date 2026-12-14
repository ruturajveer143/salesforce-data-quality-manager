"""
Wave 2 regression suite, part 1: matching precision + bulk merge policy.

Requirements proven here:
  D-1  placeholder phone/email/website values never reach "confirmed"
  D-2  a clearly different FirstName is a hard conflict (capped review, never confirmed)
  D-2  custom-object identifier conflicts (INV-0001 vs INV-0002) are a hard conflict
  B-4  a bulk policy refuses `review_required` clusters even at score >= 90
  B-4  bulk jobs must be created from a full scan (`scanId`) carrying confirmed clusters
"""
import pytest

from app.matching.rapid_matcher import (
    MATCH_LABEL_CONFIRMED,
    MATCH_LABEL_NOT_DUPLICATE,
    RapidIdentityMatcher,
)


class _Eval:
    """Thin adapter: evaluate_detailed() returns (MatchResult, explanation_dict)."""

    @staticmethod
    def evaluate_detailed(r1, r2, describe_meta=None, s_object_type=None, include_explanation=True):
        result, explanation = RapidIdentityMatcher.evaluate_detailed(
            r1, r2, describe_meta=describe_meta
        )
        result.explanation = explanation
        return result


rapid_matcher = _Eval()


def _headers():
    from app.core.config import settings
    from app.core.security import session_manager

    return {
        "Origin": settings.ALLOWED_ORIGIN,
        "X-Extension-Session-Token": session_manager.active_token,
    }


def test_placeholder_phone_pair_is_never_confirmed():
    a = {"Id": "001A", "Name": "Acme Corporation", "Phone": "0000000000"}
    b = {"Id": "001B", "Name": "Acme Corporation", "Phone": "000-000-0000"}

    res = rapid_matcher.evaluate_detailed(a, b, include_explanation=True)

    assert res.match_label != MATCH_LABEL_CONFIRMED
    assert res.confidence_score < 85
    notes = " ".join((res.explanation or {}).get("placeholderSignalsIgnored") or []).lower()
    assert "phone" in notes


def test_placeholder_555_0100_phone_is_ignored():
    a = {"Id": "001A", "Name": "Acme Corporation", "Phone": "555-0100"}
    b = {"Id": "001B", "Name": "Acme Corporation", "Phone": "5550150"}

    res = rapid_matcher.evaluate_detailed(a, b)
    assert res.match_label != MATCH_LABEL_CONFIRMED
    assert res.confidence_score < 85


def test_placeholder_email_pair_is_ignored():
    a = {"Id": "003A", "Name": "Acme Corp", "Email": "test@acme.com"}
    b = {"Id": "003B", "Name": "Acme Corp", "Email": "noreply@acme.com"}

    res = rapid_matcher.evaluate_detailed(a, b)
    assert res.match_label != MATCH_LABEL_CONFIRMED


def test_different_first_name_same_last_name_and_phone_is_hard_conflict():
    a = {"Id": "003A", "FirstName": "John", "LastName": "Smith", "Phone": "+14155550123"}
    b = {"Id": "003B", "FirstName": "Mary", "LastName": "Smith", "Phone": "+14155550123"}

    res = rapid_matcher.evaluate_detailed(
        a, b, include_explanation=True, s_object_type="Contact"
    )

    assert res.has_hard_conflict is True
    assert res.match_label != MATCH_LABEL_CONFIRMED
    assert res.confidence_score <= 49
    assert res.hard_conflict_reasons


def test_nickname_variants_are_not_a_hard_conflict():
    a = {"Id": "003A", "FirstName": "Bill", "LastName": "Smith", "Phone": "+14155550123"}
    b = {"Id": "003B", "FirstName": "William", "LastName": "Smith", "Phone": "+14155550123"}

    res = rapid_matcher.evaluate_detailed(a, b, s_object_type="Contact")
    assert res.has_hard_conflict is False
    assert res.match_label != MATCH_LABEL_NOT_DUPLICATE


def test_shared_generic_website_alone_is_never_confirmed():
    a = {"Id": "001A", "Name": "Zenith Robotics", "Website": "https://facebook.com/zenith"}
    b = {"Id": "001B", "Name": "Quasar Analytics", "Website": "https://facebook.com/quasar"}

    res = rapid_matcher.evaluate_detailed(a, b)
    assert res.match_label != MATCH_LABEL_CONFIRMED
    assert res.confidence_score < 85


def test_custom_object_identifier_conflict_is_hard_conflict():
    describe_meta = {
        "name": "Invoice__c",
        "fields": [
            {"name": "Name", "type": "string", "autoNumber": True, "updateable": False},
            {"name": "Amount__c", "type": "currency", "updateable": True},
        ],
    }
    a = {"Id": "a01A", "Name": "INV-0001", "Amount__c": 100}
    b = {"Id": "a01B", "Name": "INV-0002", "Amount__c": 100}

    res = rapid_matcher.evaluate_detailed(
        a,
        b,
        include_explanation=True,
        describe_meta=describe_meta,
        s_object_type="Invoice__c",
    )
    assert res.has_hard_conflict is True
    assert res.confidence_score <= 49
    assert res.match_label == MATCH_LABEL_NOT_DUPLICATE


def test_bulk_policy_rejects_review_required_cluster_at_high_score():
    from app.execution.bulk_merge_orchestrator import BulkMergeOrchestrator

    class _NoopStore:
        def save_job(self, job):
            pass

        def load_all_jobs(self):
            return []

    class _MemAudit:
        def record_transaction(self, tx):
            pass

    class _Soap:
        async def execute_native_merge(self, **kwargs):
            raise AssertionError("a review_required cluster must never be merged")

    orch = BulkMergeOrchestrator(
        soap_merge_client=_Soap(), audit_store=_MemAudit(), job_store=_NoopStore()
    )
    review_cluster = {
        "matchLabel": "review_required",
        "clusterId": "REV-1",
        "confidenceScore": 96,
        "suggestedMasterId": "M1",
        "records": [{"Id": "M1", "Name": "Acme"}, {"Id": "V1", "Name": "Acme Inc"}],
    }
    confirmed_cluster = {
        "matchLabel": "confirmed",
        "clusterId": "CON-1",
        "confidenceScore": 98,
        "suggestedMasterId": "M2",
        "records": [{"Id": "M2", "Name": "Globex"}, {"Id": "V2", "Name": "Globex"}],
    }
    job = orch.create_job(
        "00D000000000001AAA", "Account", [review_cluster, confirmed_cluster], "AGGRESSIVE_BULK"
    )

    assert [item.cluster_id for item in job.items] == ["CON-1"]
    assert all(item.match_label == "confirmed" for item in job.items)


def test_cluster_label_resolution_fails_closed():
    from app.execution.bulk_merge_orchestrator import _resolve_cluster_match_label

    assert _resolve_cluster_match_label({"clusterId": "X", "confidenceScore": 99}) == "review_required"
    assert _resolve_cluster_match_label(
        {"matchClassification": "CONFIRMED_DUPLICATE", "confidenceScore": 99}
    ) == "confirmed"
    assert _resolve_cluster_match_label(
        {"matchClassification": "CONFIRMED_DUPLICATE", "conflictingFields": ["Phone"]}
    ) == "review_required"


@pytest.mark.anyio
async def test_bulk_merge_requires_scan_id_with_confirmed_clusters():
    from unittest.mock import patch

    import httpx

    from app.main import app
    from app.salesforce.token_storage import oauth_token_storage

    active = oauth_token_storage.get_active_authorization()
    assert active is not None
    active.is_mock = False

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        no_scan = await client.post(
            "/api/bulk-merge/jobs", json={"sObjectType": "Account"}, headers=_headers()
        )
        assert no_scan.status_code == 400, no_scan.text
        assert no_scan.json()["code"] == "SCAN_ID_REQUIRED"

        with (
            patch(
                "app.scanning.job_manager.scan_job_manager.get_job",
                return_value={
                    "scanId": "scan_x",
                    "orgId": "00D000000000001AAA",
                    "state": "COMPLETED",
                    "sObjectType": "Account",
                },
            ),
            patch(
                "app.scanning.job_manager.scan_job_manager.get_all_clusters",
                return_value=[
                    {
                        "matchLabel": "review_required",
                        "clusterId": "R1",
                        "confidenceScore": 99,
                        "records": [{"Id": "001A", "Name": "A"}, {"Id": "001B", "Name": "A"}],
                    }
                ],
            ),
        ):
            only_review = await client.post(
                "/api/bulk-merge/jobs",
                json={"sObjectType": "Account", "scanId": "scan_x"},
                headers=_headers(),
            )
    assert only_review.status_code == 400, only_review.text
    assert only_review.json()["code"] == "NO_CONFIRMED_CLUSTERS"
    assert only_review.json()["excludedReviewRequiredCount"] == 1
