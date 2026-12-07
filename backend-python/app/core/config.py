import os
import sys
import tempfile
from pathlib import Path


class Settings:
    HOST: str = "127.0.0.1"
    PORT: int = 8080
    ALLOWED_EXTENSION_ID: str = "ikjppnacdcbkblmpnlaeaaofmnopgbjk"
    ALLOWED_ORIGIN: str = f"chrome-extension://{ALLOWED_EXTENSION_ID}"
    NATIVE_HOST_NAME: str = "com.digicloud.salesforce_dqm"

    @property
    def dqm_dir(self) -> Path:
        custom = os.environ.get("DQM_DIR")
        if custom:
            p = Path(custom)
            try:
                p.mkdir(parents=True, exist_ok=True)
                return p
            except Exception:
                pass

        user_home = Path.home()
        target = user_home / ".salesforce-dqm"
        try:
            target.mkdir(parents=True, exist_ok=True)
            test_file = target / ".access_test"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return target
        except Exception:
            # Fallback for sandboxed environments or restricted user profiles
            tmp_target = Path(tempfile.gettempdir()) / ".salesforce-dqm"
            try:
                tmp_target.mkdir(parents=True, exist_ok=True)
                return tmp_target
            except Exception:
                ws = Path.cwd() / ".salesforce-dqm"
                ws.mkdir(parents=True, exist_ok=True)
                return ws

    @property
    def bootstrap_keystore_path(self) -> Path:
        return self.dqm_dir / "bootstrap-keystore.properties"

    @property
    def pairing_keystore_path(self) -> Path:
        return self.dqm_dir / "pairing-keystore.properties"

    @property
    def otp_file_path(self) -> Path:
        return self.dqm_dir / "current-pairing-otp.txt"

    @property
    def oauth_config_path(self) -> Path:
        return self.dqm_dir / "oauth-config.properties"

    @property
    def oauth_keystore_path(self) -> Path:
        return self.dqm_dir / "oauth-keystore.properties"

    @property
    def oauth_tokens_path(self) -> Path:
        return self.dqm_dir / "oauth-tokens.properties"

    @property
    def audit_keystore_path(self) -> Path:
        return self.dqm_dir / "audit-keystore.properties"

    @property
    def merge_audit_history_path(self) -> Path:
        return self.dqm_dir / "merge-audit-history.json"

    @property
    def operational_events_path(self) -> Path:
        return self.dqm_dir / "operational-events.json"

    @property
    def snapshots_dir(self) -> Path:
        snap = self.dqm_dir / "snapshots"
        try:
            snap.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return snap

    @property
    def database_path(self) -> Path:
        return self.dqm_dir / "salesforce_dqm.db"


settings = Settings()
