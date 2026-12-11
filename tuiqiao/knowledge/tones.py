"""Tone resolution (平仄) with explicit confidence.

Each character resolves to a :class:`ToneInfo` combining two evidence layers:

1. **Dictionary** — Guangyun readings (via Hermes), bridged through
   same-character glyph variants when the table files a character under a
   historical form (乘 → 乗).  A character whose readings all fall in one
   class is *determinate*.
2. **Usage** — for dictionary-ambiguous characters, and for characters the
   dictionary does not resolve at all, the corpus-calibrated prior from
   :mod:`tuiqiao.knowledge.corpus_stats` (template-implied tones in strongly
   regulated verse).  Strong priors make a character *probable*; everything
   else stays *ambiguous* and is never treated as an error.
3. **Semantic variant** — as a last resort for unresolved characters, the
   tone class of an interchangeable character (Unihan kSemanticVariant, ~95 %
   agreement).  Weak evidence: shown, never used to declare an error.

The verifier uses three outcomes per position — ``ok``, ``violation`` (a
determinate mismatch), ``risky`` (a probable mismatch: reported as a warning
with the vote counts as evidence) — plus ``unknown``.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

from .corpus_stats import get_stats, tone_prior
from .hermes import HermesKB

PING, ZE = "平", "仄"

#: Thresholds for promoting a usage prior to "probable".
STRONG_N, STRONG_P = 6, 0.80
WEAK_N, WEAK_P = 3, 0.70


@dataclass(frozen=True)
class ToneInfo:
    char: str
    dict_tones: Tuple[str, ...]      # Guangyun tone classes present (平/上/去/入)
    dictionary: str                  # 平 | 仄 | 两读 | 无考
    effective: Optional[str]         # 平 | 仄 | None (undetermined)
    confidence: str                  # dictionary | usage-strong | usage-weak | variant | ambiguous | unknown
    p_ping: Optional[float] = None   # usage prior P(平) for ambiguous characters
    votes: int = 0                   # usage observations behind p_ping
    rusheng: bool = False            # has an entering-tone (入声) reading
    via: str = ""                    # glyph variant the evidence was found under

    @property
    def determinate(self) -> bool:
        return self.confidence == "dictionary"

    def can_be(self, tone: str) -> bool:
        """Whether *some* reading of the character has ``tone`` (平 or 仄)."""
        if self.dictionary == "两读":
            return True
        if self.dictionary == "无考":
            return True
        return self.dictionary == tone

    def mark(self) -> str:
        """Compact mark for prompts/UI: ○ 平, ● 仄, ◐ ambiguous, ？ unknown."""
        if self.effective == PING:
            return "○" if self.determinate else "◌"
        if self.effective == ZE:
            return "●" if self.determinate else "◍"
        return "◐" if self.dictionary == "两读" else "？"

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"char": self.char, "dictionary": self.dictionary, "effective": self.effective,
             "confidence": self.confidence, "dict_tones": list(self.dict_tones)}
        if self.p_ping is not None:
            d["p_ping"] = round(self.p_ping, 3)
            d["votes"] = self.votes
        if self.rusheng:
            d["rusheng"] = True
        if self.via:
            d["via"] = self.via
        return d


class ToneResolver:
    def __init__(self, kb: HermesKB, use_usage_priors: bool = True):
        self.kb = kb
        self._stats: Optional[Dict] = None
        self.use_usage_priors = use_usage_priors
        self._info = lru_cache(maxsize=16384)(self._compute)

    @property
    def stats(self) -> Dict:
        if self._stats is None:
            self._stats = get_stats(self.kb) if (self.use_usage_priors and self.kb.ready) else {}
        return self._stats

    def info(self, ch: str) -> ToneInfo:
        return self._info(self.kb.t2s(ch)[:1] if ch else "")

    def _usage(self, ch: str) -> Tuple[Optional[str], str, Optional[float], int]:
        p, n = tone_prior(self.stats, ch) if self.stats else (None, 0)
        if p is not None:
            if n >= STRONG_N and (p >= STRONG_P or p <= 1 - STRONG_P):
                return (PING if p >= 0.5 else ZE), "usage-strong", p, n
            if n >= WEAK_N and (p >= WEAK_P or p <= 1 - WEAK_P):
                return (PING if p >= 0.5 else ZE), "usage-weak", p, n
        return None, "ambiguous", p, n

    def _compute(self, ch: str) -> ToneInfo:
        readings, via = self.kb.readings_via(ch) if ch else ([], "")
        tones = tuple(sorted({r["tone"] for r in readings}, key="平上去入".index))
        rusheng = "入" in tones
        if not tones:
            effective, conf, p, n = self._usage(ch)
            if effective is not None:
                return ToneInfo(ch, (), "无考", effective, conf, p, n)
            sem = self.kb.variants.semantic_search(ch, lambda y: bool(self.kb.readings_direct(y))) if ch else []
            classes = {PING if r["tone"] == "平" else ZE for y in sem for r in self.kb.readings_direct(y)}
            if len(classes) == 1:
                return ToneInfo(ch, (), "无考", classes.pop(), "variant", p, n, via="".join(sem))
            return ToneInfo(ch, (), "无考", None, "unknown", p, n)
        has_ping, has_ze = "平" in tones, any(t != "平" for t in tones)
        if not (has_ping and has_ze):
            tone = PING if has_ping else ZE
            return ToneInfo(ch, tones, tone, tone, "dictionary", rusheng=rusheng, via=via)
        effective, conf, p, n = self._usage(ch)
        return ToneInfo(ch, tones, "两读", effective, conf, p, n, rusheng, via)

    # ── convenience ───────────────────────────────────────────────────
    def check(self, ch: str, required: str) -> Tuple[str, ToneInfo]:
        """Compare a character with a required tone (平/仄).

        Returns ``(outcome, info)`` with outcome ∈ ok | violation | risky | unknown.
        """
        info = self.info(ch)
        if required not in (PING, ZE):
            return "ok", info
        if info.determinate:
            return ("ok" if info.effective == required else "violation"), info
        if info.effective is None:
            return "unknown", info
        if info.effective == required:
            return "ok", info
        return ("risky" if info.confidence == "usage-strong" else "unknown"), info

    def pattern(self, line: str) -> str:
        """Effective tone marks for a line: 平/仄/？ per character."""
        out = []
        for c in self.kb.cjk_chars(line):
            e = self.info(c).effective
            out.append(e or "？")
        return "".join(out)


_resolvers: Dict[int, ToneResolver] = {}


def get_tone_resolver(kb: HermesKB) -> ToneResolver:
    key = id(kb)
    if key not in _resolvers:
        _resolvers[key] = ToneResolver(kb)
    return _resolvers[key]
