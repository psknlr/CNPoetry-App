"""Corpus mood index: the 8-axis reading of every poem, computed once.

Lets the retriever ask "which classical poems sit closest to this target
atmosphere?" without re-analysing the corpus per request.  Vectors are stored
as raw ``array('f')`` / ``array('H')`` bytes in the fingerprinted cache.
"""
from __future__ import annotations

import threading
from array import array
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..knowledge.hermes import HermesKB
from ..poetics.analyzer import MoodAnalyzer
from ..poetics.moods import AXIS_NAMES

DIM = len(AXIS_NAMES)
INDEX_VERSION = 1


def agreement(values: Sequence[float], hits: Sequence[int], target: Sequence[float]) -> float:
    """Evidence-weighted signed agreement with a target, in [-1, 1].

    Mirrors :meth:`MoodAnalyzer._score`: axes without textual evidence are
    ignored, and the result is damped by how much evidence there is overall.
    """
    num = den = 0.0
    total_hits = 0
    for v, h, t in zip(values, hits, target):
        if not h:
            continue
        c = h / (h + 2.0)
        num += c * v * t
        den += c * abs(v)
        total_hits += h
    if den == 0:
        return 0.0
    coverage = total_hits / (total_hits + 4.0)
    return coverage * num / den


class CorpusMoodIndex:
    def __init__(self, kb: HermesKB, analyzer: MoodAnalyzer):
        self.kb = kb
        self.analyzer = analyzer
        self.ids: List[str] = []
        self.values = array("f")
        self.hits = array("H")
        self._pos: Dict[str, int] = {}
        self._load_or_build()

    def _load_or_build(self) -> None:
        cache = self.kb.cache
        meta = cache.load_json("mood_index_meta")
        vals = cache.load_array("mood_index_values", "f")
        hits = cache.load_array("mood_index_hits", "H")
        if (isinstance(meta, dict) and meta.get("version") == INDEX_VERSION and vals is not None
                and hits is not None and len(vals) == len(meta["ids"]) * DIM == len(hits)):
            self.ids, self.values, self.hits = meta["ids"], vals, hits
        else:
            self._build()
            cache.save_json("mood_index_meta", {"version": INDEX_VERSION, "ids": self.ids})
            cache.save_array("mood_index_values", self.values)
            cache.save_array("mood_index_hits", self.hits)
        self._pos = {pid: i for i, pid in enumerate(self.ids)}

    def _build(self) -> None:
        for p in self.kb.poems:
            r = self.analyzer.read_axes("，".join(p.lines))
            self.ids.append(p.poem_id)
            self.values.extend(r.values)
            self.hits.extend(min(h, 65535) for h in r.hits)

    def __len__(self) -> int:
        return len(self.ids)

    def vector(self, poem_id: str) -> Optional[Tuple[List[float], List[int]]]:
        i = self._pos.get(poem_id)
        if i is None:
            return None
        return list(self.values[i * DIM:(i + 1) * DIM]), list(self.hits[i * DIM:(i + 1) * DIM])

    def score(self, poem_id: str, target: Sequence[float]) -> float:
        v = self.vector(poem_id)
        return agreement(v[0], v[1], target) if v else 0.0

    def nearest(self, target: Sequence[float], k: int = 50,
                restrict: Optional[Iterable[str]] = None) -> List[Tuple[str, float]]:
        """Top-k poems by agreement with ``target`` (optionally within ``restrict``)."""
        if restrict is None:
            idxs: Iterable[int] = range(len(self.ids))
        else:
            idxs = [self._pos[p] for p in restrict if p in self._pos]
        scored = []
        vals, hits = self.values, self.hits
        for i in idxs:
            base = i * DIM
            s = agreement(vals[base:base + DIM], hits[base:base + DIM], target)
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [(self.ids[i], s) for s, i in scored[:k]]


_indexes: Dict[int, CorpusMoodIndex] = {}
_lock = threading.Lock()


def get_mood_index(kb: HermesKB, analyzer: MoodAnalyzer) -> CorpusMoodIndex:
    key = id(kb)
    with _lock:
        if key not in _indexes:
            _indexes[key] = CorpusMoodIndex(kb, analyzer)
        return _indexes[key]
