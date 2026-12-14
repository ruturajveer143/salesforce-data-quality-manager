import json
import os
from typing import Dict, Optional
import httpx
from app.database.audit_store import persistent_audit_store
from app.salesforce.domain_util import validate_salesforce_instance_url, validate_sobject_name
from app.salesforce.oauth import salesforce_oauth_service
from app.salesforce.token_storage import oauth_token_storage


class SalesforceAuditSyncService:
    """
    Synchronizes local SQLite merge audit transactions to an explicitly configured
    Salesforce custom object (env DQM_SALESFORCE_AUDIT_OBJECT).

    Never fabricates synthetic Salesforce record IDs or falsely marks local rows
    as SYNCED without a verified Salesforce REST API 201 Created response.
    Always enforces active-org isolation and fails closed when disconnected.
    """

    def __init__(self, audit_store=None, oauth_service=None, token_storage=None):
        self.audit_store = audit_store or persistent_audit_store
        self.oauth_service = oauth_service or salesforce_oauth_service
        self.token_storage = token_storage or oauth_token_storage

    @staticmethod
    def get_configured_audit_object() -> Optional[str]:
        raw = (os.environ.get("DQM_SALESFORCE_AUDIT_OBJECT") or "").strip()
        if not raw:
            return None
        return validate_sobject_name(raw)

    def _require_live_org(self):
        active = self.token_storage.get_active_authorization()
        if not active or not active.org_id:
            raise PermissionError("NOT_CONNECTED: Salesforce organization is not connected")
        if active.is_mock:
            raise PermissionError("MOCK_ORG_FORBIDDEN: Remote audit sync is forbidden on mock org fixtures")
        return active

    async def _push_transaction_to_salesforce(
        self,
        instance_url: str,
        token: str,
        audit_object: str,
        tx: Dict,
    ) -> str:
        clean_url = validate_salesforce_instance_url(instance_url)
        url = f"{clean_url}/services/data/v60.0/sobjects/{audit_object}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "Name": str(tx.get("transactionId") or "DQM-TX")[:80],
            "Transaction_Id__c": tx.get("transactionId"),
            "Org_Id__c": tx.get("orgId"),
            "SObject_Type__c": tx.get("sObjectType"),
            "Master_Record_Id__c": tx.get("masterRecordId"),
            "Duplicate_Record_Ids__c": json.dumps(tx.get("duplicateRecordIds") or []),
            "Status__c": tx.get("status"),
            "Duration_Ms__c": tx.get("durationMs"),
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code in (200, 201):
                body = resp.json()
                sf_id = str(body.get("id") or "").strip()
                if sf_id:
                    return sf_id
                raise RuntimeError("Salesforce audit create response did not include a record id")
            raise RuntimeError(f"Salesforce audit sync failed (HTTP {resp.status_code}): {resp.text[:300]}")

    async def sync_all_transactions(self) -> Dict:
        active = self._require_live_org()
        audit_obj = self.get_configured_audit_object()
        if not audit_obj:
            return {
                "success": False,
                "status": "NOT_CONFIGURED",
                "code": "REMOTE_SYNC_NOT_CONFIGURED",
                "remoteSyncConfigured": False,
                "orgId": active.org_id,
                "syncedCount": 0,
                "failedCount": 0,
                "error": (
                    "Remote Salesforce audit sync is not configured (set DQM_SALESFORCE_AUDIT_OBJECT "
                    "to a deployed Salesforce custom object API name). Local audit records remain intact."
                ),
                "message": (
                    "Remote Salesforce audit sync is not configured. No records were marked SYNCED; "
                    "all audit transactions remain safely persisted in local SQLite."
                ),
            }

        token = await self.oauth_service.ensure_valid_access_token(active.org_id)
        if not token:
            raise PermissionError("AUTH_EXPIRED: Salesforce access token expired or unavailable")

        txs = self.audit_store.list_transactions(page=1, page_size=100, org_id=active.org_id)
        synced_count = 0
        failed_count = 0
        errors = []

        for t in txs:
            if t.get("salesforceSyncStatus") != "SYNCED":
                tx_id = t["transactionId"]
                try:
                    remote_id = await self._push_transaction_to_salesforce(active.instance_url, token, audit_obj, t)
                    self.audit_store.update_sync_status(tx_id, remote_id, "SYNCED", org_id=active.org_id)
                    synced_count += 1
                except Exception as exc:
                    self.audit_store.update_sync_status(tx_id, "", "SYNC_FAILED", org_id=active.org_id)
                    failed_count += 1
                    errors.append({"transactionId": tx_id, "error": str(exc)})

        overall = "SYNCED" if failed_count == 0 else ("PARTIALLY_SYNCED" if synced_count > 0 else "FAILED")
        return {
            "success": failed_count == 0,
            "status": overall,
            "remoteSyncConfigured": True,
            "orgId": active.org_id,
            "syncedCount": synced_count,
            "failedCount": failed_count,
            "errors": errors,
            "message": f"Synchronized {synced_count} audit transaction(s) to Salesforce"
            + (f" ({failed_count} failed)" if failed_count else "."),
        }

    async def sync_single_transaction(self, tx_id: str) -> Dict:
        active = self._require_live_org()
        tx = self.audit_store.get_transaction(tx_id, org_id=active.org_id)
        if not tx:
            raise KeyError(f"Transaction {tx_id} not found for active org")

        audit_obj = self.get_configured_audit_object()
        if not audit_obj:
            return {
                "success": False,
                "status": "NOT_CONFIGURED",
                "code": "REMOTE_SYNC_NOT_CONFIGURED",
                "remoteSyncConfigured": False,
                "transactionId": tx_id,
                "orgId": active.org_id,
                "remoteLogId": None,
                "salesforceRecordId": None,
                "error": (
                    "Remote Salesforce audit sync is not configured (set DQM_SALESFORCE_AUDIT_OBJECT "
                    "to a deployed Salesforce custom object API name). Transaction remains NOT_SYNCED locally."
                ),
                "message": "Remote Salesforce audit sync is not configured. Transaction remains safely stored locally.",
            }

        token = await self.oauth_service.ensure_valid_access_token(active.org_id)
        if not token:
            raise PermissionError("AUTH_EXPIRED: Salesforce access token expired or unavailable")

        try:
            remote_id = await self._push_transaction_to_salesforce(active.instance_url, token, audit_obj, tx)
            self.audit_store.update_sync_status(tx_id, remote_id, "SYNCED", org_id=active.org_id)
            return {
                "success": True,
                "status": "SYNCED",
                "remoteSyncConfigured": True,
                "transactionId": tx_id,
                "orgId": active.org_id,
                "remoteLogId": remote_id,
                "salesforceRecordId": remote_id,
            }
        except Exception as exc:
            self.audit_store.update_sync_status(tx_id, "", "SYNC_FAILED", org_id=active.org_id)
            return {
                "success": False,
                "status": "FAILED",
                "remoteSyncConfigured": True,
                "transactionId": tx_id,
                "orgId": active.org_id,
                "remoteLogId": None,
                "salesforceRecordId": None,
                "error": str(exc),
                "message": str(exc),
            }


salesforce_audit_sync_service = SalesforceAuditSyncService()
