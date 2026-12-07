"""Per-scan AES-256-GCM encryption with Windows DPAPI key protection."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import pickle
import secrets
import sys
import zlib
from pathlib import Path
from typing import Any, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _dpapi_protect(raw_bytes: bytes, entropy_bytes: Optional[bytes] = None, description: str = "DQM Scan Key") -> bytes:
    """Protects key material using Windows DPAPI (CryptProtectData) for the current Windows user."""
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI is only available on Windows hosts.")

    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    in_buf = (ctypes.c_ubyte * len(raw_bytes))(*raw_bytes)
    in_blob = DATA_BLOB(len(raw_bytes), in_buf)

    ent_ptr = None
    if entropy_bytes:
        ent_buf = (ctypes.c_ubyte * len(entropy_bytes))(*entropy_bytes)
        ent_blob = DATA_BLOB(len(entropy_bytes), ent_buf)
        ent_ptr = ctypes.byref(ent_blob)

    out_blob = DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        description,
        ent_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.GetLastError()
        raise OSError(f"CryptProtectData failed with Win32 error {err}")
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(protected_bytes: bytes, entropy_bytes: Optional[bytes] = None) -> bytes:
    """Unprotects key material previously sealed with Windows DPAPI (CryptUnprotectData)."""
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI is only available on Windows hosts.")

    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    in_buf = (ctypes.c_ubyte * len(protected_bytes))(*protected_bytes)
    in_blob = DATA_BLOB(len(protected_bytes), in_buf)

    ent_ptr = None
    if entropy_bytes:
        ent_buf = (ctypes.c_ubyte * len(entropy_bytes))(*entropy_bytes)
        ent_blob = DATA_BLOB(len(entropy_bytes), ent_buf)
        ent_ptr = ctypes.byref(ent_blob)

    out_blob = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ent_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.GetLastError()
        raise OSError(f"CryptUnprotectData failed with Win32 error {err}")
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        kernel32.LocalFree(out_blob.pbData)


def is_dpapi_protected_blob(blob: bytes) -> bool:
    """True when bytes begin with the DPAPI envelope header or platform marker."""
    return blob.startswith(b"DPAPI1:")


class ScanCryptoContext:
    """
    Manages a unique ephemeral 256-bit AES-GCM key per scan, protected on disk with Windows DPAPI.
    Never reuses OAuth or Native Messaging keys.
    """

    def __init__(self, scan_id: str, scan_key: bytes, key_file_path: Path, dpapi_active: bool):
        self.scan_id = scan_id
        self._scan_key = scan_key
        self._aesgcm = AESGCM(scan_key)
        self.key_file_path = key_file_path
        self.dpapi_active = dpapi_active
        self._index_hmac_key = hashlib.sha256(scan_key + b":blocking-index-hmac").digest()  # 32 bytes, valid blake2s key

    @staticmethod
    def _entropy(scan_id: str) -> bytes:
        return f"DQM-SCAN-WORKSPACE-V1:{scan_id}".encode("utf-8")

    @classmethod
    def create_for_scan(cls, scan_id: str, key_file_path: Path) -> "ScanCryptoContext":
        scan_key = secrets.token_bytes(32)
        entropy = cls._entropy(scan_id)
        if sys.platform != "win32":
            raise RuntimeError("Per-scan key protection requires Windows DPAPI on win32.")

        sealed = _dpapi_protect(scan_key, entropy_bytes=entropy, description=f"DQM Scan Key {scan_id}")
        key_file_path.parent.mkdir(parents=True, exist_ok=True)
        key_file_path.write_bytes(b"DPAPI1:" + sealed)
        return cls(scan_id=scan_id, scan_key=scan_key, key_file_path=key_file_path, dpapi_active=True)

    @classmethod
    def load_for_scan(cls, scan_id: str, key_file_path: Path) -> "ScanCryptoContext":
        if not key_file_path.is_file():
            raise FileNotFoundError(f"Protected scan key not found at {key_file_path}")
        raw = key_file_path.read_bytes()
        if not raw.startswith(b"DPAPI1:"):
            raise ValueError("Invalid scan key format (expected DPAPI1 envelope).")
        sealed = raw[len(b"DPAPI1:"):]
        scan_key = _dpapi_unprotect(sealed, entropy_bytes=cls._entropy(scan_id))
        if len(scan_key) != 32:
            raise ValueError("Unprotected scan key length invalid.")
        return cls(scan_id=scan_id, scan_key=scan_key, key_file_path=key_file_path, dpapi_active=True)

    def encrypt_bytes(self, plaintext: bytes, aad_label: str = "chunk") -> bytes:
        compressed = zlib.compress(plaintext, level=1)
        iv = secrets.token_bytes(12)
        aad = f"{self.scan_id}:{aad_label}".encode("utf-8")
        ct = self._aesgcm.encrypt(iv, compressed, aad)
        return iv + ct

    def decrypt_bytes(self, encrypted_blob: bytes, aad_label: str = "chunk") -> bytes:
        if len(encrypted_blob) < 28:
            raise ValueError("Corrupted encrypted scan blob (too short).")
        iv = encrypted_blob[:12]
        ct = encrypted_blob[12:]
        aad = f"{self.scan_id}:{aad_label}".encode("utf-8")
        compressed = self._aesgcm.decrypt(iv, ct, aad)
        return zlib.decompress(compressed)

    def encrypt_json(self, payload: Any, aad_label: str = "chunk") -> bytes:
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return self.encrypt_bytes(raw, aad_label=aad_label)

    def decrypt_json(self, encrypted_blob: bytes, aad_label: str = "chunk") -> Any:
        raw = self.decrypt_bytes(encrypted_blob, aad_label=aad_label)
        return json.loads(raw.decode("utf-8"))

    def encrypt_pickle(self, payload: Any, aad_label: str = "features") -> bytes:
        raw = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
        return self.encrypt_bytes(raw, aad_label=aad_label)

    def decrypt_pickle(self, encrypted_blob: bytes, aad_label: str = "features") -> Any:
        raw = self.decrypt_bytes(encrypted_blob, aad_label=aad_label)
        return pickle.loads(raw)

    def hash_blocking_key(self, bkey: str) -> bytes:
        """
        Produces a keyed 12-byte opaque digest for disk-backed blocking indexes so no plaintext
        PII (names, emails, phones) appears inside temporary index files.
        """
        return hashlib.blake2s(bkey.encode("utf-8"), key=self._index_hmac_key, digest_size=12).digest()

    def destroy(self) -> None:
        """Overwrites in-memory key reference and unlinks DPAPI key blob cleanly."""
        self._scan_key = b"\x00" * 32
        self._index_hmac_key = b"\x00" * 32
        try:
            if self.key_file_path.exists():
                self.key_file_path.unlink(missing_ok=True)
        except Exception:
            pass
