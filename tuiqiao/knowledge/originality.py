"""Originality index — is a generated line new, or lifted from the canon?

Classical diction legitimately recycles two- and three-character words
(明月, 故乡, 不知), so originality is judged on *runs* of consecutive characters
shared with a single corpus clause:

==========  =====================================================================
kind        meaning
==========  =====================================================================
``copied``  a run of ≥ 5 characters (or an entire clause) found verbatim in the
            corpus and attributable to few poems — a lifted phrase (error)
``stock``   a ≥ 5-character run that recurs in many poems — stock diction, not a
            borrowing from any one poet (warning)
``echo``    a 4-character run attributable to few poems — reads as an allusion
            (化用); reported for the poet's information only
==========  =====================================================================

Two structures serve two workloads:

* sorted 64-bit hash arrays of every corpus 4-gram and 5-gram (≈ 20 MB) give
  microsecond membership tests for search-heavy callers (the offline
  generator scores thousands of candidate lines);
* the folded corpus text, one clause per line, verifies every reported run
  exactly and attributes it to ``poem_id``s, so hash collisions can never
  surface as false accusations.

Windows never cross a clause boundary or a lacuna (□): text is segmented into
maximal runs of CJK characters before indexing.
"""
from __future__ import annotations

import hashlib
import re
import threading
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Sequence, Tuple

from .hermes import HermesKB

INDEX_VERSION = 1
COPY_RUN = 5          # shared run length that counts as copying
ECHO_RUN = 4          # shared run length reported as an echo
STOCK_MIN = 8         # occurrences from which a run is stock diction
MAX_SOURCES = 5

_CJK_RUN = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134F]+")


def gram_key(gram: str) -> int:
    """Stable 64-bit key of an n-gram (process- and platform-independent)."""
    digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little")


def _sorted_unique(keys: Iterable[int]) -> array:
    arr = array("Q", sorted(set(keys)))
    return arr


def _member(arr: array, key: int) -> bool:
    i = bisect_left(arr, key)
    return i < len(arr) and arr[i] == key


@dataclass(frozen=True)
class Source:
    poem_id: str
    title: str
    author: str
    dynasty: str
    line: str

    def to_dict(self) -> Dict:
        return {"poem_id": self.poem_id, "title": self.title, "author": self.author,
                "dynasty": self.dynasty, "line": self.line}


@dataclass
class Overlap:
    clause_index: int
    clause: str
    start: int
    end: int
    kind: str                       # copied | stock | echo
    occurrences: int
    full_clause: bool = False       # the whole clause equals a corpus clause
    sources: List[Source] = field(default_factory=list)

    @property
    def text(self) -> str:
        return self.clause[self.start:self.end]

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def severity(self) -> str:
        return {"copied": "error", "stock": "warning"}.get(self.kind, "info")

    def to_dict(self) -> Dict:
        return {"clause_index": self.clause_index, "clause": self.clause, "text": self.text,
                "start": self.start, "end": self.end, "length": self.length,
                "kind": self.kind, "severity": self.severity, "occurrences": self.occurrences,
                "full_clause": self.full_clause,
                "sources": [s.to_dict() for s in self.sources]}


@dataclass
class OriginalityReport:
    clauses: List[str]
    overlaps: List[Overlap]
    novelty: float                  # share of 4-gram windows absent from the corpus
    windows: int

    @property
    def copied(self) -> List[Overlap]:
        return [o for o in self.overlaps if o.kind == "copied"]

    @property
    def ok(self) -> bool:
        return not self.copied

    @property
    def max_run(self) -> int:
        return max((o.length for o in self.overlaps), default=0)

    def to_dict(self) -> Dict:
        return {"ok": self.ok, "novelty": round(self.novelty, 3), "windows": self.windows,
                "max_run": self.max_run, "overlaps": [o.to_dict() for o in self.overlaps]}


