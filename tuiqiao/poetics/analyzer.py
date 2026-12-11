"""Explainable mood analysis.

The analyzer reads a text along the eight atlas axes with a hand-built
bipolar lexicon (``data/axes.json``), detects imagery and emotion surface
forms (Hermes lexicon) and ranks the 24 moods.  It is deliberately a
*transparent heuristic*: every number in a report is backed by the words that
produced it, so the composition loop can tell a language model precisely what
to change («「冷暖」应偏冷，当前偏暖：春、暖») — and so that its limits are
visible.  Its accuracy is measured, not assumed (see ``tuiqiao.eval``).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ..knowledge.hermes import HermesKB
from .moods import AXIS_NAMES, AXIS_POLES, DATA, Mood, MoodAtlas, MoodSpec

SMOOTH = 2.0              # Laplace-style smoothing of axis values
SALIENT = 0.3             # target magnitude from which an axis is checked
FIRST_PERSON = ("我", "吾", "余", "予", "侬", "妾", "身")


class AxisLexicon:
    def __init__(self) -> None:
        data = json.loads((DATA / "axes.json").read_text(encoding="utf-8"))
        self.axes = data["axes"]
        self.entries: Dict[str, List[Tuple[int, int]]] = {}
        for i, ax in enumerate(self.axes):
            for w in ax["neg_words"]:
                self.entries.setdefault(w, []).append((i, -1))
            for w in ax["pos_words"]:
                self.entries.setdefault(w, []).append((i, +1))
        # neutral words consume their characters without scoring (长安 ≠ 长 + 安)
        for w in data.get("neutral_words", []):
            self.entries.setdefault(w, [])
        self.maxlen = max(len(w) for w in self.entries)

    def tokenize(self, text: str) -> List[str]:
        """Greedy longest-match lexicon hits (non-lexicon characters skipped)."""
        out: List[str] = []
        i, n = 0, len(text)
        while i < n:
            for size in range(min(self.maxlen, n - i), 0, -1):
                w = text[i:i + size]
                if w in self.entries:
                    if self.entries[w]:
                        out.append(w)
                    i += size
                    break
            else:
                i += 1
        return out

    def pole_words(self, axis: int, sign: int) -> List[str]:
        ax = self.axes[axis]
        return list(ax["pos_words"] if sign > 0 else ax["neg_words"])


@dataclass
class AxisReading:
    values: List[float]
    hits: List[int]
    evidence: List[Dict[str, List[str]]]      # per axis: {"neg": [...], "pos": [...]}

    def confidence(self, i: int) -> float:
        return self.hits[i] / (self.hits[i] + SMOOTH)

    def to_dict(self) -> Dict:
        return {name: {"value": round(v, 3), "hits": h, "evidence": ev}
                for name, v, h, ev in zip(AXIS_NAMES, self.values, self.hits, self.evidence)}


@dataclass
class MoodAnalysis:
    reading: AxisReading
    ranking: List[Tuple[Mood, float, Dict]]
    imagery: List[str]
    emotions: Dict[str, List[str]]
    stance: str

    def to_dict(self, top_k: int = 5) -> Dict:
        return {"axes": self.reading.to_dict(),
                "moods": [{"id": m.id, "name": m.name, "score": round(s, 3), "why": why}
                          for m, s, why in self.ranking[:top_k]],
                "imagery": self.imagery, "emotions": self.emotions, "stance": self.stance}


@dataclass
class AxisIssue:
    axis: str
    target: float
    actual: float
    status: str                     # conflict | absent
    evidence: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        neg, pos = AXIS_POLES[AXIS_NAMES.index(self.axis)]
        want = pos if self.target > 0 else neg
        if self.status == "conflict":
            got = pos if self.actual > 0 else neg
            ev = "、".join(self.evidence[:5])
            msg = f"「{self.axis}」应偏{want}（目标{self.target:+.2f}），当前偏{got}（{self.actual:+.2f}，来自：{ev}）"
        else:
            msg = f"「{self.axis}」应偏{want}（目标{self.target:+.2f}），诗中几乎没有体现"
        if self.suggestions:
            msg += f"；可考虑：{'、'.join(self.suggestions[:6])}"
        return msg

    def to_dict(self) -> Dict:
        return {"axis": self.axis, "target": round(self.target, 3), "actual": round(self.actual, 3),
                "status": self.status, "evidence": self.evidence, "suggestions": self.suggestions,
                "message": self.message}


@dataclass
class Adherence:
    score: float
    issues: List[AxisIssue]
    palette_hits: List[str]
    emotion_conflicts: List[str]
    ranking: List[Tuple[str, float]]          # top moods detected in the text

    @property
    def verdict(self) -> str:
        if any(i.status == "conflict" for i in self.issues) or self.emotion_conflicts:
            return "conflict"
        return "ok" if self.score >= 0.7 else "weak"

    def feedback(self) -> List[str]:
        out = [i.message for i in self.issues]
        out += [f"情感与目标意境相悖：{c}" for c in self.emotion_conflicts]
        return out

    def to_dict(self) -> Dict:
        return {"score": round(self.score, 3), "verdict": self.verdict,
                "issues": [i.to_dict() for i in self.issues], "palette_hits": self.palette_hits,
                "emotion_conflicts": self.emotion_conflicts,
                "detected": [{"id": k, "score": round(v, 3)} for k, v in self.ranking]}


#: Emotion categories (Hermes) that contradict each other for adherence checks.
_OPPOSED = {"喜悦闲适": ("愁苦哀伤", "愤懑感慨"), "愁苦哀伤": ("喜悦闲适",),
            "豪迈壮阔": ("孤寂冷清",), "孤寂冷清": ("豪迈壮阔",)}


class MoodAnalyzer:
    def __init__(self, atlas: MoodAtlas, kb: Optional[HermesKB] = None):
        self.atlas = atlas
        self.kb = kb or atlas.kb
        self.lexicon = AxisLexicon()
        lex = self.kb.lexicon if self.kb is not None else None
        self._imagery: Dict[str, List[str]] = dict(lex.IMAGERY) if lex else {}
        self._emotions: Dict[str, List[str]] = dict(lex.EMOTIONS) if lex else {}
        self._idf: Optional[Dict[str, float]] = None

    # ── corpus-calibrated word weights ────────────────────────────────
    def idf(self, word: str) -> float:
        """Specificity of a palette word in [0, 1] (1 = rare in the corpus).

        Common words (明月, 花开) say little about a mood; rare, characteristic
        ones (大漠, 窗纱) say a lot.  Computed once from clause counts in the
        corpus text and cached; 1.0 when the corpus is unavailable.
        """
        if self._idf is None:
            self._idf = self._load_idf()
        return self._idf.get(word, 1.0)

    def _load_idf(self) -> Dict[str, float]:
        if self.kb is None or not self.kb.ready:
            return {}
        words = sorted({w for m in self.atlas.all() for w in list(m.palette) + list(m.diction) if len(w) > 1})
        cached = self.kb.cache.load_json("palette_idf_v1")
        if isinstance(cached, dict) and set(cached) >= set(words):
            return cached
        from ..knowledge.originality import get_originality
        idx = get_originality(self.kb)
        n = max(1, idx.size["clauses"])
        out = {w: round(max(0.05, math.log(n / (1 + idx.count(w))) / math.log(n)), 4) for w in words}
        self.kb.cache.save_json("palette_idf_v1", out)
        return out

    def _fold(self, text: str) -> str:
        return self.kb.t2s(text) if self.kb is not None else text

    # ── axes ──────────────────────────────────────────────────────────
    def read_axes(self, text: str) -> AxisReading:
        text = self._fold(text)
        pos = [0] * len(AXIS_NAMES)
        neg = [0] * len(AXIS_NAMES)
        ev: List[Dict[str, List[str]]] = [{"neg": [], "pos": []} for _ in AXIS_NAMES]
        for w in self.lexicon.tokenize(text):
            for axis, sign in self.lexicon.entries[w]:
                if sign > 0:
                    pos[axis] += 1
                    ev[axis]["pos"].append(w)
                else:
                    neg[axis] += 1
                    ev[axis]["neg"].append(w)
        values = [(p - q) / (p + q + SMOOTH) for p, q in zip(pos, neg)]
        return AxisReading(values, [p + q for p, q in zip(pos, neg)], ev)

    # ── surface lexicon ───────────────────────────────────────────────
    def imagery(self, text: str) -> List[str]:
        text = self._fold(text)
        return [k for k, forms in self._imagery.items() if any(f in text for f in forms)]

    def emotions(self, text: str) -> Dict[str, List[str]]:
        text = self._fold(text)
        out: Dict[str, List[str]] = {}
        for cat, forms in self._emotions.items():
            hits = []
            rest = text
            for f in sorted(forms, key=len, reverse=True):
                if f in rest:
                    hits.append(f)
                    rest = rest.replace(f, " ")
            if hits:
                out[cat] = hits
        return out

    @staticmethod
    def stance_of(text: str, emotions: Dict[str, List[str]]) -> str:
        if any(p in text for p in FIRST_PERSON) or sum(len(v) for v in emotions.values()) >= 2:
            return "有我"
        return "无我"

    # ── ranking ───────────────────────────────────────────────────────
    def _score(self, mood: Mood, reading: AxisReading, text: str, emotions: Dict[str, List[str]]) -> Tuple[float, Dict]:
        # Signed agreement on the axes the text gives evidence for: moods that
        # are strong in the observed directions score high, neutral moods sit
        # in the middle, opposed moods low.  Absence of evidence on an axis is
        # not counted against a mood.
        weights = [reading.confidence(i) for i in range(len(AXIS_NAMES))]
        denom = sum(w * abs(v) for w, v in zip(weights, reading.values))
        if denom > 0:
            agreement = sum(w * v * m for w, v, m in zip(weights, reading.values, mood.axes)) / denom
        else:
            agreement = 0.0
        coverage = sum(reading.hits) / (sum(reading.hits) + 4.0)
        axis_score = 0.5 + 0.5 * coverage * agreement
        lex_hits = [w for w in mood.palette if w in text] + [w for w in mood.diction if len(w) > 1 and w in text]
        strength = sum(self.idf(w) for w in lex_hits)
        lex_score = strength / (strength + 1.5)
        emo_hits = [e for e in mood.emotions if e in emotions]
        if mood.emotions:
            emo_score = sum(min(1.0, len(emotions[e]) / 2.0) for e in emo_hits) / len(mood.emotions)
        else:
            emo_score = 0.3
        score = 0.60 * axis_score + 0.30 * lex_score + 0.10 * emo_score
        return score, {"axis": round(axis_score, 3), "lexical": lex_hits[:6], "emotions": emo_hits}

    def rank_moods(self, text: str, top_k: int = 24) -> List[Tuple[Mood, float, Dict]]:
        folded = self._fold(text)
        reading = self.read_axes(folded)
        emotions = self.emotions(folded)
        scored = [(m, *self._score(m, reading, folded, emotions)) for m in self.atlas.all()]
        scored.sort(key=lambda t: (-t[1], t[0].order))
        return scored[:top_k]

    def analyze(self, text: str) -> MoodAnalysis:
        folded = self._fold(text)
        reading = self.read_axes(folded)
        emotions = self.emotions(folded)
        ranking = [(m, *self._score(m, reading, folded, emotions)) for m in self.atlas.all()]
        ranking.sort(key=lambda t: (-t[1], t[0].order))
        return MoodAnalysis(reading, ranking, self.imagery(folded), emotions,
                            self.stance_of(folded, emotions))

    # ── adherence to a target ─────────────────────────────────────────
    def adherence(self, text: str, spec: MoodSpec) -> Adherence:
        folded = self._fold(text)
        reading = self.read_axes(folded)
        emotions = self.emotions(folded)
        target = spec.axes
        issues: List[AxisIssue] = []
        parts: List[float] = []
        hint_pool = list(spec.palette) + list(spec.diction)
        for i, (t, v) in enumerate(zip(target, reading.values)):
            if abs(t) < SALIENT:
                continue
            parts.append(1 - min(2.0, abs(t - v)) / 2)
            sign = 1 if t > 0 else -1
            pole = set(self.lexicon.pole_words(i, sign))
            hints = [w for w in hint_pool if w in pole or any(c in pole for c in w)]
            if v * sign < 0 and abs(v) >= 0.2:
                wrong = reading.evidence[i]["neg" if sign > 0 else "pos"]
                issues.append(AxisIssue(AXIS_NAMES[i], t, v, "conflict", sorted(set(wrong), key=wrong.index), hints))
            elif reading.hits[i] == 0 and abs(t) >= 0.5:
                issues.append(AxisIssue(AXIS_NAMES[i], t, v, "absent", [], hints))
        axis_score = sum(parts) / len(parts) if parts else 1.0
        palette_hits = [w for w in spec.palette if w in folded]
        palette_score = min(1.0, len(palette_hits) / 2.0)
        conflicts: List[str] = []
        wanted = set(spec.emotions)
        for cat, hits in emotions.items():
            for w in wanted:
                if cat in _OPPOSED.get(w, ()) and len(hits) >= 2 and not (set(emotions) & wanted):
                    conflicts.append(f"{cat}（{'、'.join(hits[:4])}）与目标「{w}」相悖")
        score = 0.8 * axis_score + 0.2 * palette_score
        ranking = [(m.id, s) for m, s, _ in self.rank_moods(folded, top_k=3)]
        return Adherence(round(score, 4), issues, palette_hits, conflicts, ranking)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if not na or not nb:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


_analyzers: Dict[int, MoodAnalyzer] = {}


def get_analyzer(atlas: MoodAtlas) -> MoodAnalyzer:
    key = id(atlas)
    if key not in _analyzers:
        _analyzers[key] = MoodAnalyzer(atlas)
    return _analyzers[key]
