"""Tone-annotated diction palettes.

A palette answers "which words create this atmosphere, and which of them fit
the tone slots I have?".  Words come from three sources, each labelled:

* ``mood``   — the atlas palette/diction of the target moods;
* ``theme``  — imagery forms suggested by the theme (Hermes lexicon);
* ``corpus`` — bigrams *mined* from the classical poems closest to the target
  atmosphere, ranked by log-odds against the whole corpus (so they are
  characteristic, not merely frequent).

Every word carries its tone marks (○ 平, ● 仄, ◐ 两读, ？ unknown) from the
calibrated tone resolver, so a drafter can pick 平平 or 仄仄 words directly.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..knowledge.hermes import HermesKB
from ..knowledge.ngrams import EXCLUDED_GENRES, FUNCTION_CHARS, BigramTable
from ..knowledge.tones import ToneResolver
from ..poetics.forms import FormSpec
from ..poetics.moods import MoodSpec
from .exemplars import GENRE_FAMILY
from .mood_index import CorpusMoodIndex


@dataclass
class WordItem:
    word: str
    tones: str           # ○●◐？ marks
    pattern: str         # 平/仄/？ per character
    source: str          # mood | theme | corpus
    weight: float

    def to_dict(self) -> Dict:
        return {"word": self.word, "tones": self.tones, "pattern": self.pattern,
                "source": self.source, "weight": round(self.weight, 3)}


class DictionPalette:
    def __init__(self, kb: HermesKB, tones: ToneResolver, bigrams: BigramTable, mood_index: CorpusMoodIndex):
        self.kb = kb
        self.tones = tones
        self.bigrams = bigrams
        self.mood_index = mood_index

    def _annotate(self, word: str, source: str, weight: float) -> WordItem:
        infos = [self.tones.info(c) for c in word]
        return WordItem(word, "".join(i.mark() for i in infos),
                        "".join(i.effective or "？" for i in infos), source, weight)

    def theme_imagery(self, theme: str) -> List[str]:
        lex = self.kb.lexicon
        text = self.kb.t2s(theme or "")
        keys: List[str] = []
        for hint, info in lex.MOOD_HINTS.items():
            if hint in text:
                keys.extend(info.get("imagery", []))
        for key, forms in lex.IMAGERY.items():
            if key in text or any(f in text for f in forms if len(f) > 1):
                keys.append(key)
        words: List[str] = []
        for key in dict.fromkeys(keys):
            for f in lex.IMAGERY.get(key, []):
                if len(f) == 2 and f not in words:
                    words.append(f)
        return words

    def mine(self, spec: MoodSpec, form: Optional[FormSpec] = None, n_poems: int = 300,
             top: int = 30) -> List[tuple]:
        restrict = None
        if form is not None and form.family in ("jinti", "ci", "gufeng"):
            fam = form.family
            restrict = [p.poem_id for p in self.kb.poems if GENRE_FAMILY.get(p.genre) == fam]
        near = self.mood_index.nearest(spec, k=n_poems * 2, restrict=restrict)
        counts: Counter = Counter()     # document frequency over distinct poems
        seen_texts = set()
        used = 0
        for pid, _ in near:
            p = self.kb.poem(pid)
            if p.genre in EXCLUDED_GENRES:     # mined diction must stay in the classical register
                continue
            key = self.kb.t2s("".join(p.lines[:2]))
            if key in seen_texts:       # the same poem recurs across anthologies
                continue
            seen_texts.add(key)
            used += 1
            grams = set()
            for ln in p.lines:
                s = self.kb.t2s("".join(self.kb.cjk_chars(ln)))
                for i in range(len(s) - 1):
                    bg = s[i:i + 2]
                    if bg[0] in FUNCTION_CHARS or bg[1] in FUNCTION_CHARS or bg[0] == bg[1]:
                        continue
                    grams.add(bg)
            counts.update(grams)
            if used >= n_poems:
                break
        n_m = sum(counts.values()) or 1
        n_g = self.bigrams.total or 1
        scored = []
        for bg, c in counts.items():
            if c < 3:
                continue
            g = self.bigrams.count(bg)
            lo = math.log((c + 0.5) / n_m) - math.log((g + 0.5) / n_g)
            if lo > 0.7:
                scored.append((lo * math.sqrt(c), bg, c))
        scored.sort(reverse=True)
        return scored[:top]

    def build(self, spec: MoodSpec, theme: str = "", form: Optional[FormSpec] = None, k: int = 40) -> List[WordItem]:
        items: Dict[str, WordItem] = {}

        def add(word: str, source: str, weight: float) -> None:
            word = self.kb.t2s(word)
            if len(word) < 2 or word in items:
                return
            items[word] = self._annotate(word, source, weight)

        for i, w in enumerate(spec.palette):
            add(w, "mood", 1.0 - i * 0.02)
        for w in spec.diction:
            if len(w) > 1:
                add(w, "mood", 0.7)
        for w in self.theme_imagery(theme)[:16]:
            add(w, "theme", 0.75)
        if self.kb.ready:
            mined = self.mine(spec, form)
            top = mined[0][0] if mined else 1.0
            for s, bg, _ in mined:
                add(bg, "corpus", 0.3 + 0.4 * s / top)
        ranked = sorted(items.values(), key=lambda it: -it.weight)
        return ranked[:k]

    @staticmethod
    def prompt_block(items: List[WordItem]) -> str:
        groups: Dict[str, List[str]] = {}
        for it in items:
            key = it.pattern if all(c in "平仄" for c in it.pattern) else "其他"
            groups.setdefault(key, []).append(f"{it.word}{it.tones}")
        order = ["平平", "平仄", "仄平", "仄仄"]
        lines = [f"  {k}：{' '.join(groups[k])}" for k in order if k in groups]
        lines += [f"  {k}：{' '.join(v)}" for k, v in groups.items() if k not in order]
        return "\n".join(lines)
