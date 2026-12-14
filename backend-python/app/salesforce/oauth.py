import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlencode, urlparse
import httpx
from app.core.config import settings
from app.salesforce.domain_util import (
    SalesforceDomainUtil,
    is_valid_salesforce_host,
    validate_salesforce_instance_url,
    validate_sf_id,
)
from app.salesforce.token_storage import OAuthKeystoreError, OrgAuthorization, oauth_token_storage


class OAuthConfig:
    DEFAULT_REDIRECT_URI = "https://ikjppnacdcbkblmpnlaeaaofmnopgbjk.chromiumapp.org/"
    DEFAULT_SCOPES = "api refresh_token offline_access"
    PROD_LOGIN_URL = "https://login.salesforce.com"
    SANDBOX_LOGIN_URL = "https://test.salesforce.com"

    def __init__(self, config_file_path: Optional[Path] = None):
        self.config_file_path = config_file_path or settings.oauth_config_path
        self.client_id: str = ""
        self.login_env: str = "PRODUCTION"
        self.redirect_uri: str = self.DEFAULT_REDIRECT_URI
        self.scopes: str = self.DEFAULT_SCOPES
        self.load_configuration()

    def load_configuration(self) -> None:
        if self.config_file_path.is_file():
            try:
                content = self.config_file_path.read_text(encoding="utf-8")
                for line in content.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().replace("\\:", ":")
                        if k == "oauth.clientId":
                            self.client_id = v
                        elif k == "oauth.loginEnv":
                            self.login_env = v
                        elif k == "oauth.redirectUri":
                            self.redirect_uri = v
                        elif k == "oauth.scopes":
                            self.scopes = v
            except Exception:
                pass

    def save_configuration(self) -> None:
        try:
            self.config_file_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - OAuth 2.0 PKCE Configuration (Public Client)",
                f"oauth.clientId={self.client_id}",
                f"oauth.loginEnv={self.login_env}",
                f"oauth.redirectUri={self.redirect_uri}",
                f"oauth.scopes={self.scopes}"
            ]
            self.config_file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            if os.name != "nt":
                try:
                    os.chmod(self.config_file_path, 0o600)
                except Exception:
                    pass
        except Exception:
            pass

    def get_login_base_url(self, environment: Optional[str] = None) -> str:
        env = environment or self.login_env
        if env and "SANDBOX" in env.upper():
            return self.SANDBOX_LOGIN_URL
        return self.PROD_LOGIN_URL

    def get_authorize_url(self, environment: Optional[str] = None) -> str:
        return f"{self.get_login_base_url(environment)}/services/oauth2/authorize"

    def get_token_url(self, environment: Optional[str] = None) -> str:
        return f"{self.get_login_base_url(environment)}/services/oauth2/token"


