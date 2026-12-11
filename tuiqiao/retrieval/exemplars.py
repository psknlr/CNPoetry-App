"""Mood- and form-aware exemplar retrieval (the "R" of RAG).

Candidates come from three channels — BM25 relevance to the theme (Hermes),
nearest neighbours in the corpus mood index, and the verified seed exemplars
of the target moods — and are fused into one score, filtered by form, and
diversified with maximal marginal relevance so the model sees several
*different* ways of achieving the atmosphere rather than five variations of
one poem.

Everything returned is corpus evidence with a ``poem_id``; excerpts are taken
verbatim from the poem.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..knowledge.hermes import HermesKB
from ..poetics.analyzer import MoodAnalyzer
from ..poetics.forms import FormSpec
from ..poetics.moods import MoodAtlas, MoodSpec
from .mood_index import CorpusMoodIndex, agreement

#: Curated anthologies (唐诗三百首, 宋词三百首, 千家诗, 水墨唐诗): a small prior
#: towards poems generations of readers have already selected as models.
CANON = ("CNP_TANG300_", "CNP_SONGCI300_", "CNP_QIANJIA_", "CNP_SHUIMO_")
CANON_BONUS = 0.04
#: 元曲 is 41% of the corpus and mostly colloquial drama arias; unless 曲 is
#: what was asked for, it makes a poor model of classical diction.
QU_PENALTY = 0.12

GENRE_FAMILY = {
    "五绝": "jinti", "七绝": "jinti", "五律": "jinti", "七律": "jinti",
    "词": "ci", "曲": "qu",
    "五言古体": "gufeng", "七言古体": "gufeng", "五古": "gufeng", "七古": "gufeng", "古体": "gufeng",
    "乐府": "gufeng", "五言齐言长篇": "gufeng", "七言齐言长篇": "gufeng", "杂言": "gufeng",
    "四言": "archaic", "诗经体": "archaic", "楚辞体": "archaic", "六言": "gufeng",
}


@dataclass
class Evidence:
    poem_id: str
    title: str
    author: str
    dynasty: str
    genre: str
    cipai: str
    excerpt: List[str]
    score: float
    why: Dict = field(default_factory=dict)
    seed: bool = False

    def citation(self) -> str:
        who = f"{self.dynasty}·{self.author}" if self.dynasty else self.author
        return f"{who}《{self.title}》〔{self.poem_id}〕"

    def to_dict(self) -> Dict:
        return {"poem_id": self.poem_id, "title": self.title, "author": self.author,
                "dynasty": self.dynasty, "genre": self.genre, "cipai": self.cipai,
                "excerpt": self.excerpt, "score": round(self.score, 4), "why": self.why,
                "seed": self.seed, "citation": self.citation()}


class ExemplarRetriever:
    def __init__(self, kb: HermesKB, atlas: MoodAtlas, analyzer: MoodAnalyzer, mood_index: CorpusMoodIndex):
        self.kb = kb
        self.atlas = atlas
        self.analyzer = analyzer
        self.mood_index = mood_index
        self._genre_ids: Dict[str, List[str]] = {}

    # ── helpers ───────────────────────────────────────────────────────
    def _ids_for_form(self, form: Optional[FormSpec]) -> Optional[Set[str]]:
        if form is None or form.family == "modern":
            return None
        if form.family == "ci":
            tune = self.kb.t2s(form.name)
            exact = {p.poem_id for p in self.kb.poems if p.genre == "词" and self.kb.t2s(p.cipai).startswith(tune)}
            if len(exact) >= 3:
                return exact
            return {p.poem_id for p in self.kb.poems if p.genre == "词"}
        if form.family == "jinti":
            same = {p.poem_id for p in self.kb.poems if p.genre == form.id}
            return same or {p.poem_id for p in self.kb.poems if GENRE_FAMILY.get(p.genre) == "jinti"}
        if form.family == "duilian":   # no couplet corpus: regulated verse supplies parallel couplets
            return {p.poem_id for p in self.kb.poems if p.genre in ("五律", "七律")}
        fam = form.family
        return {p.poem_id for p in self.kb.poems if GENRE_FAMILY.get(p.genre) == fam}

    def _form_match(self, poem, form: Optional[FormSpec]) -> float:
        if form is None:
            return 0.5
        if form.family == "ci":
            if poem.genre == "词" and self.kb.t2s(poem.cipai).startswith(self.kb.t2s(form.name)):
                return 1.0
            return 0.5 if poem.genre == "词" else 0.0
        if form.family == "jinti":
            return 1.0 if poem.genre == form.id else (0.6 if GENRE_FAMILY.get(poem.genre) == "jinti" else 0.1)
        if form.family == "duilian":
            return 1.0 if poem.genre in ("五律", "七律") else 0.2
        return 1.0 if GENRE_FAMILY.get(poem.genre) == form.family else 0.3

    def excerpt(self, poem, spec: Optional[MoodSpec], query: str = "", max_lines: int = 4) -> List[str]:
        lines = [ln for ln in poem.lines if ln.strip()]
        if len(lines) <= max_lines:
            return lines
        target = spec.axes if spec else None
        qchars = set(self.kb.t2s(query))
        palette = spec.palette if spec else []
        best, best_score = 0, -1e9
        step = 2
        for i in range(0, len(lines) - 1, step):
            chunk = lines[i:i + 2]
            text = self.kb.t2s("".join(chunk))
            s = 0.0
            if target is not None:
                r = self.analyzer.read_axes(text)
                s += agreement(r.values, r.hits, target)
            s += 0.15 * sum(1 for w in palette if w in text)
            s += 0.05 * len(qchars & set(text))
            if s > best_score:
                best, best_score = i, s
        start = min(best, max(0, len(lines) - max_lines))
        return lines[start:start + max_lines]

    # ── main entry ────────────────────────────────────────────────────
    def retrieve(self, *, query: str = "", spec: Optional[MoodSpec] = None, form: Optional[FormSpec] = None,
                 author: str = "", dynasty: str = "", k: int = 6, exclude: Sequence[str] = (),
                 pool: int = 160, lam: float = 0.72) -> List[Evidence]:
        allowed = self._ids_for_form(form)
        if author:
            r = self.kb.resolve_author(author)
            canon = str(r.get("author") or author) if r.get("status") == "unique" else author
            by_author = {p.poem_id for p in self.kb.poems_by_author(canon)}
            allowed = by_author if allowed is None else (allowed & by_author) or by_author
        if dynasty:
            dyn = {p.poem_id for p in self.kb.poems if p.dynasty == dynasty}
            allowed = dyn if allowed is None else (allowed & dyn) or allowed
        skip = set(exclude)

        relevance: Dict[str, float] = {}
        if query.strip():
            hits = self.kb.search(query, top_k=pool, author=author or None, dynasty=dynasty or None)
            top = max((h["score"] for h in hits), default=0.0) or 1.0
            for h in hits:
                relevance[h["poem_id"]] = max(0.0, h["score"]) / top
        mood: Dict[str, float] = {}
        if spec is not None:
            for pid, s in self.mood_index.nearest(spec, k=pool, restrict=allowed):
                mood[pid] = s
        seeds: Set[str] = set()
        if spec is not None:
            for mid in spec.ids:
                for ex in self.atlas.exemplars(mid):
                    seeds.add(ex.poem_id)

        cand: Set[str] = set(relevance) | set(mood) | seeds
        if allowed is not None:
            cand = {c for c in cand if c in allowed or c in seeds}
        cand -= skip
        if not cand and allowed:
            cand = set(list(allowed)[:pool])

        wants_qu = "曲" in query      # no 曲 form is composable; only an explicit ask
        scored: List[Tuple[float, str, Dict]] = []
        w_rel = 0.45 if relevance else 0.0
        w_mood = 0.40 if spec is not None else 0.0
        w_form = 0.15
        norm = (w_rel + w_mood + w_form) or 1.0
        for pid in cand:
            poem = self.kb.poem(pid)
            if poem is None:
                continue
            m = mood.get(pid)
            if m is None and spec is not None:
                m = self.mood_index.score(pid, spec)
            parts = {"relevance": round(relevance.get(pid, 0.0), 3),
                     "mood": round(0.5 + 0.5 * (m or 0.0), 3) if spec is not None else None,
                     "form": self._form_match(poem, form)}
            s = (w_rel * float(parts["relevance"] or 0.0) + w_mood * float(parts["mood"] or 0.0)
                 + w_form * float(parts["form"] or 0.0)) / norm
            if pid in seeds:
                s += 0.08
                parts["seed"] = True
            if pid.startswith(CANON):
                s += CANON_BONUS
                parts["canon"] = True
            if poem.genre == "曲" and not wants_qu:
                s -= QU_PENALTY
            scored.append((s, pid, parts))
        scored.sort(key=lambda t: (-t[0], t[1]))
        chosen = self._mmr(scored[: max(k * 6, 30)], k, lam)
        out: List[Evidence] = []
        for s, pid, parts in chosen:
            p = self.kb.poem(pid)
            out.append(Evidence(pid, p.title, p.author, p.dynasty, p.genre, p.cipai,
                                self.excerpt(p, spec, query), s, parts, pid in seeds))
        return out

    def _mmr(self, ranked: List[Tuple[float, str, Dict]], k: int, lam: float) -> List[Tuple[float, str, Dict]]:
        chosen: List[Tuple[float, str, Dict]] = []
        sets: Dict[str, Set[str]] = {}
        authors: Dict[str, str] = {}
        for _, pid, _ in ranked:
            p = self.kb.poem(pid)
            sets[pid] = set(self.kb.t2s("".join(p.lines)))
            authors[pid] = self.kb.t2s(p.author)
        pool = list(ranked)
        while pool and len(chosen) < k:
            best_i, best_v = 0, -1e9
            for i, (s, pid, _) in enumerate(pool):
                sim = 0.0
                for _, cpid, _ in chosen:
                    a, b = sets[pid], sets[cpid]
                    j = len(a & b) / max(1, len(a | b))
                    if authors[pid] == authors[cpid]:
                        j = max(j, 0.35)
                    sim = max(sim, j)
                v = lam * s - (1 - lam) * sim
                if v > best_v:
                    best_i, best_v = i, v
            chosen.append(pool.pop(best_i))
        return chosen


def evidence_block(items: Iterable[Evidence], max_items: int = 6) -> str:
    """Compact, citable block for prompts."""
    lines = []
    for e in list(items)[:max_items]:
        lines.append(f"- {e.citation()}：" + "／".join(e.excerpt))
    return "\n".join(lines)
