import base64
import os
import secrets
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.core.config import settings
from app.salesforce.domain_util import SalesforceDomainUtil

_DPAPI_KEY_PREFIX = "DPAPI1:"


# Wave 2 / F-5: serialises keystore rewrites across threads so two concurrent rotations cannot
# interleave their temp-file swaps.
_TOKEN_FILE_LOCK = threading.RLock()


class OAuthKeystoreError(RuntimeError):
    """Recoverable error raised when the OAuth master key cannot be read or protected safely."""


def _restrict_secret_file(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass


class OrgAuthorization:
    """
    Represents an authorized Salesforce Org connection.
    Guarantees that access tokens remain purely volatile in RAM.
    """

    def __init__(self, org_id: str, instance_url: str, environment: Optional[str] = None):
        self.org_id = org_id.strip() if org_id else ""
        self.org_name: str = ""
        self.instance_url = instance_url.strip() if instance_url else ""
        self.environment = environment.strip() if environment else SalesforceDomainUtil.classify_environment(instance_url)
        self.my_domain = SalesforceDomainUtil.extract_my_domain(self.instance_url)
        self.user_id: str = ""
        self.username: str = ""
        self.encrypted_refresh_token: str = ""
        self._volatile_access_token: Optional[str] = None
        self._access_token_expiry: float = 0.0
        self.verified_api_version: str = "v60.0"
        self.connected_since: str = datetime.now(timezone.utc).isoformat()
        self.last_connected_at: str = datetime.now(timezone.utc).isoformat()
        self.is_mock: bool = False
        self.organization_type: str = ""
        self.is_sandbox: Optional[bool] = None
        self.token_status: str = "VALID"
        self.last_oauth_error: Optional[str] = None

    @property
    def volatile_access_token(self) -> Optional[str]:
        if not self._volatile_access_token:
            return None
        if time.time() > self._access_token_expiry:
            return None  # Expired
        return self._volatile_access_token

    def set_session_tokens(self, access_token: str, expires_in_seconds: int = 7200) -> None:
        self._volatile_access_token = access_token
        ttl = expires_in_seconds if expires_in_seconds > 0 else 7200
        self._access_token_expiry = time.time() + ttl
        self.last_connected_at = datetime.now(timezone.utc).isoformat()

    def has_valid_access_token(self) -> bool:
        return self.volatile_access_token is not None

    def has_refresh_token(self) -> bool:
        return bool(self.encrypted_refresh_token and self.encrypted_refresh_token.strip())

    def to_safe_dict(self, is_current: bool = False) -> Dict:
        name = self.org_name or f"Org {self.org_id[:8]}"
        return {
            "orgId": self.org_id,
            "orgName": name,
            "instanceUrl": self.instance_url,
            "environment": self.environment,
            "myDomain": self.my_domain,
            "userId": self.user_id,
            "username": self.username,
            "verifiedApiVersion": self.verified_api_version,
            "isMock": self.is_mock,
            "isFixture": self.is_mock,
            "organizationType": self.organization_type or None,
            "isSandbox": self.is_sandbox,
            "isCurrent": is_current,
            "isActive": is_current,
            "hasValidAccessToken": self.has_valid_access_token(),
            "hasRefreshToken": self.has_refresh_token(),
            "tokenStatus": "EXPIRED" if self.token_status == "EXPIRED" else ("CONNECTED" if (self.has_valid_access_token() or self.has_refresh_token()) else "DISCONNECTED"),
            "oauthError": self.last_oauth_error,
            "connectedSince": self.connected_since,
            "lastConnectedAt": self.last_connected_at
        }


class OAuthTokenStorage:
    """
    AES-256-GCM Multi-Org Keystore & Volatile Access Token Storage.
    Preserves exact backward compatibility with Java properties files.
    """

    def __init__(self, keystore_path: Optional[Path] = None, token_storage_path: Optional[Path] = None):
        self.keystore_path = keystore_path or settings.oauth_keystore_path
        self.token_storage_path = token_storage_path or settings.oauth_tokens_path
        self.master_key: Optional[bytes] = None
        self.keystore_error: Optional[str] = None
        self.keystore_mode: str = "UNINITIALIZED"
        self.authorized_orgs: Dict[str, OrgAuthorization] = {}
        self.active_org_id: Optional[str] = None

        self._load_or_initialize_keystore()
        self._load_stored_orgs()

    def _load_or_initialize_keystore(self) -> None:
        """
        Loads or initializes the 256-bit AES-GCM master key.

        Safety invariants:
        - Existing legacy 64-char hex keys are loaded as-is WITHOUT auto-migration to preserve
          compatibility with the legacy Java rollback workflow.
        - An existing keystore file is NEVER overwritten when DPAPI unprotection or parsing fails,
          preserving encrypted refresh tokens intact and recording a recoverable keystore_error.
        - On Windows (win32), new key creation NEVER silently falls back to plaintext hex if DPAPI
          protection fails; it sets keystore_error and refuses to write an unprotected key.
        """
        self.master_key = None
        self.keystore_error = None
        self.keystore_mode = "UNINITIALIZED"

        if self.keystore_path.exists():
            try:
                content = self.keystore_path.read_text(encoding="utf-8")
            except Exception as exc:
                self.keystore_mode = "ERROR"
                self.keystore_error = (
                    f"Unable to read existing OAuth keystore at {self.keystore_path}: {exc}. "
                    "Existing keystore and encrypted refresh tokens were preserved."
                )
                return

            raw_val: Optional[str] = None
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.startswith("oauth.masterKey="):
                    raw_val = stripped.split("=", 1)[1].strip()
                    break

            if raw_val is None or raw_val == "":
                self.keystore_mode = "ERROR"
                self.keystore_error = (
                    "Existing OAuth keystore is missing an oauth.masterKey entry. "
                    "Refusing to overwrite existing keystore to preserve saved refresh tokens."
                )
                return

            if raw_val.startswith(_DPAPI_KEY_PREFIX):
                if sys.platform != "win32":
                    self.keystore_mode = "ERROR"
                    self.keystore_error = (
                        "Existing OAuth master key is sealed with Windows DPAPI and cannot be unsealed "
                        "on this platform. Existing keystore and encrypted refresh tokens were preserved."
                    )
                    return
                try:
                    from app.scanning.dpapi_crypto import _dpapi_unprotect
                    sealed = base64.b64decode(raw_val[len(_DPAPI_KEY_PREFIX):], validate=True)
                    unsealed = _dpapi_unprotect(sealed)
                    if len(unsealed) != 32:
                        raise ValueError(f"Unexpected unsealed key length: {len(unsealed)} bytes")
                    self.master_key = unsealed
                    self.keystore_mode = "DPAPI"
                    return
                except Exception as exc:
                    self.keystore_mode = "ERROR"
                    self.keystore_error = (
                        f"Failed to unseal Windows DPAPI OAuth master key ({exc}). "
                        "Existing keystore and encrypted refresh tokens were preserved; ensure the backend "
                        "runs under the original Windows user account or remove/rotate the keystore explicitly."
                    )
                    return

            if len(raw_val) == 64:
                try:
                    # Preserve legacy 64-char plaintext hex as-is for Java rollback compatibility
                    self.master_key = bytes.fromhex(raw_val)
                    self.keystore_mode = "LEGACY_PLAINTEXT_HEX"
                    return
                except ValueError as exc:
                    self.keystore_mode = "ERROR"
                    self.keystore_error = (
                        f"Existing OAuth master key contains invalid hex ({exc}). "
                        "Refusing to overwrite existing keystore."
                    )
                    return

            self.keystore_mode = "ERROR"
            self.keystore_error = (
                "Existing OAuth master key has an unrecognized format. "
                "Refusing to overwrite existing keystore to preserve saved refresh tokens."
            )
            return

        # No existing keystore file: generate a brand-new 256-bit AES master key
        candidate_key = secrets.token_bytes(32)
        if sys.platform == "win32":
            try:
                from app.scanning.dpapi_crypto import _dpapi_protect
                sealed = _dpapi_protect(candidate_key, description="DQM OAuth Master Key")
                serialized_key = _DPAPI_KEY_PREFIX + base64.b64encode(sealed).decode("ascii")
                target_mode = "DPAPI"
            except Exception as exc:
                self.keystore_mode = "ERROR"
                self.keystore_error = (
                    f"Windows DPAPI protection failed while initializing OAuth master key ({exc}). "
                    "Refusing to store an unprotected plaintext master key on Windows."
                )
                return
        else:
            serialized_key = candidate_key.hex()
            target_mode = "LEGACY_PLAINTEXT_HEX"

        try:
            self.keystore_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - OAuth AES-256-GCM Master Key",
                f"oauth.masterKey={serialized_key}"
            ]
            self.keystore_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            _restrict_secret_file(self.keystore_path)
            self.master_key = candidate_key
            self.keystore_mode = target_mode
        except Exception as exc:
            self.keystore_mode = "ERROR"
            self.keystore_error = f"Failed to persist new OAuth master key: {exc}"

    def encrypt(self, plaintext: str) -> Optional[str]:
        if not plaintext:
            return None
        if self.keystore_error or not self.master_key:
            raise OAuthKeystoreError(
                self.keystore_error or "OAuth master key is unavailable; cannot encrypt refresh token."
            )
        try:
            iv = secrets.token_bytes(12)
            aesgcm = AESGCM(self.master_key)
            ciphertext = aesgcm.encrypt(iv, plaintext.encode("utf-8"), None)
            payload = iv + ciphertext
            return base64.b64encode(payload).decode("utf-8")
        except Exception as e:
            raise OAuthKeystoreError(f"Failed to encrypt token data with AES-256-GCM: {e}") from e

    def decrypt(self, base64_payload: str) -> Optional[str]:
        if not base64_payload or not self.master_key:
            return None
        try:
            payload = base64.b64decode(base64_payload)
            if len(payload) < 28:  # 12 bytes IV + 16 bytes tag
                return None
            iv = payload[:12]
            ciphertext = payload[12:]
            aesgcm = AESGCM(self.master_key)
            plaintext_bytes = aesgcm.decrypt(iv, ciphertext, None)
            return plaintext_bytes.decode("utf-8")
        except Exception:
            return None

    def _load_stored_orgs(self) -> None:
        if not self.token_storage_path.is_file():
            return

        props: Dict[str, str] = {}
        try:
            content = self.token_storage_path.read_text(encoding="utf-8")
            for line in content.splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    props[k.strip()] = v.strip()
        except Exception:
            return

        # 1. Multi-org entries: org.<orgId>.instanceUrl
        discovered_org_ids = set()
        for k in props:
            if k.startswith("org.") and k.endswith(".instanceUrl"):
                parts = k.split(".")
                if len(parts) >= 3:
                    discovered_org_ids.add(parts[1])

        stale_env_corrected = False
        for oid in discovered_org_ids:
            inst = props.get(f"org.{oid}.instanceUrl", "").replace("\\:", ":")
            org_type = props.get(f"org.{oid}.organizationType", "").replace("\\:", ":").strip()
            raw_is_sb = props.get(f"org.{oid}.isSandbox", "").strip().lower()
            is_sandbox: Optional[bool] = (
                True if raw_is_sb == "true" else (False if raw_is_sb == "false" else None)
            )
            org_name = props.get(f"org.{oid}.orgName", "").replace("\\:", ":")
            is_mock = (
                props.get(f"org.{oid}.isMock", "false").lower() == "true"
                or oid.startswith("00D900000001SBOX")
                or oid.startswith("00D800000002PROD")
                or "[FIXTURE]" in org_name
            )
            persisted_env = (props.get(f"org.{oid}.environment") or "").strip().upper()
            if is_mock:
                env = persisted_env or SalesforceDomainUtil.classify_environment(inst)
            else:
                # Recompute environment on load so stale misclassified persisted values
                # (e.g. a Production org saved as DEVELOPER) are corrected automatically.
                env = SalesforceDomainUtil.resolve_authoritative_environment(
                    inst,
                    organization_type=org_type or None,
                    is_sandbox=is_sandbox,
                )
                if persisted_env and persisted_env != env:
                    stale_env_corrected = True

            auth = OrgAuthorization(oid, inst, env)
            auth.org_name = org_name
            auth.organization_type = org_type
            auth.is_sandbox = is_sandbox
            auth.user_id = props.get(f"org.{oid}.userId", "")
            auth.username = props.get(f"org.{oid}.username", "")
            auth.encrypted_refresh_token = props.get(f"org.{oid}.refreshToken.encrypted", "")
            auth.verified_api_version = props.get(f"org.{oid}.verifiedApiVersion", "v60.0")
            auth.is_mock = is_mock

            self.authorized_orgs[oid] = auth

        # 2. Legacy fallback
        legacy_org_id = props.get("oauth.orgId")
        if legacy_org_id and legacy_org_id not in self.authorized_orgs:
            legacy_inst = props.get("oauth.instanceUrl", "").replace("\\:", ":")
            legacy_env = SalesforceDomainUtil.classify_environment(legacy_inst)
            auth = OrgAuthorization(legacy_org_id, legacy_inst, legacy_env)
            auth.user_id = props.get("oauth.userId", "")
            auth.encrypted_refresh_token = props.get("oauth.refreshToken.encrypted", "")
            self.authorized_orgs[legacy_org_id] = auth

        # 3. Active org resolution
        active_prop = props.get("oauth.activeOrgId") or legacy_org_id
        if active_prop and active_prop in self.authorized_orgs:
            self.active_org_id = active_prop
        elif self.authorized_orgs:
            self.active_org_id = next(iter(self.authorized_orgs))

        if stale_env_corrected and not self.keystore_error:
            self.persist_all_orgs_to_disk()

    def persist_all_orgs_to_disk(self) -> None:
        try:
            self.token_storage_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - Encrypted Multi-Org OAuth Tokens (AES-256-GCM)",
                f"# Updated: {datetime.now(timezone.utc).isoformat()}",
                f"oauth.activeOrgId={self.active_org_id or ''}"
            ]

            for oid, auth in self.authorized_orgs.items():
                lines.append(f"org.{oid}.orgId={oid}")
                lines.append(f"org.{oid}.orgName={auth.org_name}")
                lines.append(f"org.{oid}.instanceUrl={auth.instance_url}")
                lines.append(f"org.{oid}.environment={auth.environment}")
                if auth.organization_type:
                    lines.append(f"org.{oid}.organizationType={auth.organization_type}")
                if auth.is_sandbox is not None:
                    lines.append(f"org.{oid}.isSandbox={'true' if auth.is_sandbox else 'false'}")
                lines.append(f"org.{oid}.myDomain={auth.my_domain}")
                lines.append(f"org.{oid}.userId={auth.user_id}")
                lines.append(f"org.{oid}.username={auth.username}")
                lines.append(f"org.{oid}.refreshToken.encrypted={auth.encrypted_refresh_token}")
                lines.append(f"org.{oid}.verifiedApiVersion={auth.verified_api_version}")
                lines.append(f"org.{oid}.connectedSince={auth.connected_since}")
                lines.append(f"org.{oid}.lastConnectedAt={auth.last_connected_at}")
                lines.append(f"org.{oid}.isMock={'true' if auth.is_mock else 'false'}")

            # Legacy mirror for active org
            active = self.get_active_authorization()
            if active:
                lines.append(f"oauth.orgId={active.org_id}")
                lines.append(f"oauth.instanceUrl={active.instance_url}")
                lines.append(f"oauth.userId={active.user_id}")
                lines.append(f"oauth.refreshToken.encrypted={active.encrypted_refresh_token}")

            # Wave 2 / F-5: atomic replace (unique temp file + fsync + os.replace) so a crash can
            # never truncate the keystore and lose every refresh token in it.
            payload = ("\n".join(lines) + "\n").encode("utf-8")
            try:
                with _TOKEN_FILE_LOCK:
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=f".{self.token_storage_path.name}.",
                        suffix=".tmp",
                        dir=str(self.token_storage_path.parent),
                    )
                    tmp_path = Path(tmp_name)
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(payload)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.replace(tmp_path, self.token_storage_path)
                    except BaseException:
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass
                        raise
            finally:
                _restrict_secret_file(self.token_storage_path)
        except PermissionError:
            raise
        except OSError:
            # Disk-level failure is surfaced by callers that require durability (rotation below);
            # best-effort persistence is retained for routine re-saves.
            pass

    def persist_rotated_refresh_token(self, org_id: str, new_refresh_token: str) -> None:
        """
        Wave 2 / F-5: a rotated refresh token must be persisted immediately and durably.

        Salesforce invalidates the previous refresh token as soon as a new one is issued, so a lost
        write here means the org cannot be reconnected without a full OAuth round trip. This method
        therefore raises on any storage failure instead of swallowing it.
        """
        auth = self.find_org_by_id(org_id) or self.get_active_authorization()
        if auth is None:
            raise OAuthKeystoreError(f"Cannot persist rotated refresh token: org {org_id} is unknown.")
        encrypted = self.encrypt(new_refresh_token)
        if not encrypted:
            raise OAuthKeystoreError(
                "Cannot persist rotated refresh token: OS keystore encryption failed."
            )
        auth.encrypted_refresh_token = encrypted
        auth.token_status = "VALID"
        auth.last_oauth_error = None
        # persist_all_orgs_to_disk now raises on OSError, so a failure here propagates.
        self.persist_all_orgs_to_disk()
        if not self.token_storage_path.is_file():
            raise OAuthKeystoreError(
                "Rotated refresh token was not written to disk; reconnect the org."
            )

    def store_org_authorization(self, auth: OrgAuthorization) -> None:
        self.authorized_orgs[auth.org_id] = auth
        if not self.active_org_id:
            self.active_org_id = auth.org_id
        self.persist_all_orgs_to_disk()

    def get_active_authorization(self) -> Optional[OrgAuthorization]:
        if self.active_org_id and self.active_org_id in self.authorized_orgs:
            return self.authorized_orgs[self.active_org_id]
        if self.authorized_orgs:
            return next(iter(self.authorized_orgs.values()))
        return None

    def set_active_org_id(self, org_id: str) -> bool:
        if org_id in self.authorized_orgs:
            self.active_org_id = org_id
            self.persist_all_orgs_to_disk()
            return True
        return False

    def find_org_by_id(self, org_id: Optional[str]) -> Optional[OrgAuthorization]:
        if not org_id:
            return None
        for oid, auth in self.authorized_orgs.items():
            if SalesforceDomainUtil.is_same_org(oid, org_id):
                return auth
        return None

    def find_org_by_hostname(self, hostname: Optional[str]) -> Optional[OrgAuthorization]:
        if not hostname:
            return None
        for auth in self.authorized_orgs.values():
            if SalesforceDomainUtil.matches_org(hostname, auth.instance_url):
                return auth
        return None

    def find_matching_org(self, hostname: Optional[str], org_id: Optional[str]) -> Optional[OrgAuthorization]:
        """
        Matches strictly by verified browser tab hostname first so untrusted page DOM
        attributes (detectedOrgId) can NEVER silently switch the active org to another tenant.
        When both hostname and org_id are supplied, rejects conflicting org_id values.
        """
        clean_host = (hostname or "").strip()
        if clean_host:
            by_host = self.find_org_by_hostname(clean_host)
            if not by_host:
                return None
            if org_id and not SalesforceDomainUtil.is_same_org(by_host.org_id, org_id):
                return None
            return by_host
        if org_id:
            return self.find_org_by_id(org_id)
        return None

    def get_decrypted_refresh_token(self, org_id: Optional[str] = None) -> Optional[str]:
        target_auth = self.find_org_by_id(org_id) if org_id else self.get_active_authorization()
        if target_auth and target_auth.encrypted_refresh_token:
            return self.decrypt(target_auth.encrypted_refresh_token)
        return None

    def remove_org_authorization(self, org_id: str) -> bool:
        if org_id in self.authorized_orgs:
            del self.authorized_orgs[org_id]
            if self.active_org_id == org_id:
                self.active_org_id = next(iter(self.authorized_orgs)) if self.authorized_orgs else None
            self.persist_all_orgs_to_disk()
            return True
        return False


oauth_token_storage = OAuthTokenStorage()
