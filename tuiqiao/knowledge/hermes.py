"""Adapter to CNPoetry-Hermes, the evidence substrate.

Hermes owns the corpus (26k+ normalised poems with stable ``poem_id``), BM25
retrieval, the Guangyun phonology layer (平仄 / 平水韵 / 词林正韵), Long Yusheng's
ci-tune patterns, the imagery/emotion/theme lexicon and the citation guard.

This module is the **only** place where Tuiqiao imports ``hermes_poetry``.
Everything else talks to :class:`HermesKB`, which keeps the coupling narrow and
makes the knowledge layer replaceable.

Two readiness levels are distinguished:

* *light* — Hermes code and raw data are present (phonology, ci patterns,
  lexicon and simplified/traditional folding work);
* *full*  — the Hermes pipeline has been run, so the corpus engine is
  available (``tuiqiao bootstrap`` runs it).
"""
from __future__ import annotations

import functools
import hashlib
import importlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..config import APP_ROOT, Settings, get_settings
from ..errors import KnowledgeBaseUnavailable
from .cache import DiskCache
from .variants import GlyphVariants

HERMES_PACKAGE = "hermes_poetry"


# ── locating a checkout ──────────────────────────────────────────────────

def is_hermes_root(path: Optional[Path]) -> bool:
    return path is not None and (Path(path) / HERMES_PACKAGE / "__init__.py").is_file()


def assets_ready(root: Path) -> bool:
    """True when the Hermes pipeline outputs exist and look complete."""
    root = Path(root)
    manifest = root / "data" / "poetry" / "manifest" / "corpus_manifest.json"
    poems = root / "data" / "poetry" / "poems" / "poems.jsonl"
    return manifest.is_file() and poems.is_file() and poems.stat().st_size > 0


def candidate_roots(settings: Optional[Settings] = None) -> List[Path]:
    settings = settings or get_settings()
    out: List[Path] = []
    if settings.hermes_root:
        out.append(Path(settings.hermes_root))
    out.append(APP_ROOT / "vendor" / "CNPoetry-Hermes")
    out.append(APP_ROOT.parent / "CNPoetry-Hermes")
    seen, uniq = set(), []
    for p in out:
        rp = p.expanduser().resolve()
        if rp not in seen:
            seen.add(rp)
            uniq.append(rp)
    return uniq


def locate(settings: Optional[Settings] = None) -> Path:
    """Pick a Hermes checkout: an explicit setting wins; otherwise the first
    candidate whose assets are built, otherwise the first valid checkout."""
    settings = settings or get_settings()
    roots = [r for r in candidate_roots(settings) if is_hermes_root(r)]
    if settings.hermes_root:
        explicit = Path(settings.hermes_root).expanduser().resolve()
        if not is_hermes_root(explicit):
            raise KnowledgeBaseUnavailable(
                f"TUIQIAO_HERMES_ROOT={explicit} is not a CNPoetry-Hermes checkout "
                f"(missing {HERMES_PACKAGE}/__init__.py).")
        return explicit
    for r in roots:
        if assets_ready(r):
            return r
    if roots:
        return roots[0]
    raise KnowledgeBaseUnavailable(
        "CNPoetry-Hermes was not found. Run `git submodule update --init` in the "
        "CNPoetry-App checkout, or set TUIQIAO_HERMES_ROOT to a CNPoetry-Hermes clone.",
        details={"searched": [str(p) for p in candidate_roots(settings)]})


def _import_from(root: Path):
    """Import ``hermes_poetry`` from ``root`` and refuse a different copy."""
    root = Path(root).resolve()
    existing = sys.modules.get(HERMES_PACKAGE)
    if existing is not None:
        loaded_from = Path(getattr(existing, "__file__", "")).resolve().parent.parent
        if loaded_from != root:
            raise KnowledgeBaseUnavailable(
                f"{HERMES_PACKAGE} is already imported from {loaded_from}, "
                f"not from the selected checkout {root}.")
        return existing
    os.environ.setdefault("HERMES_POETRY_ROOT", str(root))
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return importlib.import_module(HERMES_PACKAGE)


