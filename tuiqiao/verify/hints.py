"""Tone-aware substitution hints: 「此字应仄，可换……」.

A violation report is only useful to a poet — or a model revising a draft —
if it says what *could* go there.  Candidates are characters whose tone is
certain (dictionary-determinate) and that are attested next to the
neighbouring characters in the corpus (bigram contexts on both sides score
highest), lightly boosted by the target mood's palette.  Rhyme positions draw
on the rhyme's members ranked by how often poets actually rhymed on them.

Characters already used elsewhere in the poem are excluded, so a hint never
creates a new 重字.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from ..knowledge.ngrams import FUNCTION_CHARS
from ..knowledge.originality import _CJK_RUN

if TYPE_CHECKING:  # pragma: no cover
    from ..retrieval.library import Library
    from ..retrieval.palette import WordItem

MIN_FREQ = 20          # ignore characters rarer than this in the corpus
FALLBACK_POOL = 2500   # most frequent characters used when no context exists

#: Vernacular particles common in 曲 but out of place as substitutes in 诗/词.
#: Characters of the modern vernacular that classical verse does not use.
VERNACULAR = frozenset("的了么们呢吗啊呀吧哩咱俺您咋这哪你她很啦嘛哦呗喽")


class SubstitutionHints:
    def __init__(self, lib: Library):
        self.lib = lib
        self._by_freq: Optional[List[str]] = None

    # ── helpers ───────────────────────────────────────────────────────
    @property
    def _freq(self) -> Dict[str, int]:
        return self.lib.tones.stats.get("char_freq", {})

    def _frequent(self) -> List[str]:
        if self._by_freq is None:
            f = self._freq
            self._by_freq = sorted(f, key=lambda c: -f[c])[:FALLBACK_POOL]
        return self._by_freq

    def _fold(self, s: str) -> str:
        return self.lib.kb.t2s(s)

    def _has_tone(self, ch: str, tone: Optional[str]) -> bool:
        """Certain enough to recommend: dictionary-determinate or strongly attested."""
        if tone not in ("平", "仄"):
            return True
        info = self.lib.tones.info(ch)
        return info.effective == tone and info.confidence in ("dictionary", "usage-strong")

    def _context(self, line: str, pos: int) -> Tuple[Optional[str], Optional[str]]:
        s = self._fold(line)
        left = s[pos - 1] if pos > 0 else None
        right = s[pos + 1] if pos + 1 < len(s) else None
        return left, right

    @staticmethod
    def _cjk(ch: str) -> bool:
        return bool(_CJK_RUN.fullmatch(ch))

    # ── single characters ─────────────────────────────────────────────
    def chars(self, line: str, pos: int, tone: Optional[str], *, exclude: Iterable[str] = (),
              boost: FrozenSet[str] = frozenset(), k: int = 8) -> List[str]:
        """Characters of ``tone`` that fit between the neighbours of ``line[pos]``."""
        if not (0 <= pos < len(line)):
            return []
        bg = self.lib.bigrams
        left, right = self._context(line, pos)
        current = self._fold(line[pos])
        skip: Set[str] = {self._fold(x) for x in exclude} | {current} | VERNACULAR
        cands: Dict[str, List[int]] = {}
        if left:
            for x, n in bg.followers(left).items():
                cands[x] = [n, 0]
        if right:
            for x, n in bg.predecessors(right).items():
                cands.setdefault(x, [0, 0])[1] = n
        freq = self._freq
        scored: List[Tuple[float, str]] = []
        for x, (cl, cr) in cands.items():
            if x in skip or not self._cjk(x) or freq.get(x, 0) < MIN_FREQ:
                continue
            if not self._has_tone(x, tone):
                continue
            s = math.log1p(cl) + math.log1p(cr) + (1.0 if (cl and cr) else 0.0)
            if x in boost:
                s += 0.8
            scored.append((s, x))
        if len(scored) < k:   # thin context: top up with frequent characters
            have = {x for _, x in scored}
            for x in self._frequent():
                if x in skip or x in have or not self._has_tone(x, tone):
                    continue
                scored.append((0.1 * (1.0 if x in boost else 0.0), x))
                if len(scored) >= 3 * k:
                    break
        scored.sort(key=lambda t: (-t[0], -freq.get(t[1], 0)))
        return [x for _, x in scored[:k]]

    # ── rhyme feet ────────────────────────────────────────────────────
    def rhyme_chars(self, line: str, pos: int, members: Sequence[str], *,
                    exclude: Iterable[str] = (), boost: FrozenSet[str] = frozenset(),
                    k: int = 8) -> List[str]:
        """Rank rhyme members for the foot at ``line[pos]`` by left context and usage."""
        if not members:
            return []
        left, _ = self._context(line, pos) if 0 <= pos < len(line) else (None, None)
        follow = self.lib.bigrams.followers(left) if left else {}
        skip = {self._fold(x) for x in exclude}
        if 0 <= pos < len(line):
            skip.add(self._fold(line[pos]))
        n = len(members)
        scored = []
        for rank, x in enumerate(members):
            if x in skip or x in VERNACULAR:
                continue
            s = math.log1p(follow.get(x, 0)) + 1.5 * (1 - rank / n) + (0.8 if x in boost else 0.0)
            if x in FUNCTION_CHARS:
                s -= 2.0              # 虚字 rarely make good rhyme feet
            scored.append((s, x))
        scored.sort(key=lambda t: -t[0])
        return [x for _, x in scored[:k]]

    def rhyme_members(self, rhyme: str, *, exclude: Iterable[str] = (), k: int = 120) -> List[str]:
        return self.lib.rhymes.candidates(rhyme, k=k, exclude=list(exclude))

    def section_members(self, section: str, tone_class: str, *, exclude: Iterable[str] = (),
                        k: int = 120) -> List[str]:
        """Rhyme-foot candidates of a 词林正韵 section in one tone class."""
        out: List[str] = []
        seen: Set[str] = set()
        rhymes = [r for r in self.lib.rhymes.all(tone_class) if section in r.cilin]
        pools = [self.lib.rhymes.candidates(r.name, k=k, exclude=list(exclude)) for r in rhymes]
        for i in range(k):            # interleave the section's rhymes, best members first
            for pool in pools:
                if i < len(pool) and pool[i] not in seen:
                    seen.add(pool[i])
                    out.append(pool[i])
            if len(out) >= k:
                break
        return out[:k]

    # ── words from a diction palette ──────────────────────────────────
    @staticmethod
    def words(items: Sequence[WordItem], pattern: str, *, exclude: Iterable[str] = (),
              k: int = 6) -> List[str]:
        """Palette words whose (certain) tones fit ``pattern`` (平/仄/中 per char)."""
        skip = set(exclude)
        out = []
        for it in items:
            w = it.word
            if len(w) != len(pattern) or w in skip:
                continue
            if all(p == "中" or t == p for p, t in zip(pattern, it.pattern)):
                out.append(w)
            if len(out) >= k:
                break
        return out


def mood_boost(palette: Iterable[str]) -> FrozenSet[str]:
    """Characters of a mood palette (for hint boosting)."""
    chars: Set[str] = set()
    for w in palette:
        chars.update(w)
    return frozenset(chars)
