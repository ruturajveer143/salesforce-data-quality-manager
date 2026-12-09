"""Deterministic, encrypted-at-rest sort tags for mega-block sorted-neighbourhood windows.

Blocking buckets larger than ``max_block_size`` ("mega-blocks") are not compared exhaustively.
Their members are ordered by a 12-byte normalized name/company prefix and each record is compared
only with its next ``mega_block_window - 1`` neighbours (sorted-neighbourhood method).

Invariants (regression-tested in tests/test_scan_windows_regressions.py):

* Determinism: mega-block members are ordered by ``(plaintext sort tag, rec_idx)``. The order never
  depends on per-scan random key material, so a given input always produces the same candidate
  pairs, duplicate groups and counts on every run, platform and machine. (A keyed-HMAC tag made the
  order random per scan, so borderline cross-pair candidates were compared in some scans only and
  duplicate-group counts drifted between runs over identical data.)
* Zero plaintext PII on disk: plaintext tags exist only in memory. They are persisted exclusively in
  per-chunk AES-256-GCM sidecars (``indexes/sorttags_<chunk>.enc``) written through
  ``ScanCryptoContext.encrypt_bytes`` with the scan id and sidecar file name bound as AAD. The inline
  tag field of every index-partition entry is written as 12 zero bytes, so partition shards carry no
  name-derived bytes at all.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from app.matching.normalizers import NameStemmer

SORT_TAG_LEN = 12
ZERO_SORT_TAG = bytes(SORT_TAG_LEN)
SORT_TAG_SIDECAR_PREFIX = "sorttags_"
_SIDECAR_HEADER = struct.Struct("<QI")  # start_idx (u64), record_count (u32)


def compute_sort_tag(ext: Dict[str, Any]) -> bytes:
    """Returns the 12-byte ASCII prefix of the normalized name stem (else company stem).

    The result is plaintext-derived and must stay in memory; persist it only through
    :func:`write_sort_tag_sidecar`.
    """
    pre = ext.get("_pre")
    src = (
        (pre[0] if (pre is not None and ext["name"][0]) else (pre[4] if pre is not None else ""))
        or NameStemmer.strip_legal_and_geo(ext["name"][0] or ext["company"][0] or "")
    ).strip().lower()
    return src[:SORT_TAG_LEN].encode("ascii", "ignore")[:SORT_TAG_LEN].ljust(SORT_TAG_LEN, b"\x00")


def sort_tag_sidecar_name(chunk_id: int) -> str:
    return f"{SORT_TAG_SIDECAR_PREFIX}{int(chunk_id):06d}.enc"


def write_sort_tag_sidecar(crypto: Any, indexes_dir: Path, chunk_id: int, start_idx: int, tags: bytes) -> str:
    """Encrypts one chunk's plaintext sort tags (AES-256-GCM, AAD-bound to scan id + file name)."""
    if len(tags) % SORT_TAG_LEN:
        raise ValueError("Sort tag buffer length must be a multiple of 12 bytes.")
    name = sort_tag_sidecar_name(chunk_id)
    plaintext = _SIDECAR_HEADER.pack(int(start_idx), len(tags) // SORT_TAG_LEN) + bytes(tags)
    blob = crypto.encrypt_bytes(plaintext, aad_label=f"indexes/{name}")
    target_dir = Path(indexes_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / name).write_bytes(blob)
    return name


class SortTagTable:
    """In-memory plaintext sort tags addressed by rec_idx (12 bytes + 1 presence byte per record)."""

    __slots__ = ("_size", "_tags", "_present")

    def __init__(self, size: int):
        self._size = max(0, int(size))
        self._tags = bytearray(self._size * SORT_TAG_LEN)
        self._present = bytearray(self._size)

    def _set_range(self, start_idx: int, tags: bytes) -> None:
        count = len(tags) // SORT_TAG_LEN
        if start_idx < 0 or start_idx + count > self._size:
            return
        off = start_idx * SORT_TAG_LEN
        self._tags[off : off + len(tags)] = tags
        self._present[start_idx : start_idx + count] = b"\x01" * count

    def get(self, rec_idx: int) -> Optional[bytes]:
        if 0 <= rec_idx < self._size and self._present[rec_idx]:
            off = rec_idx * SORT_TAG_LEN
            return bytes(self._tags[off : off + SORT_TAG_LEN])
        return None

    @property
    def covered_records(self) -> int:
        return self._present.count(1)

    def mega_block_sort_key(self, rec_idx: int, inline_fallback: Optional[Dict[int, bytes]] = None) -> Tuple[bytes, int]:
        """Total, key-independent order: plaintext tag first, rec_idx as the tie-breaker.

        Records indexed by an older build (no sidecar) fall back to the inline index tag so a
        resumed legacy workspace still sorts deterministically.
        """
        tag = self.get(rec_idx)
        if tag is None:
            tag = (inline_fallback or {}).get(rec_idx, ZERO_SORT_TAG)
        return tag, rec_idx


def load_sort_tag_table(crypto: Any, indexes_dir: Path, chunk_meta: Sequence[Tuple[int, int, int]]) -> SortTagTable:
    """Decrypts every chunk's sidecar into a :class:`SortTagTable`.

    ``chunk_meta`` is ``[(start_idx, end_idx, chunk_id), ...]`` from the workspace chunk registry.
    Authentication failures (tampering, swapped sidecars) raise and fail the stage closed. An
    authentic sidecar whose header disagrees with the registered chunk bounds (a superseded chunk
    layout) is ignored instead of being applied misaligned.
    """
    total = max((int(e_idx) for _, e_idx, _ in chunk_meta), default=0)
    table = SortTagTable(total)
    base = Path(indexes_dir)
    for s_idx, e_idx, cid in chunk_meta:
        name = sort_tag_sidecar_name(cid)
        path = base / name
        if not path.is_file():
            continue
        plaintext = crypto.decrypt_bytes(path.read_bytes(), aad_label=f"indexes/{name}")
        if len(plaintext) < _SIDECAR_HEADER.size:
            continue
        start_idx, count = _SIDECAR_HEADER.unpack_from(plaintext, 0)
        body = plaintext[_SIDECAR_HEADER.size :]
        if start_idx != int(s_idx) or count != int(e_idx) - int(s_idx) or len(body) != count * SORT_TAG_LEN:
            continue
        table._set_range(int(start_idx), body)
    return table