def bootstrap(root: Optional[Path] = None, *, echo: Callable[[str], None] = print) -> int:
    """Run the Hermes pipeline (≈40 s, dependency-free) to build its assets."""
    root = Path(root) if root else locate()
    echo(f"Building CNPoetry-Hermes assets in {root} …")
    proc = subprocess.run([sys.executable, "-m", HERMES_PACKAGE, "pipeline"],
                          cwd=str(root), env={**os.environ, "HERMES_POETRY_ROOT": str(root)},
                          capture_output=True, text=True)
    tail = "\n".join((proc.stdout or "").strip().splitlines()[-4:])
    if tail:
        echo(tail)
    if proc.returncode != 0:
        echo((proc.stderr or "").strip()[-2000:])
    return proc.returncode


# ── the facade ───────────────────────────────────────────────────────────

SUPPLEMENT_PATH = Path(__file__).resolve().parent / "data" / "readings_supplement.json"


@functools.lru_cache(maxsize=1)
def _supplement() -> Dict[str, Dict[str, List[Any]]]:
    """Readings the Hermes table lacks (see ``data/readings_supplement.json``).

    ``readings`` holds full records; ``fanqie`` files a character under 反切 that the table
    already has (as the table spells them), so its readings come from the table itself.
    """
    try:
        data = json.loads(SUPPLEMENT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"readings": {}, "fanqie": {}}
    return {"readings": {k: list(v) for k, v in data.get("readings", {}).items()},
            "fanqie": {k: list(v) for k, v in data.get("fanqie", {}).items()}}


