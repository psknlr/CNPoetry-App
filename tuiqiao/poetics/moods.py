"""Mood atlas: 《二十四诗品》 operationalised, plus 《人间词话》 craft principles.

A request such as 「苍凉而空灵」, ``"melancholy, ethereal"`` or
``"xionghun:0.7,beikai:0.3"`` resolves to a :class:`MoodSpec` — a weighted blend
of the 24 moods carrying an 8-axis target (冷暖 · 晦明 · 静动 · 细阔 · 柔刚 ·
淡浓 · 悲欢 · 尘逸), an imagery palette, diction, craft notes, things to
avoid, a narrative stance (有我/无我) and verified exemplar lines.

Exemplars are *never* trusted from the data file: each one is resolved
verbatim against the corpus at runtime and carries its ``poem_id``; lines that
cannot be verified are dropped.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..errors import UnknownMood
from ..knowledge.hermes import HermesKB

DATA = Path(__file__).resolve().parent / "data"

AXIS_NAMES = ("冷暖", "晦明", "静动", "细阔", "柔刚", "淡浓", "悲欢", "尘逸")
AXIS_POLES = (("冷", "暖"), ("晦", "明"), ("静", "动"), ("细", "阔"), ("柔", "刚"),
              ("淡", "浓"), ("悲", "欢"), ("尘", "逸"))


@dataclass(frozen=True)
class Mood:
    id: str
    name: str
    trad: str
    en: str
    order: int
    gist: str
    reading: str
    axes: Tuple[float, ...]
    palette: Tuple[str, ...]
    diction: Tuple[str, ...]
    emotions: Tuple[str, ...]
    beauty: str
    stance: str
    craft: Tuple[str, ...]
    avoid: Tuple[str, ...]
    forms: Tuple[str, ...]
    exemplars: Tuple[Dict, ...]
    source_text: str
    source_text_simplified: str

    @classmethod
    def from_json(cls, d: Dict) -> Mood:
        return cls(id=d["id"], name=d["name"], trad=d["trad"], en=d["en"], order=d["order"],
                   gist=d["gist"], reading=d["reading"], axes=tuple(float(x) for x in d["axes"]),
                   palette=tuple(d["palette"]), diction=tuple(d["diction"]),
                   emotions=tuple(d["emotions"]), beauty=d["beauty"], stance=d["stance"],
                   craft=tuple(d["craft"]), avoid=tuple(d["avoid"]), forms=tuple(d["forms"]),
                   exemplars=tuple(d["exemplars"]), source_text=d["source_text"],
                   source_text_simplified=d["source_text_simplified"])

    def to_dict(self, brief: bool = False) -> Dict[str, Any]:
        d: Dict[str, Any] = {"id": self.id, "name": self.name, "en": self.en, "gist": self.gist}
        if brief:
            return d
        d.update({"trad": self.trad, "order": self.order, "reading": self.reading,
                  "axes": dict(zip(AXIS_NAMES, self.axes)), "palette": list(self.palette),
                  "diction": list(self.diction), "emotions": list(self.emotions),
                  "beauty": self.beauty, "stance": self.stance, "craft": list(self.craft),
                  "avoid": list(self.avoid), "forms": list(self.forms),
                  "source_text": self.source_text})
        return d


@dataclass(frozen=True)
class Exemplar:
    mood_id: str
    text: str
    author: str
    poem_id: str
    title: str
    dynasty: str

    def to_dict(self) -> Dict:
        return {"mood": self.mood_id, "text": self.text, "author": self.author,
                "poem_id": self.poem_id, "title": self.title, "dynasty": self.dynasty}

    def citation(self) -> str:
        return f"{self.author}《{self.title}》：「{self.text}」〔{self.poem_id}〕"


@dataclass
class MoodSpec:
    """A weighted blend of moods — the target atmosphere of a poem."""

    components: List[Tuple[Mood, float]]
    query: str = ""
    matched: List[str] = field(default_factory=list)
    inferred: bool = False          # True when resolved from a free description

    @property
    def primary(self) -> Mood:
        return self.components[0][0]

    @property
    def ids(self) -> List[str]:
        return [m.id for m, _ in self.components]

    @property
    def label(self) -> str:
        if len(self.components) == 1:
            return self.primary.name
        return "＋".join(f"{m.name}{w:.0%}" for m, w in self.components)

    @property
    def axes(self) -> List[float]:
        out = [0.0] * len(AXIS_NAMES)
        for m, w in self.components:
            for i, v in enumerate(m.axes):
                out[i] += w * v
        return [round(v, 3) for v in out]

    def _merge(self, attr: str, limit: int) -> List[str]:
        seen: List[str] = []
        lists = [list(getattr(m, attr)) for m, _ in self.components]
        # interleave by weight order so the primary mood leads
        for i in range(max((len(x) for x in lists), default=0)):
            for lst in lists:
                if i < len(lst) and lst[i] not in seen:
                    seen.append(lst[i])
        return seen[:limit]

    @property
    def palette(self) -> List[str]:
        return self._merge("palette", 20)

    @property
    def diction(self) -> List[str]:
        return self._merge("diction", 14)

    @property
    def craft(self) -> List[str]:
        return self._merge("craft", 6)

    @property
    def avoid(self) -> List[str]:
        return self._merge("avoid", 6)

    @property
    def emotions(self) -> List[str]:
        return self._merge("emotions", 3)

    @property
    def forms(self) -> List[str]:
        return self._merge("forms", 6)

    @property
    def stance(self) -> str:
        votes: Dict[str, float] = {}
        for m, w in self.components:
            votes[m.stance] = votes.get(m.stance, 0.0) + w
        return max(votes.items(), key=lambda kv: kv[1])[0]

    @property
    def beauty(self) -> str:
        votes: Dict[str, float] = {}
        for m, w in self.components:
            votes[m.beauty] = votes.get(m.beauty, 0.0) + w
        return max(votes.items(), key=lambda kv: kv[1])[0]

    def axis_summary(self, threshold: float = 0.35) -> List[str]:
        """Salient axis targets, e.g. ``['偏冷(-0.60)', '偏阔(+0.70)']``."""
        out = []
        for (neg, pos), v in zip(AXIS_POLES, self.axes):
            if abs(v) >= threshold:
                out.append(f"偏{pos if v > 0 else neg}({v:+.2f})")
        return out

    def to_dict(self) -> Dict:
        return {"label": self.label, "query": self.query, "inferred": self.inferred,
                "components": [{"id": m.id, "name": m.name, "en": m.en, "weight": round(w, 3)}
                               for m, w in self.components],
                "axes": dict(zip(AXIS_NAMES, self.axes)), "axis_summary": self.axis_summary(),
                "palette": self.palette, "diction": self.diction, "craft": self.craft,
                "avoid": self.avoid, "emotions": self.emotions, "stance": self.stance,
                "beauty": self.beauty, "forms": self.forms}


@dataclass(frozen=True)
class Principle:
    id: str
    part: str
    no: str
    heading: str
    text: str
    text_simplified: str
    principle: str
    en: str
    uses: Tuple[str, ...]
    critic_question: Optional[str] = None

    @property
    def ref(self) -> str:
        return f"《人间词话》{self.part[:2]}{self.no}"

    def to_dict(self) -> Dict:
        return {"id": self.id, "ref": self.ref, "heading": self.heading, "text": self.text,
                "principle": self.principle, "en": self.en, "uses": list(self.uses),
                "critic_question": self.critic_question}


class MoodAtlas:
    """Loads the atlas data; resolves mood requests; verifies exemplars."""

    def __init__(self, kb: Optional[HermesKB] = None):
        self.kb = kb
        data = json.loads((DATA / "moods.json").read_text(encoding="utf-8"))
        self.meta = {k: v for k, v in data.items() if k not in ("moods", "blends", "blends_en")}
        self.moods: Dict[str, Mood] = {}
        for d in data["moods"]:
            m = Mood.from_json(d)
            self.moods[m.id] = m
        self.blends: Dict[str, Dict[str, float]] = dict(data["blends"])
        self.blends_en: Dict[str, Dict[str, float]] = dict(data["blends_en"])
        rj = json.loads((DATA / "renjian.json").read_text(encoding="utf-8"))
        self.principles_meta = rj["source"]
        self.principles: List[Principle] = [
            Principle(id=p["id"], part=p["part"], no=p["no"], heading=p["heading"], text=p["text"],
                      text_simplified=p["text_simplified"], principle=p["principle"], en=p["en"],
                      uses=tuple(p["uses"]), critic_question=p.get("critic_question"))
            for p in rj["principles"]]
        self.daizi: List[Dict] = list(rj["daizi"])
        self._keys = self._build_keys()
        self._exemplars: Optional[Dict[str, List[Exemplar]]] = None
        self._lock = threading.Lock()

    # ── lookup ────────────────────────────────────────────────────────
    def _build_keys(self) -> List[Tuple[str, Dict[str, float]]]:
        keys: Dict[str, Dict[str, float]] = {}
        for m in self.moods.values():
            for k in (m.id, m.name, m.trad, m.en.lower()):
                keys[k] = {m.id: 1.0}
        for k, mix in self.blends.items():
            keys.setdefault(k, dict(mix))
        for k, mix in self.blends_en.items():
            keys.setdefault(k.lower(), dict(mix))
        # longest first so that 「清奇」 wins over 「清」-prefixed blends etc.
        return sorted(keys.items(), key=lambda kv: -len(kv[0]))

    def get(self, key: str) -> Mood:
        k = (key or "").strip()
        if k in self.moods:
            return self.moods[k]
        for m in self.moods.values():
            if k in (m.name, m.trad) or k.lower() == m.en.lower():
                return m
        raise UnknownMood(f"Unknown mood: {key}", details={"known": [m.name for m in self.all()]})

    def all(self) -> List[Mood]:
        return sorted(self.moods.values(), key=lambda m: m.order)

    def spec(self, components: Dict[str, float], query: str = "", matched: Sequence[str] = (),
             inferred: bool = False, max_components: int = 3) -> MoodSpec:
        items = sorted(((self.moods[k], w) for k, w in components.items() if w > 0 and k in self.moods),
                       key=lambda kv: (-kv[1], kv[0].order))[:max_components]
        if not items:
            raise UnknownMood("Empty mood specification.")
        total = sum(w for _, w in items)
        return MoodSpec([(m, w / total) for m, w in items], query=query, matched=list(matched),
                        inferred=inferred)

    def resolve(self, query: str, analyzer=None) -> MoodSpec:
        """Resolve a free-form mood request into a :class:`MoodSpec`.

        Accepts mood names (简/繁), pinyin ids, English names, blends such as
        「苍凉」「空灵」 and explicit weights (``雄浑:0.7, 悲慨:0.3``).  When
        nothing matches and an analyzer is given, the request is treated as an
        atmosphere description and mapped to the nearest moods.
        """
        q = (query or "").strip()
        if not q:
            raise UnknownMood("No mood given.")
        text = q.lower()
        if self.kb is not None:
            text = self.kb.t2s(text)
        weights: Dict[str, float] = {}
        matched: List[str] = []
        explicit = re.findall(r"([a-z一-鿿\-]+)\s*[:：=]\s*([0-9.]+)", text)
        if explicit:
            for key, w in explicit:
                mix = dict(self._keys).get(key.strip())
                if mix is None:
                    raise UnknownMood(f"Unknown mood in weighted request: {key}")
                for mid, frac in mix.items():
                    weights[mid] = weights.get(mid, 0.0) + float(w) * frac
                matched.append(key)
            return self.spec(weights, q, matched)
        remaining = text
        for key, mix in self._keys:
            if len(key) < 2 and not re.fullmatch(r"[a-z]+", key):
                continue
            pattern = rf"\b{re.escape(key)}\b" if key.isascii() else re.escape(key)
            if re.search(pattern, remaining):
                remaining = re.sub(pattern, " ", remaining)
                matched.append(key)
                for mid, frac in mix.items():
                    weights[mid] = weights.get(mid, 0.0) + frac
        if weights:
            return self.spec(weights, q, matched)
        if analyzer is not None:
            ranking = analyzer.rank_moods(q, top_k=2)
            if ranking and ranking[0][1] > 0:
                comps = {m.id: max(s, 1e-3) for m, s, _ in ranking}
                return self.spec(comps, q, [], inferred=True)
        raise UnknownMood(f"Could not interpret mood request: {query}",
                          details={"examples": ["雄浑", "冲淡", "苍凉而空灵", "melancholy", "xionghun:0.7,beikai:0.3"]})

    # ── exemplars (verified at runtime) ───────────────────────────────
    def exemplars(self, mood_id: Optional[str] = None) -> List[Exemplar]:
        table = self._verified()
        if mood_id is None:
            return [e for lst in table.values() for e in lst]
        return list(table.get(mood_id, []))

    def _verified(self) -> Dict[str, List[Exemplar]]:
        with self._lock:
            if self._exemplars is None:
                self._exemplars = self._load_or_verify()
            return self._exemplars

    def _load_or_verify(self) -> Dict[str, List[Exemplar]]:
        kb = self.kb
        if kb is None or not kb.ready:
            return {}
        t2s = kb.t2s
        cache_key = f"mood_exemplars_v{self.meta.get('version', 1)}"
        data_sig = str(sum(len(m.exemplars) for m in self.moods.values())) + "".join(
            e["text"] for m in self.all() for e in m.exemplars)
        cached = kb.cache.load_json(cache_key)
        if isinstance(cached, dict) and cached.get("sig") == data_sig:
            return {mid: [Exemplar(**e) for e in lst] for mid, lst in cached["table"].items()}
        from ..knowledge.originality import get_originality, split_clauses
        idx = get_originality(kb)
        table: Dict[str, List[Exemplar]] = {}
        for m in self.all():
            out: List[Exemplar] = []
            for e in m.exemplars:
                clauses = split_clauses(kb, e["text"])
                if not clauses:
                    continue
                candidate_sets = [{s.poem_id: s for s in idx.sources(c, limit=400)} for c in clauses]
                common = set(candidate_sets[0])
                for cs in candidate_sets[1:]:
                    common &= set(cs)
                if not common:
                    continue
                author = t2s(e.get("author", ""))
                ranked = sorted(common, key=lambda pid: (author not in t2s(candidate_sets[0][pid].author), pid))
                best = candidate_sets[0][ranked[0]]
                if author and author not in t2s(best.author):
                    continue   # the line exists, but not under the expected poet: do not use
                out.append(Exemplar(m.id, e["text"], best.author, best.poem_id, best.title, best.dynasty))
            table[m.id] = out
        kb.cache.save_json(cache_key, {"sig": data_sig,
                                            "table": {k: [asdict(x) for x in v] for k, v in table.items()}})
        return table

    # ── principles ────────────────────────────────────────────────────
    def principles_for(self, use: str) -> List[Principle]:
        return [p for p in self.principles if use in p.uses]

    def principle(self, pid: str) -> Optional[Principle]:
        return next((p for p in self.principles if p.id == pid), None)


_atlases: Dict[int, MoodAtlas] = {}
_atlas_lock = threading.Lock()


def get_atlas(kb: Optional[HermesKB] = None) -> MoodAtlas:
    key = id(kb)
    with _atlas_lock:
        if key not in _atlases:
            _atlases[key] = MoodAtlas(kb)
        return _atlases[key]
