import os
import sys
import tempfile
from pathlib import Path


class Settings:
    HOST: str = "127.0.0.1"
    PORT: int = 8080
    ALLOWED_EXTENSION_ID: str = os.environ.get(
        "DQM_ALLOWED_EXTENSION_ID", "ikjppnacdcbkblmpnlaeaaofmnopgbjk"
    ).strip() or "ikjppnacdcbkblmpnlaeaaofmnopgbjk"
    ALLOWED_ORIGIN: str = f"chrome-extension://{ALLOWED_EXTENSION_ID}"
    NATIVE_HOST_NAME: str = "com.digicloud.salesforce_dqm"

    # Non-native (custom consolidation) merge allowlist. Account/Contact/Lead always use the
    # native SOAP merge; custom objects (*__c) are supported by design. Standard objects that
    # have no native merge (Opportunity, Case, Campaign, Contract, ...) are REFUSED unless the
    # operator explicitly opts them in here (comma-separated, case-insensitive API names).
    CUSTOM_CONSOLIDATION_OBJECTS: str = os.environ.get("DQM_CUSTOM_CONSOLIDATION_OBJECTS", "")

    @property
    def dqm_dir(self) -> Path:
        custom = os.environ.get("DQM_DIR")
        if custom:
            p = Path(custom)
            try:
                p.mkdir(parents=True, exist_ok=True)
                if os.name != "nt":
                    try:
                        os.chmod(p, 0o700)
                    except Exception:
                        pass
                return p
            except Exception:
                pass

        user_home = Path.home()
        target = user_home / ".salesforce-dqm"
        try:
            target.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(target, 0o700)
                except Exception:
                    pass
            test_file = target / ".access_test"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return target
        except Exception:
            # Fallback for sandboxed environments: isolate per UID and restrict to 0o700
            uid_suffix = str(os.getuid()) if hasattr(os, "getuid") else "user"
            tmp_target = Path(tempfile.gettempdir()) / f".salesforce-dqm-{uid_suffix}"
            try:
                tmp_target.mkdir(mode=0o700, parents=True, exist_ok=True)
                if os.name != "nt":
                    os.chmod(tmp_target, 0o700)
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
    def dev_mode(self) -> bool:
        """
        Wave 2 / X-1: mock org fixtures and seeded sample endpoints are development-only.

        Off unless DQM_DEV_MODE=1, so a production install never silently exposes synthetic orgs or
        fixture-backed sample data.
        """
        raw = os.environ.get("DQM_DEV_MODE")
        if raw is None:
            raw = getattr(self, "DQM_DEV_MODE", "")
        return str(raw).strip().lower() in ("1", "true", "yes", "on")

    @property
    def database_path(self) -> Path:
        return self.dqm_dir / "salesforce_dqm.db"

    @property
    def custom_consolidation_allowlist(self) -> frozenset:
        raw = os.environ.get("DQM_CUSTOM_CONSOLIDATION_OBJECTS", self.CUSTOM_CONSOLIDATION_OBJECTS) or ""
        return frozenset(tok.strip().lower() for tok in raw.split(",") if tok.strip())


settings = Settings()