def split_clauses(kb: HermesKB, text_or_lines) -> List[str]:
    """Fold to simplified and split into CJK clauses (punctuation/newlines/lacunae)."""
    if isinstance(text_or_lines, str):
        chunks: Sequence[str] = [text_or_lines]
    else:
        chunks = list(text_or_lines)
    out: List[str] = []
    for chunk in chunks:
        out.extend(_CJK_RUN.findall(kb.t2s(chunk or "")))
    return out


class OriginalityIndex:
    """Corpus n-gram index with exact verification and attribution."""

    def __init__(self, kb: HermesKB):
        self.kb = kb
        self._text = ""                   # "\n" + clause + "\n" + clause … + "\n"
        self._starts: List[int] = []      # offset of each clause in _text
        self._clause_poem = array("I")    # clause → poem ordinal
        self._poems: List[List[str]] = [] # ordinal → [poem_id, title, author, dynasty]
        self._k4 = array("Q")
        self._k5 = array("Q")
        self._load_or_build()

    # ── construction ──────────────────────────────────────────────────
    def _load_or_build(self) -> None:
        cache = self.kb.cache
        data = cache.load_json("originality_corpus")
        k4 = cache.load_array("originality_4gram", "Q")
        k5 = cache.load_array("originality_5gram", "Q")
        if (isinstance(data, dict) and data.get("version") == INDEX_VERSION
                and k4 is not None and k5 is not None):
            self._install(data["clauses"], data["clause_poem"], data["poems"])
            self._k4, self._k5 = k4, k5
            return
        clauses, clause_poem, poems = self._collect()
        self._install(clauses, clause_poem, poems)
        g4, g5 = set(), set()
        for c in clauses:
            for i in range(len(c) - ECHO_RUN + 1):
                g4.add(gram_key(c[i:i + ECHO_RUN]))
            for i in range(len(c) - COPY_RUN + 1):
                g5.add(gram_key(c[i:i + COPY_RUN]))
        self._k4, self._k5 = _sorted_unique(g4), _sorted_unique(g5)
        cache.save_json("originality_corpus", {"version": INDEX_VERSION, "clauses": clauses,
                                               "clause_poem": clause_poem, "poems": poems})
        cache.save_array("originality_4gram", self._k4)
        cache.save_array("originality_5gram", self._k5)

    def _collect(self) -> Tuple[List[str], List[int], List[List[str]]]:
        kb = self.kb
        clauses: List[str] = []
        clause_poem: List[int] = []
        poems: List[List[str]] = []
        for ordinal, p in enumerate(kb.poems):
            poems.append([p.poem_id, p.title, p.author, p.dynasty])
            for ln in p.lines:
                for run in _CJK_RUN.findall(kb.t2s(ln)):
                    if len(run) >= 2:
                        clauses.append(run)
                        clause_poem.append(ordinal)
        return clauses, clause_poem, poems

    def _install(self, clauses: List[str], clause_poem: List[int], poems: List[List[str]]) -> None:
        starts, pos = [], 1
        for c in clauses:
            starts.append(pos)
            pos += len(c) + 1
        self._text = "\n" + "\n".join(clauses) + "\n"
        self._starts = starts
        self._clause_poem = array("I", clause_poem)
        self._poems = poems

    # ── fast membership (approximate: 64-bit hashes) ──────────────────
    @property
    def size(self) -> Dict[str, int]:
        return {"clauses": len(self._starts), "poems": len(self._poems),
                "grams4": len(self._k4), "grams5": len(self._k5)}

    def has_gram(self, gram: str) -> bool:
        if len(gram) == COPY_RUN:
            return _member(self._k5, gram_key(gram))
        if len(gram) == ECHO_RUN:
            return _member(self._k4, gram_key(gram))
        return self.occurs(gram)

    def copy_free(self, clause: str) -> bool:
        """True when no 5-character window of ``clause`` occurs in the corpus."""
        c = self.kb.t2s(clause)
        return not any(_member(self._k5, gram_key(c[i:i + COPY_RUN]))
                       for i in range(len(c) - COPY_RUN + 1))

    def shared_windows(self, clause: str, n: int = ECHO_RUN) -> List[int]:
        """Start offsets of ``n``-gram windows (n ∈ {4, 5}) that occur in the corpus."""
        arr = self._k5 if n == COPY_RUN else self._k4
        c = self.kb.t2s(clause)
        return [i for i in range(len(c) - n + 1) if _member(arr, gram_key(c[i:i + n]))]

    # ── exact verification ────────────────────────────────────────────
    def occurs(self, run: str) -> bool:
        return bool(run) and run in self._text

    def count(self, run: str) -> int:
        return self._text.count(run) if run else 0

    def is_corpus_clause(self, clause: str) -> bool:
        return bool(clause) and f"\n{clause}\n" in self._text

    def sources(self, run: str, limit: int = MAX_SOURCES) -> List[Source]:
        """Corpus clauses containing ``run`` — one entry per distinct poem."""
        out: List[Source] = []
        seen = set()
        pos = self._text.find(run)
        while pos >= 0 and len(out) < limit:
            ci = bisect_right(self._starts, pos) - 1
            ordinal = self._clause_poem[ci]
            if ordinal not in seen:
                seen.add(ordinal)
                pid, title, author, dynasty = self._poems[ordinal]
                start = self._starts[ci]
                end = self._text.find("\n", start)
                out.append(Source(pid, title, author, dynasty, self._text[start:end]))
            pos = self._text.find(run, pos + 1)
        return out

    def _maximal_runs(self, clause: str) -> List[Tuple[int, int]]:
        """Maximal substrings (len ≥ ECHO_RUN) of ``clause`` found in one corpus clause."""
        hits = set(self.shared_windows(clause, ECHO_RUN))
        if not hits:
            return []
        runs: List[Tuple[int, int]] = []
        n = len(clause)
        for i in sorted(hits):
            j = i + ECHO_RUN
            if not self.occurs(clause[i:j]):
                continue                  # hash collision: never reported
            # every window of a shared run is itself shared, so the hash set
            # prunes the extension before the exact (slower) text search
            while j < n and (j + 1 - ECHO_RUN) in hits and self.occurs(clause[i:j + 1]):
                j += 1
            if not runs or j > runs[-1][1]:   # otherwise contained in the previous run
                runs.append((i, j))
        return runs

    def check(self, text_or_lines, *, include_echoes: bool = True) -> OriginalityReport:
        """Exact originality report for a poem (text or list of lines)."""
        clauses = split_clauses(self.kb, text_or_lines)
        overlaps: List[Overlap] = []
        windows = novel = 0
        for ci, clause in enumerate(clauses):
            n_win = max(0, len(clause) - ECHO_RUN + 1)
            windows += n_win
            novel += n_win - len(self.shared_windows(clause, ECHO_RUN))
            full = len(clause) >= ECHO_RUN and self.is_corpus_clause(clause)
            for a, b in self._maximal_runs(clause):
                run = clause[a:b]
                occ = self.count(run)
                whole = full and a == 0 and b == len(clause)
                if whole or b - a >= COPY_RUN:
                    kind = "stock" if (occ >= STOCK_MIN and not whole) else "copied"
                elif occ < STOCK_MIN:
                    kind = "echo"
                else:
                    continue              # common four-character diction
                if kind == "echo" and not include_echoes:
                    continue
                overlaps.append(Overlap(ci, clause, a, b, kind, occ, whole,
                                        self.sources(run)))
        novelty = (novel / windows) if windows else 1.0
        return OriginalityReport(clauses, overlaps, novelty, windows)


_indexes: Dict[int, OriginalityIndex] = {}
_lock = threading.Lock()


def get_originality(kb: HermesKB) -> OriginalityIndex:
    key = id(kb)
    with _lock:
        if key not in _indexes:
            _indexes[key] = OriginalityIndex(kb)
        return _indexes[key]
