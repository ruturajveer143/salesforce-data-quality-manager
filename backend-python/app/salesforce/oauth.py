import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlencode
import httpx
from app.core.config import settings
from app.salesforce.domain_util import SalesforceDomainUtil
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage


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
    def __init__(self, config: Optional[OAuthConfig] = None, token_storage=None):
        self.config = config or OAuthConfig()
        self.token_storage = token_storage or oauth_token_storage
        self.pending_transactions: Dict[str, Dict] = {}

    def initiate_authorization(
        self,
        environment: Optional[str] = None,
        client_id: Optional[str] = None,
        redirect_uri: Optional[str] = None
    ) -> Dict:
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

        return {
            "transactionId": tx_id,
            "authorizationUrl": auth_url,
            "state": state,
            "codeVerifier": verifier
        }

    async def exchange_authorization_code(
        self,
        transaction_id: str,
        state: str,
        code: str,
        redirect_uri: Optional[str] = None
    ) -> Dict:
        pending = self.pending_transactions.pop(transaction_id, None)
        if not pending:
            raise ValueError("Invalid or expired OAuth transaction. Please restart OAuth flow.")

        if not hmac.compare_digest(state, pending["state"]):
            raise ValueError("OAuth state mismatch. Security verification failed.")

        token_url = self.config.get_token_url(pending["environment"])
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": pending["clientId"],
            "redirect_uri": redirect_uri or pending["redirectUri"],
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
        instance_url = token_data.get("instance_url", "").rstrip("/")
        id_url = token_data.get("id", "")

        # Extract orgId and userId from id url: https://login.salesforce.com/id/{orgId}/{userId}
        org_id = ""
        user_id = ""
        if id_url:
            parts = id_url.rstrip("/").split("/")
            if len(parts) >= 2:
                org_id = parts[-2]
                user_id = parts[-1]

        if not org_id:
            org_id = "00Dak000018GKPAEA4"  # Default fallback if id not present

        env = SalesforceDomainUtil.classify_environment(instance_url)
        auth = OrgAuthorization(org_id, instance_url, env)
        auth.user_id = user_id
        if refresh_token:
            auth.encrypted_refresh_token = self.token_storage.encrypt(refresh_token)
        if access_token:
            auth.set_session_tokens(access_token, 7200)
        auth.token_status = "VALID"
        auth.last_oauth_error = None

        self.token_storage.store_org_authorization(auth)
        self.token_storage.set_active_org_id(org_id)

        return {
            "status": "CONNECTED",
            "orgId": org_id,
            "instanceUrl": instance_url,
            "environment": env,
            "orgName": auth.org_name or "Salesforce Org",
            "tokenIssuedAt": auth.connected_since
        }

    async def refresh_access_token(self, org_id: Optional[str] = None) -> bool:
        auth = self.token_storage.find_org_by_id(org_id) if org_id else self.token_storage.get_active_authorization()
        if not auth:
            return False

        if auth.is_mock:
            return auth.has_valid_access_token()

        decrypted_refresh = self.token_storage.get_decrypted_refresh_token(auth.org_id)
        if not decrypted_refresh:
            auth.token_status = "EXPIRED"
            auth.last_oauth_error = "Missing encrypted Salesforce refresh token. Re-authorization required."
            return False

        token_url = self.config.get_token_url(auth.environment)
        client_id = self.config.client_id or "3MVG9_x.TprExu1.p.9xM"  # Fallback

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
                        auth.set_session_tokens(new_access, 7200)
                        auth.token_status = "VALID"
                        auth.last_oauth_error = None
                        if "instance_url" in data:
                            auth.instance_url = data["instance_url"].rstrip("/")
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
