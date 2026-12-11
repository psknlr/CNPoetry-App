"""Corpus mood index: how close every poem sits to each atmosphere, computed once.

Two independent signals are stored per poem:

* the 8-axis reading of :class:`~tuiqiao.poetics.analyzer.MoodAnalyzer`
  (values and evidence counts), and
* a lexical profile: for each of the 24 moods, the corpus-specificity-weighted
  sum of that mood's palette and diction words the poem actually uses.

Retrieval combines them (:meth:`CorpusMoodIndex.fit`), so «which classical
poems sit closest to this target atmosphere?» is answered without re-analysing
the corpus per request.  Arrays are stored as raw ``array('f')`` /
``array('H')`` bytes in the fingerprinted cache.
"""
from __future__ import annotations

import threading
from array import array
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..knowledge.hermes import HermesKB
from ..poetics.analyzer import SMOOTH, MoodAnalyzer
from ..poetics.moods import AXIS_NAMES, MoodSpec

DIM = len(AXIS_NAMES)
INDEX_VERSION = 3
#: Poems longer than this (characters) have their lexical strength scaled by
#: sqrt(REF_LEN / length): a long poem collects palette words by sheer length.
REF_LEN = 96
#: Lexical strength at which the lexical score reaches one half.
LEX_HALF = 1.5
#: Agreement values above this are treated as full agreement when fused.
AXIS_FULL = 0.35
W_AXIS, W_LEX = 0.45, 0.55


def agreement(values: Sequence[float], hits: Sequence[int], target: Sequence[float]) -> float:
    """Importance-weighted signed agreement with a target, in [-1, 1].

    Every axis the target cares about (weight ``|t|``) contributes the poem's
    confidence-weighted value in the target's direction.  Axes without textual
    evidence contribute nothing but still count in the denominator, so a poem
    that faintly matches one axis cannot outrank one that clearly matches
    several, and mixed evidence (values near zero) dilutes the score instead
    of being ignored.
    """
    num = den = 0.0
    for v, h, t in zip(values, hits, target):
        w = abs(t)
        if w < 1e-9:
            continue
        den += w
        if h:
            num += w * (h / (h + SMOOTH)) * v * (1.0 if t > 0 else -1.0)
    return num / den if den else 0.0


@dataclass(frozen=True)
class MoodQuery:
    """A mood target prepared for scoring against the index."""

    target: Tuple[float, ...]
    columns: Tuple[Tuple[int, float], ...]      # (lexical column, component weight)

    def fuse(self, axis: float, strength: float) -> float:
        """Combine axis agreement and lexical strength into a fit in [-1, 1]."""
        a = max(-1.0, min(1.0, axis / AXIS_FULL))
        lex = strength / (strength + LEX_HALF)
        return W_AXIS * a + W_LEX * lex


