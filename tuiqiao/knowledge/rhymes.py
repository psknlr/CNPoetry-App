"""Rhyme book: 平水韵 (106 rhymes) and 词林正韵 (19 sections).

Built from the Guangyun → 平水韵 canonical merge table in Hermes, enriched with
corpus evidence:

* members are ranked by how often they actually serve as rhyme feet in
  regulated verse (then by overall corpus frequency), so candidate lists start
  with words poets really rhymed on, not with obscure dictionary entries;
* each 平声 rhyme gets a *width* (宽/中/窄/险) computed from the number of
  commonly used members — a practical signal of how hard it is to rhyme in;
* 词林正韵 sections carry the traditional rhyme-affect descriptor (声情).

All membership decisions go through Guangyun readings, so polyphonic
characters belong to every rhyme any of their readings belongs to.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

from .corpus_stats import get_stats
from .hermes import HermesKB

_DATA = Path(__file__).resolve().parent.parent / "poetics" / "data"

_ORDINALS = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
             "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
             "二十一", "二十二", "二十三", "二十四", "二十五", "二十六", "二十七", "二十八",
             "二十九", "三十"]

#: Commonly-used threshold (corpus frequency) when measuring rhyme width.
COMMON_FREQ = 30

#: A character the dictionary does not resolve joins a rhyme on usage alone
#: when it served as that rhyme's foot at least this often, with this share.
GAP_MIN_VOTES, GAP_MIN_SHARE = 2, 0.75


@dataclass
class Rhyme:
    name: str                       # 平水韵 name, simplified (e.g. 阳)
    label: str                      # traditional label (e.g. 下平七阳)
    tone: str                       # 平 | 上 | 去 | 入
    guangyun: str                   # merged Guangyun rhymes
    cilin: List[str]                # 词林正韵 sections
    members: List[str] = field(default_factory=list)   # ranked, corpus-attested
    usage: Dict[str, int] = field(default_factory=dict)  # rhyme-foot counts (平声 rhymes)
    width: str = ""                 # 宽 | 中 | 窄 | 险
    shengqing: str = ""             # traditional affect descriptor of its 词林 section

    @property
    def tone_class(self) -> str:
        return "平" if self.tone == "平" else "仄"

    def to_dict(self, max_members: int = 40) -> Dict:
        return {"name": self.name, "label": self.label, "tone": self.tone,
                "tone_class": self.tone_class, "guangyun": self.guangyun,
                "cilin": self.cilin, "width": self.width, "shengqing": self.shengqing,
                "n_members": len(self.members), "members": self.members[:max_members]}


class RhymeBook:
    def __init__(self, kb: HermesKB):
        self.kb = kb
        self.rhymes: Dict[str, Rhyme] = {}
        self._char_rhymes: Dict[str, List[str]] = {}
        self._cilin_meta: Dict[str, Dict] = {}
        self.usage_only: Dict[str, str] = {}     # char → rhyme attested by usage alone
        self._build()

    # ── construction ──────────────────────────────────────────────────
    def _build(self) -> None:
        kb = self.kb
        merge = kb.pingshui_groups
        cilin = kb.cilin_groups
        ps_to_cilin: Dict[str, List[str]] = {}
        for section, members in cilin.items():
            for ps in members:
                ps_to_cilin.setdefault(ps, []).append(section)
        shengqing = json.loads((_DATA / "yunbu_shengqing.json").read_text(encoding="utf-8"))
        self._cilin_meta = shengqing["sections"]

        names = list(merge)
        if len(names) != 106:  # fail loud: the merge table is the backbone
            raise RuntimeError(f"平水韵 merge table has {len(names)} rhymes, expected 106")
        bounds = [("上平", 0, 15), ("下平", 15, 30), ("上声", 30, 59), ("去声", 59, 89), ("入声", 89, 106)]
        tone_of = {"上平": "平", "下平": "平", "上声": "上", "去声": "去", "入声": "入"}
        for prefix, lo, hi in bounds:
            for k, name in enumerate(names[lo:hi]):
                sections = ps_to_cilin.get(name, [])
                sq = "、".join(sorted({self._cilin_meta.get(s, {}).get("quality", "") for s in sections} - {""}))
                self.rhymes[name] = Rhyme(name=name, label=f"{prefix}{_ORDINALS[k]}{name}",
                                          tone=tone_of[prefix], guangyun=merge[name],
                                          cilin=sections, shengqing=sq)

        stats = get_stats(kb) if kb.ready else {}
        freq: Dict[str, int] = stats.get("char_freq", {})
        usage_all: Dict[str, Dict[str, int]] = stats.get("rhyme_usage", {})
        universe: Iterable[str] = freq.keys() if freq else self._lexicon_universe()
        buckets: Dict[str, Set[str]] = {n: set() for n in self.rhymes}
        for ch in universe:
            for rd in kb.readings(ch):
                ps = kb.pingshui_of(rd["yun"])
                if ps in buckets:
                    buckets[ps].add(ch)
                    lst = self._char_rhymes.setdefault(ch, [])
                    if ps not in lst:
                        lst.append(ps)
        # characters with no dictionary reading at all: rhyme membership from usage
        gap: Dict[str, Dict[str, int]] = stats.get("gap_rhymes", {})
        votes: Dict[str, Dict[str, int]] = {}
        for rname, counts in gap.items():
            for ch, n in counts.items():
                votes.setdefault(ch, {})[rname] = n
        for ch, by_rhyme in votes.items():
            if ch in self._char_rhymes:
                continue
            best = max(by_rhyme, key=lambda r: by_rhyme[r])
            total = sum(by_rhyme.values())
            if best in buckets and by_rhyme[best] >= GAP_MIN_VOTES and by_rhyme[best] / total >= GAP_MIN_SHARE:
                buckets[best].add(ch)
                self._char_rhymes[ch] = [best]
                self.usage_only[ch] = best
        for name, rh in self.rhymes.items():
            usage = dict(usage_all.get(name, {}))
            for ch, r in self.usage_only.items():
                if r == name:
                    usage[ch] = gap.get(name, {}).get(ch, 0)
            rh.usage = dict(usage)
            rh.members = sorted(buckets[name], key=lambda c: (-usage.get(c, 0), -freq.get(c, 0), c))
        self._assign_widths(freq)

    def _lexicon_universe(self) -> List[str]:
        """Fallback universe when corpus statistics are unavailable."""
        lex = self.kb.lexicon
        chars: Set[str] = set()
        for forms in list(lex.IMAGERY.values()) + list(lex.EMOTIONS.values()):
            for f in forms:
                chars.update(f)
        return sorted(chars)

    def _assign_widths(self, freq: Dict[str, int]) -> None:
        ping = [r for r in self.rhymes.values() if r.tone == "平"]
        counts = {r.name: sum(1 for c in r.members if freq.get(c, 0) >= COMMON_FREQ) for r in ping}
        ranked = sorted(counts.values())
        if not ranked or not any(ranked):
            return
        q1, q2 = ranked[len(ranked) // 3], ranked[2 * len(ranked) // 3]
        for r in ping:
            n = counts[r.name]
            r.width = "宽" if n >= q2 else ("中" if n >= q1 else ("窄" if n >= max(8, q1 // 2) else "险"))

    # ── queries ───────────────────────────────────────────────────────
    def get(self, name_or_label: str) -> Optional[Rhyme]:
        key = self.kb.t2s((name_or_label or "").strip())
        if key in self.rhymes:
            return self.rhymes[key]
        for r in self.rhymes.values():
            if key and (key == r.label or (key.endswith(r.name) and key in r.label)):
                return r
        return None

    def all(self, tone: Optional[str] = None) -> List[Rhyme]:
        return [r for r in self.rhymes.values() if tone is None or r.tone == tone or
                (tone == "仄" and r.tone != "平")]

    def rhymes_of(self, ch: str, tone: Optional[str] = None) -> List[Rhyme]:
        """平水韵 rhymes of a character; ``tone`` filters by 平 / 仄 / 上 / 去 / 入."""
        ch = self.kb.t2s(ch)[:1]
        names = self._char_rhymes.get(ch)
        if names is None:  # character outside the corpus universe: ask the dictionary
            names = []
            for rd in self.kb.readings(ch):
                ps = self.kb.pingshui_of(rd["yun"])
                if ps and ps not in names:
                    names.append(ps)
        out = [self.rhymes[n] for n in names if n in self.rhymes]
        if tone == "平":
            out = [r for r in out if r.tone == "平"]
        elif tone == "仄":
            out = [r for r in out if r.tone != "平"]
        elif tone in ("上", "去", "入"):
            out = [r for r in out if r.tone == tone]
        return out

    def in_rhyme(self, ch: str, rhyme: str) -> bool:
        return any(r.name == rhyme for r in self.rhymes_of(ch))

    def cilin_sections_of(self, ch: str, tone_class: Optional[str] = None) -> Set[str]:
        out: Set[str] = set()
        for r in self.rhymes_of(ch, tone_class):
            out.update(r.cilin)
        return out

    def neighbours(self, rhyme: str) -> List[str]:
        """邻韵: same 词林正韵 section and tone class (e.g. 东↔冬, 庚↔青↔蒸)."""
        r = self.rhymes.get(rhyme)
        if not r:
            return []
        out = []
        for other in self.rhymes.values():
            if other.name != r.name and other.tone_class == r.tone_class and set(other.cilin) & set(r.cilin):
                if r.tone == "平" and other.tone != "平":
                    continue
                out.append(other.name)
        return out

    def shengqing(self, section: str) -> Dict:
        return dict(self._cilin_meta.get(section, {}))

    def mood_affinity(self, rhyme: str, mood_id: str) -> float:
        """1.0 if the rhyme's 词林 section is traditionally associated with the mood."""
        r = self.rhymes.get(rhyme)
        if not r:
            return 0.0
        return 1.0 if any(mood_id in self._cilin_meta.get(s, {}).get("moods", []) for s in r.cilin) else 0.0

    def _attested_elsewhere(self, ch: str, rhyme: str) -> bool:
        return any(r.usage.get(ch, 0) for r in self.rhymes.values() if r.name != rhyme)

    def candidates(self, rhyme: str, k: int = 30, exclude: Sequence[str] = (),
                   require_tone: Optional[str] = None) -> List[str]:
        """Top-k members suitable as rhyme feet.

        Characters attested as feet of this rhyme come first.  A character that
        is *only* attested in other rhymes is dropped — its membership here
        rests on a rare secondary reading (e.g. 才 under 咸) that would mislead
        a poet.  Unattested characters are kept only when their membership in
        this tone class is unambiguous.
        """
        r = self.rhymes.get(rhyme)
        if not r:
            return []
        skip = {self.kb.t2s(x) for x in exclude}
        out: List[str] = []
        for c in r.members:
            if c in skip:
                continue
            if require_tone == "平" and not any(rd["tone"] == "平" for rd in self.kb.readings(c)):
                continue
            if not r.usage.get(c):
                if r.usage and self._attested_elsewhere(c, rhyme):
                    continue
                if len(self.rhymes_of(c, r.tone_class)) != 1:
                    continue
            out.append(c)
            if len(out) >= k:
                break
        return out


_books: Dict[int, RhymeBook] = {}


def get_rhyme_book(kb: HermesKB) -> RhymeBook:
    key = id(kb)
    if key not in _books:
        _books[key] = RhymeBook(kb)
    return _books[key]
