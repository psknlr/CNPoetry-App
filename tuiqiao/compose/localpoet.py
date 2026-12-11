"""LocalPoet: the deterministic offline poet.

It writes form-correct drafts without any language model, so Tuiqiao works
offline and its whole pipeline can be tested reproducibly:

* each line is a beam search over the corpus character-bigram model
  (≈1.4 M bigrams from 26 720 poems);
* the tone template is a hard constraint at the positions that 「一三五不论，
  二四六分明」 fixes, and at the 孤平-critical position of 平收 lines, so
  孤平 and 三平尾 cannot arise; rhyme feet come from the chosen rhyme;
* the mood palette, the theme and the conception's image plan steer the
  search (image words are placed on word boundaries of the line's rhythm);
* no character repeats across the poem, and no five-character run may occur
  in the corpus (the originality index rejects copied phrasing).

Offline output is grammatical-sounding classical diction, not literature;
the README is explicit about this.  Literary quality comes from Claude.
"""
from __future__ import annotations

import hashlib
import math
import random
import re
import threading
from collections import Counter
from dataclasses import dataclass, replace
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..knowledge.ngrams import FUNCTION_CHARS
from ..retrieval.library import Library
from ..verify.hints import VERNACULAR

PING, ZE, ANY = "平", "仄", "中"

#: Words that open the turn (转) of a quatrain or the closing couplet.
TURN_WORDS = ("忽", "谁", "何", "却", "唯", "犹", "欲", "莫", "遥", "试", "不知", "何处", "谁家",
              "唯有", "惟余", "犹记", "欲问", "莫道", "遥知", "试问", "却怜", "忽闻")
#: Characters never placed at a line end (they dangle in classical lines).
NO_END = frozenset("之其以于与为所而且乃则亦皆更还又将向在从自把被和及")

#: Characters the offline poet never writes: they pull lines towards the vernacular.
_PLAIN = frozenset("个")
#: Penalty for a strong word straddling a fixed rhythm boundary (word chaining such as
#: 将军|师父|母), and the conditional probability that marks a pair as a word.
_CHAIN_COST = 0.9
_CHAIN_P = 0.04

_BEAM = 48
_FANOUT = 60
_ALPHA = 0.5
#: Seeded score noise: different candidates explore different lines.
_NOISE = 0.9
#: Bonus for completing a required word: large enough to dominate the line score.
_MUST_BONUS = 8.0


def stable_seed(*parts: object) -> int:
    h = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:12], 16)


def free_positions(template: str) -> Set[int]:
    """Positions where the template's tone is a preference, not a requirement.

    「一三五不论」 frees the first (and in 7-character lines the third)
    position — except the position whose 仄 would make a 平收 line 孤平.
    """
    m = len(template)
    free = {0} if m <= 5 else {0, 2}
    if template.endswith(ZE + ZE + PING):        # B-type line: guard against 孤平
        free.discard(m - 5)
    return free


@dataclass
class LineSpec:
    template: str                          # 平/仄/中 per position
    strict: Set[int]                       # positions that must match
    rhyme: Optional[Sequence[str]] = None  # allowed feet (None: no rhyme here)
    first: Optional[str] = None            # acrostic character
    words: Optional[Dict[str, float]] = None   # word → bonus for this line
    turn: bool = False
    must: Optional[str] = None             # a two-character word the line must contain

    @classmethod
    def regulated(cls, template: str, **kw) -> LineSpec:
        free = free_positions(template)
        strict = {i for i in range(len(template)) if i not in free and template[i] != ANY}
        return cls(template=template, strict=strict, **kw)

    @classmethod
    def from_slots(cls, tones: str, **kw) -> LineSpec:
        """A 词 clause: 平/仄 marks are strict, 中 (⊙) is free."""
        return cls(template=tones, strict={i for i, t in enumerate(tones) if t != ANY}, **kw)


