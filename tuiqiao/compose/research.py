"""Research: resolve the brief into a concrete plan and gather the evidence dossier.

Everything here is deterministic retrieval over the CNPoetry-Hermes corpus and
Tuiqiao's own data; no model is called.  The dossier is rendered once into a
cached system-prompt block that every later stage of the run shares.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..errors import RhymeError, UnknownMood
from ..poetics.forms import QISHI, FormSpec
from ..poetics.moods import Exemplar, MoodSpec, Principle
from ..retrieval.exemplars import Evidence, evidence_block
from ..retrieval.library import Library
from ..retrieval.palette import DictionPalette, WordItem
from .types import Brief

DEFAULT_FORM = "七绝"
DEFAULT_MOOD = "chongdan"          # 冲淡: the neutral register when nothing else is known
_WIDTH_SCORE = {"宽": 1.0, "中": 0.7, "窄": 0.35}
_SECTIONS = tuple(f"第{n}部" for n in "一二三四五六七八九十") + tuple(
    f"第十{n}部" for n in "一二三四五六七八九")


@dataclass
class Plan:
    form: FormSpec
    mood: MoodSpec
    qishi: Optional[str] = None
    rhyme: Optional[str] = None                 # fixed by the user
    rhyme_options: List[Dict[str, Any]] = field(default_factory=list)
    rhyme_standard: str = ""                    # 平水韵 | 词林正韵 | ""
    variant: Optional[str] = None
    style: Optional[Dict[str, Any]] = None
    acrostic: str = ""
    include: List[str] = field(default_factory=list)
    avoid: List[str] = field(default_factory=list)
    n_lines: Optional[int] = None
    line_lengths: List[int] = field(default_factory=list)
    #: Mood/theme diction with tone marks (computed once; not serialised).
    palette: List[WordItem] = field(default_factory=list, repr=False)

    @property
    def constraints(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.acrostic:
            out["acrostic"] = self.acrostic
        if self.include:
            out["include"] = list(self.include)
        if self.avoid:
            out["avoid"] = list(self.avoid)
        return out

    def option(self, name: str) -> Optional[Dict[str, Any]]:
        for opt in self.rhyme_options:
            if name and name in (opt["name"], opt["label"]):
                return opt
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "form": self.form.to_dict(), "mood": self.mood.to_dict(), "qishi": self.qishi,
            "rhyme": self.rhyme, "rhyme_standard": self.rhyme_standard,
            "rhyme_options": [{k: v for k, v in o.items() if k != "members"} | {"members": o["members"][:16]}
                              for o in self.rhyme_options],
            "variant": self.variant, "style": self.style, "constraints": self.constraints,
            "n_lines": self.n_lines, "line_lengths": self.line_lengths,
        }


@dataclass
class Dossier:
    plan: Plan
    brief: Brief
    evidence: List[Evidence]
    mood_lines: List[Exemplar]
    palette: List[WordItem]
    principles: List[Principle]
    form_card: str

    def render(self) -> str:
        """The evidence block of the system prompt (stable for the whole run)."""
        p, b = self.plan, self.brief
        mood = p.mood
        parts = ["# 创作资料（检索自 CNPoetry-Hermes 语料，供本次创作参考）"]
        parts.append(f"## 题旨\n题材：{b.theme}" + (f"\n场景：{b.scene}" if b.scene else "")
                     + (f"\n缘起：{b.occasion}" if b.occasion else "")
                     + (f"\n抒情主人公：{b.persona}" if b.persona else "")
                     + (f"\n其他要求：{b.notes}" if b.notes else ""))
        parts.append("## 体裁\n" + self.form_card)
        if p.rhyme_options:
            rows = []
            for o in p.rhyme_options:
                rows.append(f"- {o['label']}（{o.get('width', '')}{'，' + o['shengqing'] if o.get('shengqing') else ''}）："
                            + "".join(o["members"][:24]))
            head = f"## 可选韵部（{p.rhyme_standard}）" + ("——已指定，须用此韵" if p.rhyme else "")
            parts.append(head + "\n" + "\n".join(rows))
        axes = "；".join(mood.axis_summary()) or "各轴均衡"
        m = [f"## 目标意境：{mood.label}"]
        for comp, w in mood.components:
            m.append(f"- 《二十四诗品·{comp.name}》（{comp.en}，权重{w:.0%}）：{comp.gist}")
            m.append(f"  原文：{comp.source_text_simplified}")
        m.append(f"- 八轴取向：{axes}")
        m.append(f"- 意象：{'、'.join(mood.palette[:16])}")
        m.append(f"- 措辞：{'、'.join(mood.diction[:12])}")
        m.append(f"- 笔法：{'；'.join(mood.craft)}")
        m.append(f"- 避忌：{'；'.join(mood.avoid)}")
        m.append(f"- 抒情姿态：{mood.stance}；美感：{mood.beauty}")
        if self.mood_lines:
            m.append("- 典范句（已逐字核对原文）：")
            for ex in self.mood_lines[:4]:
                m.append(f"  · {ex.citation()}")
        parts.append("\n".join(m))
        if self.palette:
            parts.append("## 意境词库（带平仄：○平 ●仄 ◌/◍ 据用例推定 ◐两读）\n"
                         + DictionPalette.prompt_block(self.palette))
        if self.evidence:
            parts.append("## 参照作品（学其意境与笔法，不得袭用原句）\n" + evidence_block(self.evidence))
        if p.style:
            from ..retrieval.poets import PoetStyles
            parts.append(PoetStyles.prompt_block(p.style))
        if self.principles:
            rows = [f"- {pr.ref}「{pr.heading}」：{pr.principle}" for pr in self.principles]
            parts.append("## 创作原则（《人间词话》）\n" + "\n".join(rows))
        if p.constraints:
            c = p.constraints
            rows = []
            if c.get("acrostic"):
                rows.append(f"- 藏头：各句首字依次为「{c['acrostic']}」")
            if c.get("include"):
                rows.append(f"- 须嵌入：{'、'.join(c['include'])}")
            if c.get("avoid"):
                rows.append(f"- 须回避：{'、'.join(c['avoid'])}")
            parts.append("## 硬性要求\n" + "\n".join(rows))
        return "\n\n".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "evidence": [e.to_dict() for e in self.evidence],
            "mood_lines": [e.to_dict() for e in self.mood_lines],
            "palette": [w.to_dict() for w in self.palette],
            "principles": [p.to_dict() for p in self.principles],
            "form_card": self.form_card,
        }


# ── plan resolution ──────────────────────────────────────────────────
def resolve_mood(lib: Library, brief: Brief) -> MoodSpec:
    atlas = lib.atlas
    if brief.mood.strip():
        return atlas.resolve(brief.mood, lib.analyzer)
    description = "，".join(x for x in (brief.scene, brief.theme, brief.occasion) if x)
    if description:
        try:
            spec = atlas.resolve(description, lib.analyzer)
            spec.inferred = True
            return spec
        except UnknownMood:
            pass
    return atlas.spec({DEFAULT_MOOD: 1.0}, query="", inferred=True)


def resolve_form(lib: Library, brief: Brief, mood: MoodSpec) -> FormSpec:
    if brief.form.strip():
        name = brief.form.strip()
        if brief.variant and lib.forms.get(name).family == "ci":
            name = f"{name}（{brief.variant}）"
        return lib.forms.get(name)
    for f in mood.forms:
        if f in ("五绝", "七绝", "五律", "七律"):
            return lib.forms.get(f)
    return lib.forms.get(DEFAULT_FORM)


def _ping_rhyme_options(lib: Library, mood: MoodSpec, palette: Sequence[WordItem],
                        k: int) -> List[Dict[str, Any]]:
    rb = lib.rhymes
    palette_chars = {w.word[-1] for w in palette} | {c for w in palette for c in w.word}
    scored = []
    for r in rb.all("平"):
        width = _WIDTH_SCORE.get(r.width, 0.0)
        if width == 0.0:
            continue
        affinity = sum(w * rb.mood_affinity(r.name, m.id) for m, w in mood.components)
        members = rb.candidates(r.name, k=48, require_tone="平")
        cover = len(set(members) & palette_chars)
        scored.append((affinity + 0.6 * width + 0.08 * min(cover, 6), r, members))
    scored.sort(key=lambda t: (-t[0], t[1].label))
    return [_option(r, members) for _, r, members in scored[:k]]


def _option(r: Any, members: List[str]) -> Dict[str, Any]:
    return {"name": r.name, "label": r.label, "width": r.width, "shengqing": r.shengqing,
            "cilin": list(r.cilin), "members": members}


def _ci_rhyme_options(lib: Library, spec: FormSpec, mood: MoodSpec, k: int) -> List[Dict[str, Any]]:
    from ..verify.hints import SubstitutionHints

    tune = spec.tune
    assert tune is not None
    rhyme_marks = [s.rhyme for s in tune.slots if s.rhyme]
    if not rhyme_marks:
        return []
    tone_class = tune.groups.get(rhyme_marks[0], "平")
    hints = SubstitutionHints(lib)
    rb = lib.rhymes
    scored = []
    for section in _SECTIONS:
        meta = rb.shengqing(section)
        if not meta:
            continue
        members = hints.section_members(section, tone_class, k=40)
        if len(members) < 12:
            continue
        affinity = sum(w for m, w in mood.components if m.id in meta.get("moods", []))
        scored.append((affinity + 0.02 * min(len(members), 40), section, meta, members))
    scored.sort(key=lambda t: (-t[0], _SECTIONS.index(t[1])))
    return [{"name": section, "label": f"{section}（{meta.get('rhymes', '')}·{tone_class}声）",
             "width": "", "shengqing": meta.get("quality", ""), "tone_class": tone_class,
             "members": members}
            for _, section, meta, members in scored[:k]]


def resolve_plan(lib: Library, brief: Brief, *, rhyme_options: int = 4) -> Plan:
    mood = resolve_mood(lib, brief)
    form = resolve_form(lib, brief, mood)
    plan = Plan(form=form, mood=mood, acrostic=brief.acrostic.strip(),
                include=[w for w in brief.include if w.strip()],
                avoid=[w for w in brief.avoid if w.strip()])
    family = form.family
    palette = lib.palette.build(mood, brief.theme, form, k=40) if family != "modern" else []
    plan.palette = palette
    if family == "jinti":
        q = brief.qishi.strip()
        if q and q not in QISHI:
            raise RhymeError(f"unknown 起式 {q!r}", details={"allowed": list(QISHI)})
        plan.qishi = q or None
        plan.n_lines = form.lines
        plan.line_lengths = [form.chars_per_line or 7] * (form.lines or 4)
    elif family == "ci" and form.tune is not None:
        plan.variant = form.tune.label
        plan.n_lines = len(form.tune.clauses)
        plan.line_lengths = [c.length for c in form.tune.clauses]
    elif family == "gufeng":
        plan.line_lengths = []
    elif family == "duilian":
        plan.n_lines = 2
    if family in ("jinti", "gufeng"):
        plan.rhyme_standard = "平水韵"
        if brief.rhyme.strip():
            r = lib.rhymes.get(brief.rhyme)
            if r is None or r.tone != "平":
                raise RhymeError(f"{brief.rhyme} is not a 平声 rhyme of 平水韵",
                                 details={"examples": ["东", "下平七阳", "上平四支"]})
            plan.rhyme = r.name
            plan.rhyme_options = [_option(r, lib.rhymes.candidates(r.name, k=48, require_tone="平"))]
        else:
            plan.rhyme_options = _ping_rhyme_options(lib, mood, palette, rhyme_options)
    elif family == "ci":
        plan.rhyme_standard = "词林正韵"
        plan.rhyme_options = _ci_rhyme_options(lib, form, mood, rhyme_options)
    if brief.style_of.strip():
        plan.style = lib.poets.profile(brief.style_of)
    return plan


def gather(lib: Library, brief: Brief, plan: Plan, *, k_evidence: int = 6) -> Dossier:
    palette = plan.palette
    query = " ".join(x for x in (brief.theme, brief.scene) if x)
    evidence = lib.retriever.retrieve(query=query, spec=plan.mood, form=plan.form,
                                      author=(plan.style or {}).get("author", "") if plan.style else "",
                                      k=k_evidence)
    mood_lines: List[Exemplar] = []
    for comp, _ in plan.mood.components:
        mood_lines.extend(lib.atlas.exemplars(comp.id)[:2])
    principles = lib.atlas.principles_for("prompt")[:6]
    rhyme_label = None
    if plan.rhyme:
        opt = plan.option(plan.rhyme)
        rhyme_label = opt["label"] if opt else plan.rhyme
    card = lib.forms.card(plan.form, plan.qishi, rhyme_label)
    return Dossier(plan=plan, brief=brief, evidence=evidence, mood_lines=mood_lines,
                   palette=palette or [], principles=principles, form_card=card)
