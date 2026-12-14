import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Dict, Optional
from app.core.config import settings


class AuditSecretManager:
    """
    SEC-11: Cryptographic Key Versioning with HMAC-SHA-256.
    Computes deterministic, one-way pseudonymized hashes of Salesforce Record IDs.
    Output format: 'v<version>:<16-char-hex>' (e.g. 'v1:4a7b9c1d2e3f4a5b').
    """

    def __init__(self, secret_file_path: Optional[Path] = None):
        self.secret_file_path = secret_file_path or settings.audit_keystore_path
        self.versioned_keys: Dict[int, bytes] = {}
        self.active_version: int = 1
        self._load_or_initialize_keystore()

    def _load_or_initialize_keystore(self) -> None:
        try:
            if self.secret_file_path.is_file():
                content = self.secret_file_path.read_text(encoding="utf-8")
                props: Dict[str, str] = {}
                for line in content.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        props[k.strip()] = v.strip()

                if "activeVersion" in props:
                    self.active_version = int(props["activeVersion"])
                    for k, v in props.items():
                        if k.startswith("key.v"):
                            v_num = int(k[len("key.v"):])
                            self.versioned_keys[v_num] = bytes.fromhex(v)
                    if self.active_version in self.versioned_keys:
                        return
        except Exception:
            pass

        # Fresh installation: generate version 1 (32 bytes = 256 bits)
        initial_secret = secrets.token_bytes(32)
        self.versioned_keys[1] = initial_secret
        self.active_version = 1
        self._save_keystore()

    def _save_keystore(self) -> None:
        try:
            self.secret_file_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                "# Salesforce DQM - HMAC Audit Versioned Keystore",
                f"activeVersion={self.active_version}"
            ]
            for v, key_bytes in sorted(self.versioned_keys.items()):
                lines.append(f"key.v{v}={key_bytes.hex()}")

            self.secret_file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            if os.name != "nt":
                try:
                    os.chmod(self.secret_file_path, 0o600)
                except Exception:
                    pass
        except Exception:
            pass

    def compute_hmac_hex(self, record_id: Optional[str], version: Optional[int] = None) -> str:
        if not record_id or not record_id.strip():
            return "empty"

        ver = version or self.active_version
        key = self.versioned_keys.get(ver)
        if not key:
            ver = self.active_version
            key = self.versioned_keys.get(ver)
        if not key:
            raise RuntimeError("Audit HMAC keystore is not initialized; refusing to use an insecure fallback key.")

        h = hmac.new(key, record_id.strip().encode("utf-8"), hashlib.sha256)
        return f"v{ver}:{h.hexdigest()[:16]}"


audit_secret_manager = AuditSecretManager()