class LocalPoet:
    def __init__(self, lib: Library):
        self.lib = lib
        self.kb = lib.kb
        self.tones = lib.tones
        self.bigrams = lib.bigrams
        self._starts: Optional[Counter] = None
        self._totals: Dict[str, int] = {}
        self._lock = threading.Lock()
        freq = self.bigrams.unigrams          # classical register only (no 元曲)
        ranked = sorted(freq, key=lambda c: -freq[c])
        self.common: Set[str] = {c for c in ranked[:3500] if c not in VERNACULAR}
        self.freq = freq

    # ── statistics ───────────────────────────────────────────────────
    @property
    def starts(self) -> Counter:
        """How often each character opens a clause in the corpus."""
        with self._lock:
            if self._starts is None:
                cached = self.kb.cache.load_json("localpoet_starts_v1")
                if isinstance(cached, dict):
                    self._starts = Counter(cached)
                else:
                    counts: Counter = Counter()
                    for p in self.kb.poems:
                        for ln in p.lines:
                            for clause in re.split(r"[，。！？；、,.!?;\s]+", self.kb.t2s(ln)):
                                if clause:
                                    counts[clause[0]] += 1
                    self._starts = Counter({c: n for c, n in counts.items() if n >= 3})
                    self.kb.cache.save_json("localpoet_starts_v1", dict(self._starts))
            return self._starts

    def _total(self, ch: str) -> int:
        t = self._totals.get(ch)
        if t is None:
            t = sum(self.bigrams.followers(ch).values())
            self._totals[ch] = t
        return t

    def _logp(self, prev: str, ch: str) -> float:
        c = self.bigrams.followers(prev).get(ch, 0)
        return math.log((c + _ALPHA) / (self._total(prev) + _ALPHA * 4000))

    # ── tone tests ───────────────────────────────────────────────────
    def tone_fits(self, ch: str, tone: str) -> Optional[bool]:
        """True/False when the tone is known well enough; None when uncertain."""
        if tone == ANY:
            return True
        info = self.tones.info(ch)
        if info.determinate:
            return info.effective == tone
        if info.confidence == "usage-strong" and info.effective is not None:
            return info.effective == tone
        return None

    # ── one line ─────────────────────────────────────────────────────
    def line(self, spec: LineSpec, *, used: Set[str], boost: Dict[str, float],
             rng: random.Random, avoid: Iterable[str] = (),
             penalties: Optional[Dict[str, float]] = None) -> Optional[str]:
        """Best line for ``spec``; ``penalties`` maps words that clash with the mood to costs."""
        m = len(spec.template)
        banned = set(avoid) | VERNACULAR | _PLAIN
        fixed = (2,) if m < 7 else (2, 4)          # boundaries of 2|2|3 and 2|3 that never move
        words = {w: b for w, b in (spec.words or {}).items() if len(w) == 2}
        must = spec.must if spec.must and len(spec.must) == 2 else None
        if must:
            words[must] = max(words.get(must, 0.0), _MUST_BONUS)
            banned -= set(must)
        starters: Dict[str, float] = {}
        for w, bonus in words.items():
            starters[w[0]] = max(starters.get(w[0], 0.0), bonus)
        pen = penalties or {}
        beams: List[Tuple[float, str]] = [(0.0, "")]
        for i in range(m):
            tone = spec.template[i]
            last = i == m - 1
            new: List[Tuple[float, str]] = []
            for score, prefix in beams:
                for ch, base in self._options(prefix, i, spec, boost, rng):
                    acrostic = i == 0 and spec.first == ch
                    required = must is not None and ch in must
                    doubled = required and must is not None and must[0] == must[1]
                    if not acrostic and (ch in banned or (ch in prefix and not doubled)
                                         or (ch in used and not required)):
                        continue
                    fit = self.tone_fits(ch, tone)
                    if i in spec.strict:
                        if fit is not True:
                            continue
                        s = 0.0
                    else:
                        s = 0.35 if fit else (-0.35 if fit is False else -0.9)
                    if last:
                        if spec.rhyme is not None and ch not in spec.rhyme:
                            continue
                        if ch in NO_END:
                            continue
                    if ch in FUNCTION_CHARS and sum(c in FUNCTION_CHARS for c in prefix) >= 1:
                        s -= 1.2
                    s += boost.get(ch, 0.0) - pen.get(ch, 0.0)
                    if ch in starters and not last and self._word_slot(i, m):
                        s += 0.5 * starters[ch]
                    if prefix:
                        pair = prefix[-1] + ch
                        pair_bonus = words.get(pair)
                        if pair_bonus and self._word_slot(i - 1, m):
                            s += pair_bonus
                        s -= pen.get(pair, 0.0)
                        if i in fixed and self._is_word(prefix[-1], ch):
                            s -= _CHAIN_COST
                    s += rng.random() * _NOISE
                    if spec.turn and i <= 1 and (ch in TURN_WORDS or (prefix + ch) in TURN_WORDS):
                        s += 1.0
                    new.append((score + base + s, prefix + ch))
            if not new:
                return None
            new.sort(key=lambda t: -t[0])
            # keep the beam diverse: at most four continuations of one prefix
            per: Counter = Counter()
            beams = []
            for sc, text in new:
                key = text[:-1]
                if per[key] >= 4:
                    continue
                per[key] += 1
                beams.append((sc, text))
                if len(beams) >= _BEAM:
                    break
        orig = self.lib.originality
        for _, text in beams:
            if must and must not in text:
                continue
            if orig.copy_free(text):
                return text
        return None

    def can_host(self, spec: LineSpec, word: str) -> bool:
        """Whether ``word`` fits a word slot of the line without breaking a strict tone."""
        return self._host_slot(spec, word) is not None

    def _host_slot(self, spec: LineSpec, word: str) -> Optional[int]:
        m = len(spec.template)
        for start in range(m - 1):
            if not self._word_slot(start, m) or (start == 0 and spec.first):
                continue
            if start + 1 == m - 1 and spec.rhyme is not None and word[1] not in spec.rhyme:
                continue
            if all(self.tone_fits(ch, spec.template[start + k]) is True
                   for k, ch in enumerate(word) if (start + k) in spec.strict):
                return start
        return None

    def assign_required(self, specs: Sequence[LineSpec], words: Sequence[str]) -> List[LineSpec]:
        """Give each required word to a line whose tone pattern can host it (spread out)."""
        out = list(specs)
        taken: Set[int] = set()
        for n, word in enumerate(w for w in words if len(w) == 2):
            order = sorted(range(len(out)), key=lambda i: (i in taken, abs(i - (2 * n + 1) % max(1, len(out)))))
            for i in order:
                if out[i].must is None and self.can_host(out[i], word):
                    out[i] = replace(out[i], must=word)
                    taken.add(i)
                    break
        return out

    def _is_word(self, a: str, b: str) -> bool:
        """Whether ``ab`` is a strongly bound pair (likely a word) in the corpus."""
        c = self.bigrams.followers(a).get(b, 0)
        return c >= 12 and c / max(1, self._total(a)) >= _CHAIN_P

    @staticmethod
    def _word_slot(start: int, m: int) -> bool:
        """Whether a two-character word may start at ``start`` (rhythm 2+2+3 / 2+3)."""
        return start in ((0, 2, 4, 5) if m >= 7 else (0, 2, 3))

    def _options(self, prefix: str, i: int, spec: LineSpec, boost: Dict[str, float],
                 rng: random.Random) -> List[Tuple[str, float]]:
        """Candidate next characters with their language-model score."""
        if i == 0:
            if spec.first:
                return [(spec.first, 0.0)]
            starts = self.starts
            pool = [c for c, _ in starts.most_common(260) if c in self.common]
            pool += [c for c in boost if c not in pool]
            total = sum(starts.values()) or 1
            out = [(c, math.log((starts.get(c, 0) + 1) / total) * 0.35) for c in pool]
            rng.shuffle(out)            # seeded: varies across candidates, stable across runs
            return out
        prev = prefix[-1]
        fol = self.bigrams.followers(prev)
        ranked = sorted(fol.items(), key=lambda kv: -kv[1])[:_FANOUT]
        out = [(c, self._logp(prev, c)) for c, _ in ranked if c in self.common or c in boost]
        seen = {c for c, _ in out}
        for c in boost:                   # palette characters may follow even if unattested
            if c not in seen:
                out.append((c, self._logp(prev, c)))
        if i == len(spec.template) - 1 and spec.rhyme is not None:
            for c in spec.rhyme:
                if c not in seen:
                    out.append((c, self._logp(prev, c)))
        return out

    # ── whole poems ──────────────────────────────────────────────────
    def compose(self, specs: Sequence[LineSpec], *, boost: Dict[str, float], seed: int,
                avoid: Iterable[str] = (), penalties: Optional[Dict[str, float]] = None,
                attempts: int = 3) -> List[str]:
        """Write every line in order; a line that cannot be written is retried with a new seed."""
        lines: List[str] = []
        used: Set[str] = set()
        avoid = set(avoid)
        for idx, spec in enumerate(specs):
            # characters later lines must open with (藏头) are reserved for them
            reserved = {s.first for s in specs[idx + 1:] if s.first} - {spec.first}
            text = None
            for a in range(attempts):
                rng = random.Random(stable_seed(seed, idx, a))
                text = self.line(spec, used=used, boost=boost, rng=rng, avoid=avoid | reserved,
                                 penalties=penalties)
                if text:
                    break
                if spec.must and a == 0:        # first retry: same tones, new seed
                    continue
                spec = replace(spec, strict=set(list(spec.strict)[: max(1, len(spec.strict) - 1)])
                               | ({len(spec.template) - 1} if spec.rhyme is not None else set()))
            if not text:
                text = self._fallback(spec, used)
            lines.append(text)
            used.update(text)
        return lines

    def _fallback(self, spec: LineSpec, used: Set[str]) -> str:
        """Last resort: tone-matching frequent characters (still form-correct where possible)."""
        m = len(spec.template)
        slots: List[str] = [""] * m
        if spec.first:
            slots[0] = spec.first
        if spec.must and len(spec.must) == 2:
            at = self._host_slot(spec, spec.must)
            at = at if at is not None else (2 if spec.first else 0)
            slots[at:at + 2] = list(spec.must)
        for i, tone in enumerate(spec.template):
            if slots[i]:
                continue
            pool = spec.rhyme if (i == m - 1 and spec.rhyme) else \
                sorted(self.common, key=lambda c: -self.freq.get(c, 0))
            for c in pool:
                if c in used or c in slots or c in FUNCTION_CHARS:
                    continue
                if self.tone_fits(c, tone) is not False:
                    slots[i] = c
                    break
            else:
                slots[i] = "□"
        return "".join(slots)


def mood_penalties(lib: Library, axes: Sequence[float], threshold: float = 0.3,
                   cost: float = 1.6) -> Dict[str, float]:
    """Words (and single characters) of the pole opposite to each salient mood axis."""
    lex = lib.analyzer.lexicon
    out: Dict[str, float] = {}
    for i, v in enumerate(axes):
        if abs(v) < threshold:
            continue
        for w in lex.pole_words(i, -1 if v > 0 else +1):
            out[w] = max(out.get(w, 0.0), cost * min(1.0, abs(v) + 0.3))
    return out


_poets: Dict[int, LocalPoet] = {}
_poets_lock = threading.Lock()


def get_local_poet(lib: Library) -> LocalPoet:
    with _poets_lock:
        poet = _poets.get(id(lib))
        if poet is None:
            poet = LocalPoet(lib)
            _poets[id(lib)] = poet
        return poet