class PkceUtil:
    @staticmethod
    def generate_code_verifier() -> str:
        token_bytes = secrets.token_bytes(64)
        return base64.urlsafe_b64encode(token_bytes).decode("utf-8").rstrip("=")

    @staticmethod
    def generate_code_challenge(verifier: str) -> str:
        sha = hashlib.sha256(verifier.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(sha).decode("utf-8").rstrip("=")


class SalesforceOAuthService:
    TRANSACTION_TTL_SECONDS = 600  # 10-minute PKCE transaction expiry

    def __init__(self, config: Optional[OAuthConfig] = None, token_storage=None):
        self.config = config or OAuthConfig()
        self.token_storage = token_storage or oauth_token_storage
        self.pending_transactions: Dict[str, Dict] = {}

    def _prune_expired_transactions(self, now: Optional[float] = None) -> None:
        current = now if now is not None else time.time()
        cutoff = current - self.TRANSACTION_TTL_SECONDS
        expired = [
            tx_id
            for tx_id, data in self.pending_transactions.items()
            if float(data.get("createdAt") or 0.0) < cutoff
        ]
        for tx_id in expired:
            self.pending_transactions.pop(tx_id, None)

    def initiate_authorization(
        self,
        environment: Optional[str] = None,
        client_id: Optional[str] = None,
        redirect_uri: Optional[str] = None
    ) -> Dict:
        self._prune_expired_transactions()
        effective_client_id = client_id or self.config.client_id
        if not effective_client_id:
            raise ValueError("Salesforce Connected App Consumer Key (clientId) is required.")

        effective_env = environment or self.config.login_env
        effective_redirect = redirect_uri or self.config.redirect_uri or OAuthConfig.DEFAULT_REDIRECT_URI

        tx_id = secrets.token_hex(16)
        state = secrets.token_hex(16)
        verifier = PkceUtil.generate_code_verifier()
        challenge = PkceUtil.generate_code_challenge(verifier)

        self.pending_transactions[tx_id] = {
            "transactionId": tx_id,
            "state": state,
            "codeVerifier": verifier,
            "environment": effective_env,
            "clientId": effective_client_id,
            "redirectUri": effective_redirect,
            "createdAt": time.time()
        }

        query_params = {
            "response_type": "code",
            "client_id": effective_client_id,
            "redirect_uri": effective_redirect,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "scope": self.config.scopes,
            "prompt": "login consent"
        }

        auth_url = f"{self.config.get_authorize_url(effective_env)}?{urlencode(query_params)}"

        # Keep PKCE codeVerifier strictly server-side; never expose it in API responses
        return {
            "transactionId": tx_id,
            "authorizationUrl": auth_url,
            "state": state,
            "expiresInSeconds": self.TRANSACTION_TTL_SECONDS,
        }

    async def exchange_authorization_code(
        self,
        transaction_id: str,
        state: str,
        code: str,
        redirect_uri: Optional[str] = None
    ) -> Dict:
        now = time.time()
        self._prune_expired_transactions(now)
        pending = self.pending_transactions.pop(transaction_id, None)
        if not pending:
            raise ValueError("Invalid or expired OAuth transaction. Please restart OAuth flow.")

        if (now - float(pending.get("createdAt") or 0.0)) > self.TRANSACTION_TTL_SECONDS:
            raise ValueError("Expired OAuth transaction. Please restart OAuth flow.")

        if not hmac.compare_digest(state, pending["state"]):
            raise ValueError("OAuth state mismatch. Security verification failed.")

        expected_redirect = pending["redirectUri"]
        if redirect_uri and redirect_uri.strip() != expected_redirect:
            raise ValueError("OAuth redirect_uri mismatch with initiated transaction.")

        token_url = self.config.get_token_url(pending["environment"])
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": pending["clientId"],
            "redirect_uri": expected_redirect,
            "code_verifier": pending["codeVerifier"]
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(token_url, data=payload)
            if resp.status_code != 200:
                err_text = resp.text
                try:
                    err_json = resp.json()
                    err_desc = err_json.get("error_description") or err_json.get("error")
                    if err_desc:
                        err_text = err_desc
                except Exception:
                    pass
                raise RuntimeError(f"Salesforce OAuth token exchange failed (HTTP {resp.status_code}): {err_text}")

            token_data = resp.json()

        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        instance_url = validate_salesforce_instance_url(token_data.get("instance_url"))
        id_url = str(token_data.get("id") or "").strip()

        # Extract orgId and userId from verified HTTPS Salesforce id URL:
        # https://login.salesforce.com/id/{orgId}/{userId}
        org_id = ""
        user_id = ""
        if id_url:
            parsed_id = urlparse(id_url)
            if (parsed_id.scheme or "").lower() != "https" or not is_valid_salesforce_host(parsed_id.hostname):
                raise ValueError("Untrusted Salesforce identity URL returned in OAuth token response.")
            parts = parsed_id.path.rstrip("/").split("/")
            if len(parts) >= 2:
                org_id = parts[-2]
                user_id = parts[-1]

        if not org_id:
            raise RuntimeError(
                "Salesforce OAuth token response did not include a valid Organization ID in the identity URL."
            )
        org_id = validate_sf_id(org_id, "orgId")

        # Best-effort authoritative Organization metadata lookup (OrganizationType & IsSandbox)
        org_name = ""
        organization_type = ""
        is_sandbox: Optional[bool] = None
        if access_token:
            org_meta = await self._fetch_authoritative_org_metadata(instance_url, access_token)
            if org_meta:
                org_name = str(org_meta.get("Name") or "").strip()
                organization_type = str(org_meta.get("OrganizationType") or "").strip()
                if "IsSandbox" in org_meta and org_meta["IsSandbox"] is not None:
                    is_sandbox = bool(org_meta["IsSandbox"])

        env = SalesforceDomainUtil.resolve_authoritative_environment(
            instance_url,
            organization_type=organization_type or None,
            is_sandbox=is_sandbox,
        )
        auth = OrgAuthorization(org_id, instance_url, env)
        auth.org_name = org_name
        auth.organization_type = organization_type
        auth.is_sandbox = is_sandbox
        auth.user_id = user_id
        if refresh_token:
            # Raises recoverable OAuthKeystoreError if DPAPI keystore failed (never destroys existing keystore)
            auth.encrypted_refresh_token = self.token_storage.encrypt(refresh_token) or ""
        if access_token:
            auth.set_session_tokens(access_token, 7200)
        auth.token_status = "VALID"
        auth.last_oauth_error = None

        prev_org = self.token_storage.active_org_id
        self.token_storage.store_org_authorization(auth)
        self.token_storage.set_active_org_id(org_id)
        if prev_org != org_id:
            try:
                from app.execution.dev_testing import dev_testing_manager
                dev_testing_manager.reset_for_org_switch()
            except Exception:
                pass

        return {
            "status": "CONNECTED",
            "orgId": org_id,
            "instanceUrl": instance_url,
            "environment": env,
            "organizationType": organization_type or None,
            "isSandbox": is_sandbox,
            "orgName": auth.org_name or "Salesforce Org",
            "tokenIssuedAt": auth.connected_since
        }

    async def _fetch_authoritative_org_metadata(
        self,
        instance_url: str,
        access_token: str,
    ) -> Optional[Dict]:
        """Queries Salesforce Organization (OrganizationType, IsSandbox, Name) best-effort."""
        soql = "SELECT Id, Name, OrganizationType, IsSandbox FROM Organization LIMIT 1"
        url = f"{instance_url}/services/data/v60.0/query?{urlencode({'q': soql})}"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    records = resp.json().get("records") or []
                    if records and isinstance(records[0], dict):
                        return records[0]
        except Exception:
            pass
        return None

    async def refresh_access_token(self, org_id: Optional[str] = None) -> bool:
        auth = self.token_storage.find_org_by_id(org_id) if org_id else self.token_storage.get_active_authorization()
        if not auth:
            return False

        if auth.is_mock:
            return auth.has_valid_access_token()

        if getattr(self.token_storage, "keystore_error", None):
            # Preserve encrypted_refresh_token intact and surface clear recoverable keystore error
            auth.last_oauth_error = self.token_storage.keystore_error
            return False

        decrypted_refresh = self.token_storage.get_decrypted_refresh_token(auth.org_id)
        if not decrypted_refresh:
            auth.token_status = "EXPIRED"
            auth.last_oauth_error = "Missing encrypted Salesforce refresh token. Re-authorization required."
            return False

        token_url = self.config.get_token_url(auth.environment)
        client_id = (self.config.client_id or "").strip()
        if not client_id:
            auth.last_oauth_error = (
                "OAuth Consumer Key (clientId) is not configured. Save your Connected App clientId before refreshing."
            )
            return False

        payload = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": decrypted_refresh
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(token_url, data=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    new_access = data.get("access_token")
                    if new_access:
                        if data.get("instance_url"):
                            try:
                                validated_url = validate_salesforce_instance_url(data["instance_url"])
                            except ValueError as ve:
                                auth.last_oauth_error = f"Rejected untrusted instance_url from refresh response: {ve}"
                                return False
                            auth.instance_url = validated_url
                            auth.my_domain = SalesforceDomainUtil.extract_my_domain(validated_url)
                            auth.environment = SalesforceDomainUtil.resolve_authoritative_environment(
                                validated_url,
                                organization_type=auth.organization_type or None,
                                is_sandbox=auth.is_sandbox,
                            )
                        auth.set_session_tokens(new_access, 7200)
                        auth.token_status = "VALID"
                        auth.last_oauth_error = None
                        # Wave 2 / F-5: a rotated refresh token invalidates the old one immediately,
                        # so it is persisted durably (atomic temp-file + os.replace) BEFORE returning.
                        rotated = data.get("refresh_token")
                        if rotated and str(rotated).strip() and str(rotated) != decrypted_refresh:
                            try:
                                self.token_storage.persist_rotated_refresh_token(auth.org_id, str(rotated))
                            except Exception as rotate_exc:  # noqa: BLE001
                                # The session itself is still usable, but the operator must know the
                                # rotated credential was not stored durably.
                                auth.last_oauth_error = (
                                    f"Rotated refresh token could not be persisted: {rotate_exc}"
                                )
                        else:
                            self.token_storage.persist_all_orgs_to_disk()
                        return True
                elif resp.status_code in (400, 401):
                    err_desc = "Saved Salesforce OAuth session expired or was revoked."
                    try:
                        err_json = resp.json()
                        err_desc = err_json.get("error_description") or err_json.get("error") or err_desc
                    except Exception:
                        pass
                    auth._volatile_access_token = None
                    auth._access_token_expiry = 0.0
                    auth.token_status = "EXPIRED"
                    auth.last_oauth_error = err_desc
                    return False
        except Exception as exc:
            # Preserve refresh token on transient network error
            auth.last_oauth_error = f"Transient OAuth refresh network error: {exc}"
        return False

    async def ensure_valid_access_token(self, org_id: Optional[str] = None) -> Optional[str]:
        auth = self.token_storage.find_org_by_id(org_id) if org_id else self.token_storage.get_active_authorization()
        if not auth:
            return None

        if auth.has_valid_access_token():
            return auth.volatile_access_token

        # Try refresh
        if auth.has_refresh_token():
            success = await self.refresh_access_token(auth.org_id)
            if success:
                return auth.volatile_access_token

        return None


salesforce_oauth_service = SalesforceOAuthService()
