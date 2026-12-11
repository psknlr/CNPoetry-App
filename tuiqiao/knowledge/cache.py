"""Fingerprinted on-disk cache for derived indices.

Derived artefacts (tone priors, rhyme usage tables, the originality index,
corpus mood vectors, n-gram tables) are rebuilt deterministically from the
corpus, so a cache entry is valid only for the corpus *fingerprint* it was
built from.  Writes are atomic (temp file + ``os.replace``) so that concurrent
processes never observe a half-written file.

Only JSON and raw ``array`` bytes are used — no pickle — so a cache directory
can never execute code when loaded.
"""
from __future__ import annotations

import contextlib
import gzip
import json
import os
import tempfile
from array import array
from pathlib import Path
from typing import Any, Optional

#: Bump when the layout of any cached artefact changes.
CACHE_SCHEMA = 3


class DiskCache:
    def __init__(self, root: Path, fingerprint: str):
        self.root = Path(root)
        self.fingerprint = fingerprint

    # ── JSON ──────────────────────────────────────────────────────────
    def _json_path(self, name: str) -> Path:
        return self.root / f"{name}.json.gz"

    def load_json(self, name: str) -> Optional[Any]:
        path = self._json_path(name)
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (OSError, ValueError, EOFError):
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("schema") != CACHE_SCHEMA or payload.get("fingerprint") != self.fingerprint:
            return None
        return payload.get("data")

    def save_json(self, name: str, data: Any) -> None:
        payload = {"schema": CACHE_SCHEMA, "fingerprint": self.fingerprint, "data": data}
        blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._atomic_write(self._json_path(name), gzip.compress(blob, compresslevel=5))

    # ── typed arrays (hash sets, offsets) ─────────────────────────────
    def _array_path(self, name: str) -> Path:
        return self.root / f"{name}.{CACHE_SCHEMA}.{self.fingerprint[:16]}.bin"

    def load_array(self, name: str, typecode: str) -> Optional[array]:
        path = self._array_path(name)
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        arr = array(typecode)
        if len(raw) % arr.itemsize:
            return None
        arr.frombytes(raw)
        return arr

    def save_array(self, name: str, arr: array) -> None:
        self._atomic_write(self._array_path(name), arr.tobytes())

    # ── helpers ───────────────────────────────────────────────────────
    def _atomic_write(self, path: Path, data: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=path.name, dir=str(path.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
        except OSError:
            # A read-only or full cache directory degrades to "no cache";
            # correctness never depends on the cache.
            return
