"""Form registry: 近体诗, 词 (153 tunes), 古风, 对联 and 现代诗.

A :class:`FormSpec` tells every other component what a poem of that form must
look like — line count and length, tone templates, rhyme positions — and can
render a compact *form card* for prompts and the UI.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..errors import UnknownForm
from ..knowledge.hermes import HermesKB
from .cipu import TuneForm, tune_forms

FAMILIES = ("jinti", "ci", "gufeng", "duilian", "modern")

QISHI = ("平起入韵", "平起不入韵", "仄起入韵", "仄起不入韵")

_JINTI = {
    "五绝": ("五言绝句", 4, 5, "仄起不入韵"),
    "七绝": ("七言绝句", 4, 7, "平起入韵"),
    "五律": ("五言律诗", 8, 5, "仄起不入韵"),
    "七律": ("七言律诗", 8, 7, "平起入韵"),
}

_ALIASES = {
    "五言绝句": "五绝", "五绝句": "五绝", "七言绝句": "七绝", "绝句": "七绝", "七绝句": "七绝",
    "五言律诗": "五律", "七言律诗": "七律", "律诗": "七律", "五言律": "五律", "七言律": "七律",
    "五言古诗": "五古", "五言古风": "五古", "七言古诗": "七古", "七言古风": "七古", "古风": "七古",
    "古体诗": "七古", "古诗": "五古", "歌行": "七古",
    "对子": "对联", "楹联": "对联", "春联": "对联", "联": "对联",
    "新诗": "现代诗", "自由诗": "现代诗", "白话诗": "现代诗",
    "quatrain": "七绝", "jueju": "七绝", "five-character quatrain": "五绝", "seven-character quatrain": "七绝",
    "regulated verse": "七律", "lushi": "七律", "regulated": "七律",
    "ancient style": "七古", "gushi": "七古", "couplet": "对联", "duilian": "对联",
    "free verse": "现代诗", "modern": "现代诗", "modern poem": "现代诗",
}

_RULES = {
    "jinti": ["押平声韵，一韵到底，偶数句必押，首句可入韵（依起式）",
              "二四六分明：格律关键位（五言第二、四字，七言第二、四、六字）与句末必须合律",
              "一三五可酌情不论，但忌孤平、三平尾；可用通行拗救",
              "相邻两句平仄相对，上联对句与下联出句相粘（不失对、不失粘）",
              "全诗避免重字（叠字修辞除外）"],
    "ci": ["按词谱逐字填写：○平 ●仄 ⊙可平可仄，韵位依谱（△平韵 ▲仄韵，☆＆★为换韵/错叶）",
           "韵用词林正韵：同一韵组的韵脚须同部同声调类",
           "字数、句读、分片须与所选格体一致；｛｝内两句宜对偶，［］为叠句"],
    "gufeng": ["句式整齐（五言或七言），偶数句押韵，可换韵（每段宜四句以上）",
               "平仄不拘，不必刻意合律；三平尾等古体句法可用"],
    "duilian": ["上下联字数相等、句读一致", "上联收仄声，下联收平声",
                "节奏点（二、四、六字）平仄相对，词性结构相当", "避免上下联同字重复（叠字对应除外）"],
    "modern": ["不拘字数与韵律；注重意象、节奏与分行", "避免陈词滥调与直白说教"],
}


@dataclass
class FormSpec:
    id: str
    name: str
    family: str
    lines: Optional[int] = None
    chars_per_line: Optional[int] = None
    default_qishi: Optional[str] = None
    tune: Optional[TuneForm] = None
    variants: List[TuneForm] = field(default_factory=list)
    description: str = ""

    @property
    def rules(self) -> List[str]:
        return list(_RULES[self.family])

    @property
    def is_regulated(self) -> bool:
        return self.family in ("jinti", "ci", "duilian")

    @property
    def rhyme_tone(self) -> Optional[str]:
        if self.family == "jinti":
            return "平"
        return None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"id": self.id, "name": self.name, "family": self.family, "lines": self.lines,
             "chars_per_line": self.chars_per_line, "default_qishi": self.default_qishi,
             "rules": self.rules, "description": self.description}
        if self.tune:
            d["tune"] = self.tune.to_dict()
            d["variants"] = [v.label for v in self.variants]
        return d


class FormRegistry:
    def __init__(self, kb: HermesKB):
        self.kb = kb
        self._ci: Dict[str, List[TuneForm]] = {}

    # ── lookup ────────────────────────────────────────────────────────
    def get(self, name: str) -> FormSpec:
        """Resolve a form name (Chinese, alias or English) or a ci tune."""
        raw = (name or "").strip().strip("《》「」 ")
        if not raw:
            raise UnknownForm("No form given.")
        key = self.kb.t2s(raw)
        low = key.lower()
        key = _ALIASES.get(key, _ALIASES.get(low, key))
        if key.startswith(("词·", "词:", "词：", "ci:")):
            key = re.sub(r"^(词[·:：]|ci:)", "", key).strip()
            return self._ci_spec(key)
        if key in _JINTI:
            full, n, m, q = _JINTI[key]
            return FormSpec(id=key, name=full, family="jinti", lines=n, chars_per_line=m,
                            default_qishi=q,
                            description=f"{full}：{n}句，每句{m}字，押平声韵。")
        if key in ("五古", "七古"):
            m = 5 if key == "五古" else 7
            return FormSpec(id=key, name="五言古诗" if m == 5 else "七言古诗", family="gufeng",
                            chars_per_line=m,
                            description=f"{'五' if m == 5 else '七'}言古体：句数不限（偶数），偶句押韵，可换韵，平仄较自由。")
        if key == "对联":
            return FormSpec(id="对联", name="对联", family="duilian", lines=2,
                            description="对联：上下两联，字数相等，上仄下平，平仄相对。")
        if key == "现代诗":
            return FormSpec(id="现代诗", name="现代诗", family="modern",
                            description="现代诗（自由诗）：不拘格律，重意象与分行节奏。")
        # a ci tune named directly (e.g. 浣溪沙, 《念奴娇》)
        return self._ci_spec(key)

    def _ci_spec(self, tune: str) -> FormSpec:
        variant = None
        m = re.match(r"^(.+?)[（(](.+)[)）]$", tune)
        if m:
            tune, variant = m.group(1), m.group(2)
        record = self.kb.cipu_lookup(tune)
        if not record:
            raise UnknownForm(f"Unknown form or ci tune: {tune}",
                              details={"hint": "Use 五绝/七绝/五律/七律/五古/七古/对联/现代诗 or a ci tune such as 浣溪沙."})
        forms = self._ci.get(record["cipai"])
        if forms is None:
            forms = tune_forms(record)
            self._ci[record["cipai"]] = forms
        chosen = forms[0]
        if variant:
            for f in forms:
                if variant in f.label:
                    chosen = f
                    break
        return FormSpec(id=f"词·{record['cipai']}", name=record["cipai"], family="ci",
                        tune=chosen, variants=forms, chars_per_line=None,
                        description=f"词牌《{record['cipai']}》（{record.get('category', '')}，{chosen.label}，{chosen.n_chars}字）。")

    def ci_tunes(self) -> List[Dict]:
        out = []
        for r in self.kb.cipu_records():
            forms = self._ci.get(r["cipai"]) or tune_forms(r)
            self._ci[r["cipai"]] = forms
            out.append({"tune": r["cipai"], "aliases": r.get("aliases", []), "category": r.get("category", ""),
                        "n_chars": forms[0].n_chars, "variants": [f.label for f in forms]})
        return out

    def catalogue(self) -> Dict[str, List[str]]:
        return {"jinti": list(_JINTI), "gufeng": ["五古", "七古"], "duilian": ["对联"],
                "modern": ["现代诗"], "ci": [t["tune"] for t in self.ci_tunes()]}

    # ── 近体 templates ────────────────────────────────────────────────
    def templates(self, spec: FormSpec) -> Dict[str, List[str]]:
        """The four standard tone templates (王力) for a 近体 form."""
        if spec.family != "jinti":
            return {}
        return {q: self.kb.qishi_template(q, spec.chars_per_line or 5, spec.lines or 4) for q in QISHI}

    @staticmethod
    def rhyme_lines(spec: FormSpec, qishi: str) -> List[int]:
        """0-based indices of lines whose last character must rhyme."""
        n = spec.lines or 0
        out = [i for i in range(n) if i % 2 == 1]
        if qishi.endswith("入韵") and not qishi.endswith("不入韵"):
            out = [0, *out]
        return out

    @staticmethod
    def strict_positions(chars_per_line: int) -> Tuple[int, ...]:
        """0-based positions fixed by 「二四六分明」 plus the line end."""
        return (1, 3, chars_per_line - 1) if chars_per_line == 5 else (1, 3, 5, 6)

    # ── cards for prompts / UI ────────────────────────────────────────
    def card(self, spec: FormSpec, qishi: Optional[str] = None, rhyme: Optional[str] = None) -> str:
        lines: List[str] = [f"【体裁】{spec.name}"]
        if spec.family == "jinti":
            q = qishi or spec.default_qishi or QISHI[0]
            tpl = self.templates(spec)[q]
            rl = set(self.rhyme_lines(spec, q))
            lines.append(f"【起式】{q}（格律关键位：{'二四' if spec.chars_per_line == 5 else '二四六'}字及句末）")
            for i, t in enumerate(tpl):
                lines.append(f"  第{i + 1}句：{t}{'（韵）' if i in rl else ''}")
        elif spec.family == "ci" and spec.tune:
            tune = spec.tune
            lines.append(f"【格体】{tune.label}，{tune.n_chars}字，{tune.stanzas}片，{tune.category}")
            lines.append("【谱】○平 ●仄 ⊙可平可仄 △平韵 ▲仄韵 ☆＆★换韵/错叶 ＃可韵 、豆 ‖分片")
            stanza = 0
            buf: List[str] = []
            for c in tune.clauses:
                if c.stanza != stanza:
                    lines.append("  " + " ".join(buf))
                    lines.append("  ‖")
                    buf, stanza = [], c.stanza
                tag = "（叠）" if c.repeats_previous else ("（对）" if c.parallel_group else "")
                buf.append(f"{c.pattern}{tag}[{c.length}字]{c.end}")
            if buf:
                lines.append("  " + " ".join(buf))
        if rhyme:
            lines.append(f"【韵】{rhyme}")
        lines.append("【规则】" + "；".join(spec.rules))
        return "\n".join(lines)


_registries: Dict[int, FormRegistry] = {}


def get_forms(kb: HermesKB) -> FormRegistry:
    key = id(kb)
    if key not in _registries:
        _registries[key] = FormRegistry(kb)
    return _registries[key]