class CorpusMoodIndex:
    def __init__(self, kb: HermesKB, analyzer: MoodAnalyzer):
        self.kb = kb
        self.analyzer = analyzer
        self.ids: List[str] = []
        self.values = array("f")
        self.hits = array("H")
        self.lex = array("f")
        self.mood_ids: List[str] = [m.id for m in analyzer.atlas.all()]
        self._pos: Dict[str, int] = {}
        self._load_or_build()

    # ── build / load ──────────────────────────────────────────────────
    def _load_or_build(self) -> None:
        cache = self.kb.cache
        meta = cache.load_json("mood_index_meta")
        vals = cache.load_array("mood_index_values", "f")
        hits = cache.load_array("mood_index_hits", "H")
        lex = cache.load_array("mood_index_lex", "f")
        n_m = len(self.mood_ids)
        if (isinstance(meta, dict) and meta.get("version") == INDEX_VERSION
                and meta.get("moods") == self.mood_ids and vals is not None and hits is not None
                and lex is not None and len(vals) == len(meta["ids"]) * DIM == len(hits)
                and len(lex) == len(meta["ids"]) * n_m):
            self.ids, self.values, self.hits, self.lex = meta["ids"], vals, hits, lex
        else:
            self._build()
            cache.save_json("mood_index_meta", {"version": INDEX_VERSION, "ids": self.ids,
                                                "moods": self.mood_ids})
            cache.save_array("mood_index_values", self.values)
            cache.save_array("mood_index_hits", self.hits)
            cache.save_array("mood_index_lex", self.lex)
        self._pos = {pid: i for i, pid in enumerate(self.ids)}

    def _lexicon(self) -> Tuple[Dict[str, List[Tuple[int, float]]], List[int]]:
        """Word → [(mood column, specificity)], as the analyzer scores palettes."""
        table: Dict[str, List[Tuple[int, float]]] = {}
        for j, mid in enumerate(self.mood_ids):
            m = self.analyzer.atlas.get(mid)
            for w in dict.fromkeys(list(m.palette) + [d for d in m.diction if len(d) > 1]):
                table.setdefault(w, []).append((j, self.analyzer.idf(w)))
        return table, sorted({len(w) for w in table})

    def _build(self) -> None:
        table, sizes = self._lexicon()
        n_m = len(self.mood_ids)
        for p in self.kb.poems:
            text = self.kb.t2s("，".join(p.lines))
            r = self.analyzer.read_axes(text)
            self.ids.append(p.poem_id)
            self.values.extend(r.values)
            self.hits.extend(min(h, 65535) for h in r.hits)
            row = [0.0] * n_m
            found = {text[i:i + n] for n in sizes for i in range(len(text) - n + 1)} & table.keys()
            damp = min(1.0, (REF_LEN / len(text)) ** 0.5) if text else 1.0
            for w in found:
                for j, idf in table[w]:
                    row[j] += idf * damp
            self.lex.extend(row)

    def __len__(self) -> int:
        return len(self.ids)

    # ── access ────────────────────────────────────────────────────────
    def vector(self, poem_id: str) -> Optional[Tuple[List[float], List[int]]]:
        i = self._pos.get(poem_id)
        if i is None:
            return None
        return list(self.values[i * DIM:(i + 1) * DIM]), list(self.hits[i * DIM:(i + 1) * DIM])

    def query(self, spec: MoodSpec) -> MoodQuery:
        col = {mid: j for j, mid in enumerate(self.mood_ids)}
        columns = tuple((col[m.id], w) for m, w in spec.components if m.id in col and w > 0)
        return MoodQuery(tuple(spec.axes), columns)

    def _fit_at(self, i: int, q: MoodQuery) -> Tuple[float, float, float]:
        base = i * DIM
        axis = agreement(self.values[base:base + DIM], self.hits[base:base + DIM], q.target)
        lbase = i * len(self.mood_ids)
        strength = sum(w * self.lex[lbase + j] for j, w in q.columns)
        return q.fuse(axis, strength), axis, strength

    def fit(self, poem_id: str, spec: MoodSpec) -> Dict[str, float]:
        """How well one poem fits a mood target: ``{"fit", "axis", "lexical"}``."""
        i = self._pos.get(poem_id)
        if i is None:
            return {"fit": 0.0, "axis": 0.0, "lexical": 0.0}
        f, a, s = self._fit_at(i, self.query(spec))
        return {"fit": f, "axis": a, "lexical": s}

    def score(self, poem_id: str, spec: MoodSpec) -> float:
        return self.fit(poem_id, spec)["fit"]

    def nearest(self, spec: MoodSpec, k: int = 50,
                restrict: Optional[Iterable[str]] = None) -> List[Tuple[str, float]]:
        """Top-k poems by mood fit (optionally within ``restrict``); positive fits only."""
        if restrict is None:
            idxs: Iterable[int] = range(len(self.ids))
        else:
            idxs = [self._pos[p] for p in restrict if p in self._pos]
        q = self.query(spec)
        scored = []
        for i in idxs:
            f = self._fit_at(i, q)[0]
            if f > 0:
                scored.append((f, i))
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [(self.ids[i], s) for s, i in scored[:k]]


_indexes: Dict[int, CorpusMoodIndex] = {}
_lock = threading.Lock()


def get_mood_index(kb: HermesKB, analyzer: MoodAnalyzer) -> CorpusMoodIndex:
    key = id(kb)
    with _lock:
        if key not in _indexes:
            _indexes[key] = CorpusMoodIndex(kb, analyzer)
        return _indexes[key]
