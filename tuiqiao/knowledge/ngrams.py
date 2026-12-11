"""Corpus character-bigram statistics (within clauses).

Used to mine mood-characteristic diction (log-odds against the whole corpus)
and to rank substitution candidates by attested contexts.  Only bigrams seen
at least twice are kept, which removes most noise and keeps the cached table
small.
"""
from __future__ import annotations

import threading
from collections import Counter
from typing import Dict, Optional, Tuple

from .hermes import HermesKB
from .originality import get_originality

NGRAM_VERSION = 1
MIN_COUNT = 2

#: Function characters excluded when mining *content* diction.
FUNCTION_CHARS = frozenset(
    "之乎者也而其以于与为所何不无有是在此已未欲更还又亦皆莫谁犹尚将来去中上下里"
    "一二三两我君吾余尔汝自相如若似兮矣焉哉耶耳乃则且但只唯惟岂复每各几那这个们了着得的地么")


class BigramTable:
    def __init__(self, kb: HermesKB):
        self.kb = kb
        self.counts: Dict[str, int] = {}
        self.total = 0
        self._fol: Optional[Dict[str, Dict[str, int]]] = None
        self._pre: Optional[Dict[str, Dict[str, int]]] = None
        self._load_or_build()

    def _load_or_build(self) -> None:
        data = self.kb.cache.load_json("bigrams")
        if isinstance(data, dict) and data.get("version") == NGRAM_VERSION:
            self.counts, self.total = data["counts"], data["total"]
            return
        idx = get_originality(self.kb)
        c: Counter = Counter()
        for clause in idx._text.split("\n"):
            for i in range(len(clause) - 1):
                c[clause[i:i + 2]] += 1
        self.total = sum(c.values())
        self.counts = {k: v for k, v in c.items() if v >= MIN_COUNT}
        self.kb.cache.save_json("bigrams", {"version": NGRAM_VERSION, "counts": self.counts,
                                            "total": self.total})

    def count(self, bigram: str) -> int:
        return self.counts.get(bigram, 0)

    # ── context indexes (built on first use) ─────────────────────────
    def _neighbour_index(self) -> Tuple[Dict[str, Dict[str, int]], Dict[str, Dict[str, int]]]:
        with _lock:
            if self._fol is None or self._pre is None:
                fol: Dict[str, Dict[str, int]] = {}
                pre: Dict[str, Dict[str, int]] = {}
                for bg, n in self.counts.items():
                    fol.setdefault(bg[0], {})[bg[1]] = n
                    pre.setdefault(bg[1], {})[bg[0]] = n
                self._fol, self._pre = fol, pre
            return self._fol, self._pre

    def followers(self, ch: str) -> Dict[str, int]:
        """Characters attested right after ``ch`` within a clause, with counts."""
        return self._neighbour_index()[0].get(ch, {})

    def predecessors(self, ch: str) -> Dict[str, int]:
        """Characters attested right before ``ch`` within a clause, with counts."""
        return self._neighbour_index()[1].get(ch, {})


_tables: Dict[int, BigramTable] = {}
_lock = threading.RLock()


def get_bigrams(kb: HermesKB) -> BigramTable:
    key = id(kb)
    with _lock:
        if key not in _tables:
            _tables[key] = BigramTable(kb)
        return _tables[key]
