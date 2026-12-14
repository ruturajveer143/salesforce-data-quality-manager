import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple
from app.core.config import settings


def _restrict_keystore_file(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass


def generate_256bit_token() -> str:
    """Generates a secure 256-bit hexadecimal string (64 characters)."""
    return secrets.token_hex(32)


def is_allowed_origin(origin: Optional[str]) -> bool:
    """
    SEC-06: Strict exact Extension ID origin matching for middleware checks.
    Non-browser loopback calls omit Origin; any provided browser Origin MUST match ALLOWED_ORIGIN.
    """
    if not origin:
        return True
    clean = origin.strip().rstrip("/")
    expected = settings.ALLOWED_ORIGIN.rstrip("/")
    return clean == expected


def is_strict_extension_origin(origin: Optional[str]) -> bool:
    """
    Requires an explicit Origin header matching the exact installed Chrome Extension ID.
    Used for extension authentication bootstrap and token rotation endpoints.
    """
    if not origin:
        return False
    clean = origin.strip().rstrip("/")
    expected = settings.ALLOWED_ORIGIN.rstrip("/")
    return clean == expected


class NativeBootstrapAuthManager:
    """
    Zero-Manual-Pairing Security Manager.
    Automatically maintains a 256-bit local bootstrap HMAC key on disk (never exposed to Extension JS)
    and verifies single-use cryptographic assertions issued via Chrome Native Messaging.
    """

    ASSERTION_MAX_SKEW_SECONDS = 30

    def __init__(
        self,
        bootstrap_keystore_path: Optional[Path] = None,
        keystore_path: Optional[Path] = None,
        otp_file_path: Optional[Path] = None,
    ):
        self.bootstrap_keystore_path = bootstrap_keystore_path or settings.bootstrap_keystore_path
        self.keystore_path = keystore_path or settings.pairing_keystore_path
        self.otp_file_path = otp_file_path or settings.otp_file_path

        self.bootstrap_secret: Optional[str] = None
        self.paired_client_secret: Optional[str] = None
        self._used_nonces: Dict[str, float] = {}

        self._load_or_initialize_bootstrap_keystore()
        self._load_or_initialize_legacy_keystore()
        self._remove_legacy_otp_file()

    def _remove_legacy_otp_file(self) -> None:
        try:
            if self.otp_file_path.exists():
                self.otp_file_path.unlink(missing_ok=True)
        except Exception:
            pass

    def _load_or_initialize_bootstrap_keystore(self) -> None:
        try:
            if self.bootstrap_keystore_path.is_file():
                content = self.bootstrap_keystore_path.read_text(encoding="utf-8")
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith("bootstrapSecret="):
                        secret = line.split("=", 1)[1].strip()
                        if len(secret) >= 64:
                            self.bootstrap_secret = secret
                            return
        except Exception:
            pass

        self.bootstrap_secret = generate_256bit_token()
        try:
            self.bootstrap_keystore_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - Automatic Native Messaging Bootstrap Keystore",
                f"# Generated: {datetime.now(timezone.utc).isoformat()}",
                f"extensionId={settings.ALLOWED_EXTENSION_ID}",
                f"bootstrapSecret={self.bootstrap_secret}",
            ]
            self.bootstrap_keystore_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            _restrict_keystore_file(self.bootstrap_keystore_path)
        except Exception:
            pass

    def _load_or_initialize_legacy_keystore(self) -> None:
        """
        Reads existing local client secret if already provisioned for automated test suites.
        Auto-initializes locally on disk only if absent so non-OTP test harnesses work cleanly
        while Chrome Extension relies strictly on Native Messaging HMAC assertions.
        """
        try:
            if self.keystore_path.is_file():
                content = self.keystore_path.read_text(encoding="utf-8")
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith("pairedClientSecret="):
                        secret = line.split("=", 1)[1].strip()
                        if len(secret) >= 64:
                            self.paired_client_secret = secret
                            return
        except Exception:
            pass

        self.paired_client_secret = generate_256bit_token()
        try:
            self.keystore_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - Local Bootstrap Client Keystore",
                f"# Generated: {datetime.now(timezone.utc).isoformat()}",
                f"pairedClientSecret={self.paired_client_secret}",
            ]
            self.keystore_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            _restrict_keystore_file(self.keystore_path)
        except Exception:
            pass

    def create_bootstrap_assertion(self, extension_id: Optional[str] = None) -> Dict[str, object]:
        """Helper used by local Python Native Host and tests to mint an ephemeral single-use assertion."""
        ext_id = (extension_id or settings.ALLOWED_EXTENSION_ID).strip()
        ts = int(time.time())
        nonce = secrets.token_hex(16)
        msg = f"{ext_id}:{ts}:{nonce}".encode("utf-8")
        sig = hmac.new((self.bootstrap_secret or "").encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return {
            "extensionId": ext_id,
            "timestamp": ts,
            "nonce": nonce,
            "signature": sig,
        }

    def _prune_nonces(self, now: float) -> None:
        cutoff = now - (self.ASSERTION_MAX_SKEW_SECONDS * 2)
        stale = [k for k, seen_at in self._used_nonces.items() if seen_at < cutoff]
        for k in stale:
            self._used_nonces.pop(k, None)

    def verify_bootstrap_assertion(self, assertion: Optional[Dict]) -> Tuple[bool, str]:
        if not isinstance(assertion, dict):
            return False, "MISSING_ASSERTION"

        ext_id = str(assertion.get("extensionId") or "").strip()
        nonce = str(assertion.get("nonce") or "").strip()
        signature = str(assertion.get("signature") or "").strip()
        raw_ts = assertion.get("timestamp")

        if ext_id != settings.ALLOWED_EXTENSION_ID:
            return False, "EXTENSION_ID_MISMATCH"

        if not nonce or len(nonce) < 16 or not signature or not self.bootstrap_secret:
            return False, "INVALID_ASSERTION_FIELDS"

        try:
            ts = int(raw_ts)
        except Exception:
            return False, "INVALID_TIMESTAMP"

        now = time.time()
        if abs(now - ts) > self.ASSERTION_MAX_SKEW_SECONDS:
            return False, "ASSERTION_EXPIRED"

        self._prune_nonces(now)
        if nonce in self._used_nonces:
            return False, "NONCE_REPLAY"

        expected = hmac.new(
            self.bootstrap_secret.encode("utf-8"),
            f"{ext_id}:{ts}:{nonce}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected, signature):
            return False, "INVALID_SIGNATURE"

        self._used_nonces[nonce] = now
        return True, "OK"

    def validate_client_secret(self, candidate_secret: Optional[str]) -> bool:
        if not candidate_secret or not self.paired_client_secret:
            return False
        return hmac.compare_digest(candidate_secret.strip(), self.paired_client_secret.strip())

    def is_paired(self) -> bool:
        return bool(self.bootstrap_secret and len(self.bootstrap_secret) >= 64)


class SessionTokenManager:
    DEFAULT_TTL_SECONDS = 900  # 15-minute short-lived session tokens

    def __init__(self, default_ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self.default_ttl_seconds = default_ttl_seconds
        self.active_token: str = generate_256bit_token()
        now = time.time()
        self.token_created_at: float = now
        self.token_expires_at: float = now + default_ttl_seconds
        self.previous_token: Optional[str] = None
        self.previous_token_expiry: float = 0.0

    def validate_token(self, candidate_token: Optional[str]) -> bool:
        if not candidate_token:
            return False
        clean = candidate_token.strip()
        now = time.time()

        if now <= self.token_expires_at and hmac.compare_digest(clean, self.active_token):
            return True

        if self.previous_token and now <= self.previous_token_expiry:
            if hmac.compare_digest(clean, self.previous_token):
                return True

        return False

    def rotate_token(self, grace_period_seconds: int = 60, ttl_seconds: Optional[int] = None) -> str:
        now = time.time()
        ttl = ttl_seconds or self.default_ttl_seconds
        self.previous_token = self.active_token
        self.previous_token_expiry = min(self.token_expires_at, now + grace_period_seconds)
        self.active_token = generate_256bit_token()
        self.token_created_at = now
        self.token_expires_at = now + ttl
        return self.active_token

    def issue_session(self, ttl_seconds: Optional[int] = None) -> Dict[str, object]:
        token = self.rotate_token(grace_period_seconds=30, ttl_seconds=ttl_seconds)
        ttl = ttl_seconds or self.default_ttl_seconds
        return {
            "sessionToken": token,
            "expiresInSeconds": ttl,
            "expiresAt": int(self.token_expires_at),
            "tokenType": "256-bit-hex",
        }


bootstrap_manager = NativeBootstrapAuthManager()
pairing_manager = bootstrap_manager  # Backward alias for existing imports
session_manager = SessionTokenManager()
