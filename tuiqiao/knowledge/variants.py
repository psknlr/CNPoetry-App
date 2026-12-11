"""Glyph-variant bridge for dictionary lookups.

The Guangyun table (韵典网 transcription, via Hermes) files many characters
under historical glyph forms — 乗 for 乘, 戸 for 户, 衞 for 卫 — so a modern
text can miss a reading that the dictionary does have.  Two graphs derived
from the Unicode Unihan database (``data/glyph_variants.json``, built by
``tools/build_glyph_variants.py``) close part of that gap:

* **same** — one character, different glyphs (traditional/simplified, Z-,
  compatibility and Japanese old/new variants), plus the inverse of Hermes'
  own traditional→simplified table.  Measured tone-class agreement on pairs
  where both sides have readings: ~99.8 %.  Used as dictionary evidence.
* **semantic** — interchangeable characters (~95 % agreement).  Only ever
  used as *weak* evidence, never to declare an error.

Characters that neither graph resolves fall back on corpus usage
(:mod:`tuiqiao.knowledge.corpus_stats`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Set, Tuple

DATA = Path(__file__).resolve().parent / "data" / "glyph_variants.json"
MAX_DEPTH = 2


class GlyphVariants:
    def __init__(self, t2s_table: Optional[Mapping] = None, path: Path = DATA):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):     # data file missing: degrade to the t2s inverse
            data = {}
        self.source = data.get("source", "")
        self._same: Dict[str, str] = data.get("same", {})
        self._semantic: Dict[str, str] = data.get("semantic", {})
        self._inverse: Dict[str, Set[str]] = {}
        for k, v in (t2s_table or {}).items():
            a = chr(k) if isinstance(k, int) else k
            b = v if isinstance(v, str) else (chr(v) if isinstance(v, int) else "")
            if len(a) == 1 and len(b) == 1 and a != b:
                self._inverse.setdefault(b, set()).add(a)

    def same(self, ch: str) -> Set[str]:
        return set(self._same.get(ch, "")) | self._inverse.get(ch, set())

    def semantic(self, ch: str) -> Set[str]:
        return set(self._semantic.get(ch, ""))

    def search(self, ch: str, accept: Callable[[str], bool], depth: int = MAX_DEPTH) -> Tuple[List[str], int]:
        """Nearest same-character variants satisfying ``accept`` (breadth-first).

        Returns every accepted variant at the first depth that has one, so a
        character whose glyph was split across forms gets all their readings.
        """
        seen, frontier = {ch}, [ch]
        for d in range(1, depth + 1):
            nxt: List[str] = []
            for x in frontier:
                for y in sorted(self.same(x)):
                    if y not in seen:
                        seen.add(y)
                        nxt.append(y)
            hits = [y for y in nxt if accept(y)]
            if hits:
                return hits, d
            frontier = nxt
        return [], 0

    def semantic_search(self, ch: str, accept: Callable[[str], bool]) -> List[str]:
        """Direct semantic variants satisfying ``accept`` (weak evidence)."""
        return [y for y in sorted(self.semantic(ch)) if accept(y)]
