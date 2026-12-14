import secrets
import time
from typing import Any, Dict, Optional
from app.database.audit_store import persistent_audit_store
from app.salesforce.domain_util import SalesforceDomainUtil, validate_salesforce_instance_url
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage


class DeveloperTestingModeManager:
    def __init__(self, token_storage=None, record_service=None, audit_store=None):
        self.token_storage = token_storage or oauth_token_storage
        self.record_service = record_service or salesforce_record_service
        self.audit_store = audit_store or persistent_audit_store
        # Safe-by-default: approval gate MUST be enforced unless explicitly enabled on a Developer Edition org
        self._enabled: bool = False

    def is_developer_edition(self) -> bool:
        """
        Returns True ONLY when connected to a verified, non-mock Salesforce Developer Edition org.
        Fails closed on invalid/non-HTTPS/non-Salesforce URLs, sandboxes, mock fixtures,
        disconnected sessions, Production orgs, or uncertain classifications.
        """
        active = self.token_storage.get_active_authorization()
        if not active or active.is_mock:
            return False
        if active.is_sandbox is True:
            return False
        try:
            validated_url = validate_salesforce_instance_url(active.instance_url)
        except ValueError:
            return False
        env = (active.environment or "").strip().upper()
        if env != "DEVELOPER":
            return False
        org_type = (getattr(active, "organization_type", "") or "").strip()
        resolved = SalesforceDomainUtil.resolve_authoritative_environment(
            validated_url,
            organization_type=org_type or None,
            is_sandbox=active.is_sandbox,
        )
        return resolved == "DEVELOPER"

    def can_enable(self) -> bool:
        return self.is_developer_edition()

    def is_enabled(self) -> bool:
        return self._enabled and self.can_enable()

    def reset_for_org_switch(self) -> None:
        """Immediately disables Developer Testing Mode whenever active org changes or disconnects."""
        self._enabled = False

    def toggle(self, enable: bool) -> Dict[str, Any]:
        if enable and not self.can_enable():
            self._enabled = False
            raise ValueError(
                "Developer Testing Mode can only be enabled on verified Salesforce Developer Edition orgs. "
                "Production, Sandbox, mock, and disconnected sessions are never permitted to bypass approval."
            )
        self._enabled = bool(enable)
        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else None
        env = (
            SalesforceDomainUtil.resolve_authoritative_environment(
                active.instance_url,
                organization_type=(getattr(active, "organization_type", "") or None),
                is_sandbox=getattr(active, "is_sandbox", None),
            )
            if (active and active.instance_url)
            else (active.environment if active else "DISCONNECTED")
        )

        return {
            "enabled": self.is_enabled(),
            "canEnable": self.can_enable(),
            "orgId": org_id,
            "activeOrgId": org_id,
            "environment": env,
            "message": f"Developer Testing Mode has been {'enabled' if self.is_enabled() else 'disabled'}."
        }

    def get_status(self) -> Dict[str, Any]:
        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else None
        env = (
            SalesforceDomainUtil.resolve_authoritative_environment(
                active.instance_url,
                organization_type=(getattr(active, "organization_type", "") or None),
                is_sandbox=getattr(active, "is_sandbox", None),
            )
            if (active and active.instance_url)
            else (active.environment if active else "DISCONNECTED")
        )
        return {
            "enabled": self.is_enabled(),
            "canEnable": self.can_enable(),
            "orgId": org_id,
            "activeOrgId": org_id,
            "environment": env
        }

    async def direct_update_record(
        self,
        s_object_type: str,
        record_id: str,
        fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        if not self.is_enabled():
            raise PermissionError("Developer Testing Mode must be active to perform direct updates")

        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else "UNKNOWN_ORG"
        tx_id = f"TX-DEV-UPD-{secrets.token_hex(6).upper()}"
        t0 = time.time()

        # Best-effort live pre-update snapshot so audit fieldChanges record accurate oldValue
        live_before: Dict[str, Any] = {}
        try:
            fetched = await self.record_service.get_record(s_object_type, record_id, force_refresh=True)
            if isinstance(fetched, dict):
                live_before = fetched
        except Exception:
            live_before = {}

        field_changes = [
            {
                "fieldName": k,
                "sourceRecordId": record_id,
                "oldValue": live_before.get(k),
                "newValue": v,
                "isOverride": True,
            }
            for k, v in (fields or {}).items()
        ]

        try:
            success = await self.record_service.update_record(s_object_type, record_id, fields)
        except Exception as exc:
            duration_ms = int((time.time() - t0) * 1000)
            try:
                self.audit_store.record_transaction({
                    "transactionId": tx_id,
                    "orgId": org_id,
                    "sObjectType": s_object_type,
                    "masterRecordId": record_id,
                    "duplicateRecordIds": [],
                    "status": "FAILED",
                    "source": "SALESFORCE_LIVE",
                    "isMock": bool(active and active.is_mock),
                    "operationType": "DEV_DIRECT_UPDATE",
                    "errorMessage": str(exc),
                    "durationMs": duration_ms,
                    "fieldChanges": [],
                })
            except Exception:
                pass
            raise

        duration_ms = int((time.time() - t0) * 1000)
        status = "SUCCESS" if success else "FAILED"
        audit_logged = False
        try:
            self.audit_store.record_transaction({
                "transactionId": tx_id,
                "orgId": org_id,
                "sObjectType": s_object_type,
                "masterRecordId": record_id,
                "duplicateRecordIds": [],
                "status": status,
                "source": "SALESFORCE_LIVE",
                "isMock": bool(active and active.is_mock),
                "operationType": "DEV_DIRECT_UPDATE",
                "errorMessage": None if success else "Salesforce update returned unsuccessful",
                "durationMs": duration_ms,
                "fieldChanges": field_changes if success else [],
            })
            audit_logged = True
        except Exception:
            audit_logged = False

        return {
            "status": status,
            "transactionId": tx_id,
            "sObjectType": s_object_type,
            "recordId": record_id,
            "updatedFields": list((fields or {}).keys()),
            "auditLogged": audit_logged,
            "message": f"Record {record_id} updated successfully via Developer Testing Mode"
            if success
            else f"Record {record_id} update returned unsuccessful",
        }


dev_testing_manager = DeveloperTestingModeManager()