class HermesKB:
    """Narrow, lazily-initialised facade over CNPoetry-Hermes."""

    def __init__(self, root: Optional[Path] = None, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.root = Path(root).resolve() if root else locate(self.settings)
        self._pkg = _import_from(self.root)
        self._lock = threading.RLock()
        self._engine: Any = None
        self._phonology: Any = None
        self._cipu_index: Optional[Dict[str, Dict]] = None
        self._cipu_records: Optional[List[Dict]] = None
        self._fingerprint: Optional[str] = None
        self._cache: Optional[DiskCache] = None
        self._variants: Optional[GlyphVariants] = None
        self._bridged: Dict[str, Tuple[List[Dict[str, str]], str]] = {}
        self._by_fanqie: Optional[Dict[str, List[Dict[str, str]]]] = None
        # Light-weight modules (no assets required).
        self.textutil = importlib.import_module(f"{HERMES_PACKAGE}.textutil")
        self.lexicon = importlib.import_module(f"{HERMES_PACKAGE}.lexicon")
        self._phon_mod = importlib.import_module(f"{HERMES_PACKAGE}.extract.phonology")
        self._cipu_mod = importlib.import_module(f"{HERMES_PACKAGE}.corpus.cipu")

    # ── readiness ─────────────────────────────────────────────────────
    @property
    def ready(self) -> bool:
        return assets_ready(self.root)

    def require_ready(self) -> None:
        if not self.ready:
            raise KnowledgeBaseUnavailable(
                f"CNPoetry-Hermes assets are not built in {self.root}. "
                "Run `tuiqiao bootstrap` (or `python -m hermes_poetry pipeline` there).")

    def build(self, echo: Callable[[str], None] = print) -> int:
        """Run the Hermes pipeline in this checkout (a fresh clone has no assets),
        then forget anything derived from the checkout before they existed."""
        code = bootstrap(self.root, echo=echo)
        with self._lock:
            self._fingerprint = None
            self._cache = None
            self._engine = None
        return code

    @property
    def version(self) -> str:
        return str(getattr(self._pkg, "__version__", "unknown"))

    @property
    def fingerprint(self) -> str:
        """Content fingerprint of the built corpus (mtime-insensitive)."""
        if self._fingerprint is None:
            h = hashlib.sha256(b"tuiqiao-kb-v1")
            h.update(SUPPLEMENT_PATH.read_bytes() if SUPPLEMENT_PATH.is_file() else b"")
            manifest = self.root / "data" / "poetry" / "manifest" / "corpus_manifest.json"
            poems = self.root / "data" / "poetry" / "poems" / "poems.jsonl"
            try:
                h.update(manifest.read_bytes())
                h.update(str(poems.stat().st_size).encode())
            except OSError:
                h.update(b"no-assets")
            self._fingerprint = h.hexdigest()
        return self._fingerprint

    @property
    def cache(self) -> DiskCache:
        if self._cache is None:
            self._cache = DiskCache(self.settings.cache_dir, self.fingerprint)
        return self._cache

    # ── text utilities (light) ────────────────────────────────────────
    def t2s(self, text: str) -> str:
        return self.textutil.t2s(text or "")

    def cjk_chars(self, text: str) -> List[str]:
        return self.textutil.cjk_chars(text or "")

    def contains_verbatim(self, haystack: str, needle: str) -> bool:
        return bool(self.textutil.contains_verbatim(haystack, needle))

    def content_only(self, text: str) -> str:
        return self.textutil.content_only(text or "")

    # ── phonology (light) ─────────────────────────────────────────────
    @property
    def phonology(self):
        with self._lock:
            if self._phonology is None:
                ph = self._phon_mod.get_phonology()
                if not ph.ready:
                    raise KnowledgeBaseUnavailable(
                        f"Guangyun tables missing under {self.root}/data/raw/ytenx.")
                self._phonology = ph
        return self._phonology

    @property
    def variants(self) -> GlyphVariants:
        with self._lock:
            if self._variants is None:
                table = getattr(self.textutil, "_t2s_table", None)
                self._variants = GlyphVariants(table() if callable(table) else None)
        return self._variants

    def fanqie_readings(self, fanqie: str) -> List[Dict[str, str]]:
        """Every Guangyun reading whose 反切 is ``fanqie``, spelled as the table spells it."""
        with self._lock:
            if self._by_fanqie is None:
                index: Dict[str, List[Dict[str, str]]] = {}
                for entries in self.phonology.readings.values():
                    for r in entries:
                        bucket = index.setdefault(r["fanqie"], [])
                        if r not in bucket:
                            bucket.append(r)
                self._by_fanqie = index
            return [dict(r) for r in self._by_fanqie.get(fanqie, ())]

    def readings_direct(self, ch: str) -> List[Dict[str, str]]:
        """Guangyun readings filed under exactly this glyph (plus documented supplements)."""
        out = list(self.phonology.char_readings(ch))
        sup = _supplement()
        extras = list(sup["readings"].get(ch, ()))
        for fanqie in sup["fanqie"].get(ch, ()):
            extras += self.fanqie_readings(fanqie)
        for extra in extras:
            if not any(r.get("tone") == extra["tone"] and r.get("yun") == extra["yun"] for r in out):
                out.append(dict(extra))
        return out

    def readings_via(self, ch: str) -> Tuple[List[Dict[str, str]], str]:
        """Readings, bridging to a same-character glyph variant when needed.

        Returns ``(readings, via)``; ``via`` is the variant glyph the readings
        were found under ("" when filed under ``ch`` itself).
        """
        if not ch:
            return [], ""
        hit = self._bridged.get(ch)
        if hit is not None:
            return list(hit[0]), hit[1]
        direct = self.readings_direct(ch)
        if direct:
            result: Tuple[List[Dict[str, str]], str] = (direct, "")
        else:
            found, _ = self.variants.search(ch, lambda y: bool(self.readings_direct(y)))
            merged: List[Dict[str, str]] = []
            for y in found:
                for r in self.readings_direct(y):
                    if r not in merged:
                        merged.append(r)
            result = (merged, "".join(found))
        with self._lock:
            self._bridged[ch] = result
        return list(result[0]), result[1]

    def readings(self, ch: str) -> List[Dict[str, str]]:
        """Guangyun readings: ``[{tone: 平|上|去|入, yun, initial, fanqie}]``.

        Characters filed under a historical glyph (髙/高, 乗/乘 …) are bridged
        through same-character variants; see :mod:`tuiqiao.knowledge.variants`.
        """
        return self.readings_via(ch)[0]

    def pingshui_of(self, guangyun_yun: str) -> str:
        return self._phon_mod.pingshui_of(guangyun_yun)

    def cilin_of(self, pingshui_yun: str) -> List[str]:
        return list(self._phon_mod.cilin_of(pingshui_yun))

    @property
    def pingshui_groups(self) -> Dict[str, str]:
        """平水韵 rhyme → the Guangyun rhymes it merges (canonical merge table)."""
        return dict(self._phon_mod._PINGSHUI_MERGE)

    @property
    def cilin_groups(self) -> Dict[str, str]:
        """词林正韵 section → the 平水韵 rhymes it contains."""
        return dict(self._phon_mod._CILIN)

    def qishi_template(self, qishi: str, chars_per_line: int, n_lines: int) -> List[str]:
        """Standard 近体 template lines (王力 convention), e.g. ``仄仄平平仄``.

        Hermes builds the eight-line template by repeating the four-line one,
        which copies a 首句入韵 first line into line 5.  Line 5 of a 律诗 never
        rhymes (it is 粘 to line 4 and ends 仄), so it is taken from the
        不入韵 pattern here: 「晓镜但愁云鬓改」 ends 仄 in a 首句入韵 poem.
        """
        build = self._phon_mod.Phonology._template_lines
        out = list(build(qishi, chars_per_line, n_lines))
        if n_lines == 8 and qishi.endswith("入韵") and not qishi.endswith("不入韵"):
            out[4] = list(build(qishi[:-2] + "不入韵", chars_per_line, n_lines))[4]
        return out

    @property
    def qishi_names(self) -> Sequence[str]:
        return tuple(self._phon_mod.Phonology._QISHI)

    # ── ci tune patterns (light) ──────────────────────────────────────
    def cipu_records(self) -> List[Dict]:
        with self._lock:
            if self._cipu_records is None:
                self._cipu_records = list(self._cipu_mod.load_cipu())
        return self._cipu_records

    def cipu_lookup(self, name: str) -> Optional[Dict]:
        with self._lock:
            if self._cipu_index is None:
                self._cipu_index = self._cipu_mod.cipu_index(self.cipu_records())
        return self._cipu_index.get(self.t2s((name or "").strip("《》 ")))

    # ── corpus engine (full) ──────────────────────────────────────────
    @property
    def engine(self):
        with self._lock:
            if self._engine is None:
                self.require_ready()
                eng_mod = importlib.import_module(f"{HERMES_PACKAGE}.apps.engine")
                self._engine = eng_mod.get_engine()
        return self._engine

    @property
    def poems(self) -> list:
        return self.engine.poems

    def poem(self, poem_id: str):
        return self.engine.by_id.get(poem_id)

    def search(self, query: str, top_k: int = 8, **filters: Any) -> List[Dict]:
        allowed = {"dynasty", "author", "genre", "cipai", "source", "expand"}
        kwargs = {k: v for k, v in filters.items() if k in allowed and v not in (None, "")}
        return list(self.engine.rag.search(query, top_k=top_k, **kwargs))

    def resolve(self, ref: str) -> Dict:
        """Hermes resolution result: ``{status: unique|ambiguous|not_found, …}``."""
        return self.engine.resolve(ref)

    def resolve_author(self, name: str) -> Dict:
        return self.engine.resolve_author(name)

    def author_profile(self, name: str) -> Optional[Dict]:
        r = self.engine.resolve_author(name)
        if r.get("status") != "unique":
            return None
        return self.engine.author_profiles.get(r["author"])

    def poems_by_author(self, name: str) -> list:
        r = self.engine.resolve_author(name)
        canonical = r.get("author") if r.get("status") == "unique" else name
        return list(self.engine.rag.find_by_author(canonical))

    def gloss(self, chars: str) -> Dict:
        return self.engine.gloss_query(chars=chars)

    def imagery_profile(self, name: str) -> Optional[Dict]:
        return self.engine.imagery_profiles.get(name)

    def citation_guard(self):
        mod = importlib.import_module(f"{HERMES_PACKAGE}.agent.citation")
        return mod.CitationGuard(self.engine.poems)

    def claim_guard(self):
        mod = importlib.import_module(f"{HERMES_PACKAGE}.agent.claims")
        return mod.ClaimGuard(self.engine)


_kb: Optional[HermesKB] = None
_kb_lock = threading.Lock()


def get_kb() -> HermesKB:
    """Process-wide knowledge base (thread-safe lazy singleton)."""
    global _kb
    with _kb_lock:
        if _kb is None:
            _kb = HermesKB()
        return _kb


def set_kb(kb: Optional[HermesKB]) -> None:
    global _kb
    with _kb_lock:
        _kb = kb
