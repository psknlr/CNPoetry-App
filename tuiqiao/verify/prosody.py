"""Prosody checks per form family.

* **近体** — tone templates (起式 chosen automatically unless given), the
  「二四六分明」 positions, the accepted 拗救 patterns (孤平自救, 出句拗对句救,
  特拗), 孤平 and 三平尾, 失对/失粘 labels, and 平水韵 rhyme with 邻韵 handling.
* **词** — character-by-character alignment to the tune's slots (variants tried
  automatically), 去声 notes, rhyme groups checked against 词林正韵 sections
  (通叶 tunes jointly), 叠句.
* **古风** — even-line rhyme in 词林正韵 sections with 换韵 segmentation.
* **对联** — matching clause structure, 上仄下平, opposed rhythm points, 重字.

Every check is position-precise and, where a change is needed, carries
substitution hints.  Tone judgements go through :class:`ToneResolver`, so a
character with two readings is never reported as an error — at most as a
*risky* warning backed by corpus usage counts.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from ..errors import RhymeError
from ..knowledge.ngrams import FUNCTION_CHARS
from ..knowledge.originality import _CJK_RUN
from ..knowledge.rhymes import Rhyme
from ..knowledge.tones import PING, ZE, ToneInfo
from ..poetics.cipu import TuneForm
from ..poetics.forms import QISHI, FormRegistry, FormSpec
from .hints import SubstitutionHints
from .report import WEIGHT, Cell, Issue, where

if TYPE_CHECKING:  # pragma: no cover
    from ..retrieval.library import Library
    from ..retrieval.palette import WordItem

_KINDS = {"仄仄平平仄": "A", "平平仄仄平": "B", "平平平仄仄": "C", "仄仄仄平平": "D"}


@dataclass
class Ctx:
    """Shared state for one verification run."""

    lib: Library
    hints: SubstitutionHints
    used: FrozenSet[str] = frozenset()        # folded characters of the poem
    boost: FrozenSet[str] = frozenset()       # mood-palette characters
    palette: Sequence[WordItem] = ()
    with_hints: bool = True

    def fold(self, s: str) -> str:
        return self.lib.kb.t2s(s)

    def info(self, ch: str) -> ToneInfo:
        return self.lib.tones.info(ch)

    def eff(self, ch: str) -> Optional[str]:
        return self.info(ch).effective

    def det(self, *chars: str) -> bool:
        return all(self.info(c).determinate for c in chars)

    def chars(self, line: str, pos: int, tone: Optional[str]) -> List[str]:
        if not self.with_hints:
            return []
        return self.hints.chars(line, pos, tone, exclude=self.used, boost=self.boost)

    def words(self, line: str, pos: int, required: Callable[[int], str]) -> List[str]:
        """Palette words fitting a two-character window around ``pos``."""
        if not (self.with_hints and self.palette):
            return []
        out: List[str] = []
        for a in (pos - 1, pos):
            b = a + 2
            if a < 0 or b > len(line):
                continue
            pattern = "".join(required(i) or "中" for i in range(a, b))
            for w in self.hints.words(self.palette, pattern, exclude=[line[a:b]]):
                if w not in out:
                    out.append(w)
        return out[:6]

    def rhyme_hints(self, line: str, pos: int, members: Sequence[str]) -> List[str]:
        if not self.with_hints:
            return []
        return self.hints.rhyme_chars(line, pos, members, exclude=self.used, boost=self.boost)


@dataclass
class ProsodyResult:
    lines: List[str]
    grid: List[List[Cell]]
    issues: List[Issue] = field(default_factory=list)
    meta: Dict = field(default_factory=dict)
    checked: int = 0          # constrained tone positions examined
    feet: int = 0             # rhyme feet examined
    feet_ok: int = 0
    structure_ok: bool = True

    @property
    def cost(self) -> float:
        return sum(WEIGHT[i.severity] for i in self.issues)


# ── segmentation ──────────────────────────────────────────────────────
def cjk_runs(text: str) -> List[str]:
    return _CJK_RUN.findall(text or "")


def segment_regular(clauses: List[str], n: int, m: int, name: str) -> Tuple[List[str], List[Issue], bool]:
    """Fit clauses to n lines × m characters (re-chunking unpunctuated text)."""
    if len(clauses) == n and all(len(c) == m for c in clauses):
        return clauses, [], True
    total = "".join(clauses)
    if len(total) == n * m:
        lines = [total[i * m:(i + 1) * m] for i in range(n)]
        note = Issue("structure.resegmented", "info", f"句读与{name}不合，已按每句{m}字重新断句")
        return lines, [note], True
    issues: List[Issue] = []
    if len(clauses) != n:
        issues.append(Issue("structure.line_count", "error",
                            f"{name}应为{n}句，实为{len(clauses)}句（共{len(total)}字，应{n * m}字）",
                            expected=str(n)))
    for i, c in enumerate(clauses):
        if len(c) != m:
            issues.append(Issue("structure.line_length", "error",
                                f"{where(i)}「{c}」为{len(c)}字，{name}每句应{m}字", line=i, expected=str(m)))
    return clauses, issues, False


def _template_tone(template: str, strict: Sequence[int]) -> Callable[[int], str]:
    """Required tone at a position: the template's at strict positions, else free."""
    def required(k: int) -> str:
        return template[k] if k in strict else "中"
    return required


def _usage_phrase(info: ToneInfo) -> str:
    """「此字平仄两读，诗中多作平声（83%，209例）」 — the evidence behind a warning."""
    p = info.p_ping if info.p_ping is not None else 0.5
    share = p if info.effective == PING else 1 - p
    head = "此字韵书无考" if info.dictionary == "无考" else "此字平仄两读"
    return f"{head}，诗中多作{info.effective}声（{round(100 * share)}%，{info.votes}例）"


def _cells(ctx: Ctx, line: str) -> List[Cell]:
    return [Cell(ch, mark=ctx.info(ch).mark()) for ch in line]


# ── 近体 ──────────────────────────────────────────────────────────────
def _dui_nian(ctx: Ctx, lines: List[str], i: int) -> str:
    """Name a second-character fault: 失对 (within a couplet) / 失粘 (across)."""
    if i == 0 or len(lines[i - 1]) < 2 or len(lines[i]) < 2:
        return ""
    a, b = ctx.eff(lines[i - 1][1]), ctx.eff(lines[i][1])
    if a is None or b is None:
        return ""
    if i % 2 == 1 and a == b:
        return "（与出句失对）"
    if i % 2 == 0 and a != b:
        return "（与上联对句失粘）"
    return ""


def _jinti_tones(ctx: Ctx, lines: List[str], tpl: List[str], rhyme_lines: Set[int], m: int,
                 grid: List[List[Cell]]) -> Tuple[List[Issue], int]:
    tones = ctx.lib.tones
    strict = FormRegistry.strict_positions(m)
    o = m - 5
    issues: List[Issue] = []
    checked = 0
    for i, line in enumerate(lines):
        if i >= len(tpl) or len(line) != m:
            continue
        T = tpl[i]
        kind = _KINDS.get(T[o:], "?")
        row = grid[i]
        for p, cell in enumerate(row):
            cell.required, cell.strict = T[p], p in strict
        V: Dict[int, Tuple[str, ToneInfo]] = {}
        for p in strict:
            if p == m - 1 and i in rhyme_lines:
                continue                     # rhyme foot: judged by the rhyme check
            checked += 1
            out, info = tones.check(line[p], T[p])
            if out in ("violation", "risky"):
                V[p] = (out, info)
            else:
                row[p].status = "ambiguous" if out == "unknown" else "ok"
        notes: Dict[int, str] = {}
        p0, p2, p3 = o, o + 2, o + 3
        e0, e2 = ctx.eff(line[p0]), ctx.eff(line[p2])

        if kind == "A":                      # 仄仄平平仄: 出句拗, 对句救
            big, small = p3 in V, e2 == ZE
            if big or small:
                j = i + 1
                nxt = (lines[j] if j < len(lines) and j < len(tpl) and len(lines[j]) == m
                       and _KINDS.get(tpl[j][o:]) == "B" else None)
                r = ctx.eff(nxt[p2]) if nxt else ZE
                if nxt is not None and r in (PING, None):
                    if big and small:
                        desc = f"第{p2 + 1}、{p3 + 1}字俱仄"
                    elif big:
                        desc = f"第{p3 + 1}字当平而仄"
                    else:
                        desc = f"第{p2 + 1}字用仄"
                    cond = "" if r == PING else f"（「{nxt[p2]}」须取平声读法）"
                    issues.append(Issue("tone.aojiu", "info",
                                        f"{where(i)}{desc}，{where(j, p2)}「{nxt[p2]}」用平声相救，合「出句拗对句救」{cond}",
                                        line=i, pos=p2 if small else p3, span=2 if (big and small) else 1,
                                        evidence={"rescue": {"line": j, "pos": p2}}))
                    grid[j][p2].status = "accepted"
                    grid[j][p2].codes.append("tone.aojiu")
                    V.pop(p3, None)
                elif big and nxt is not None:
                    notes[p3] = f"；或于{where(j, p2)}改用平声相救（出句拗对句救）"
        elif kind == "B" and e0 == ZE:       # 平平仄仄平: 孤平
            if e2 == ZE:
                sev = "error" if ctx.det(line[p0], line[p2]) else "warning"
                issues.append(Issue("tone.guping", sev,
                                    f"{where(i)}犯孤平：第{p0 + 1}字「{line[p0]}」与第{p2 + 1}字「{line[p2]}」皆仄，"
                                    f"除韵脚外只剩一个平声。宜改第{p0 + 1}字为平，或改第{p2 + 1}字为平以本句自救",
                                    line=i, pos=p0, char=line[p0], expected=PING,
                                    suggestions=ctx.chars(line, p0, PING),
                                    evidence={"rescue_pos": p2, "rescue_hints": ctx.chars(line, p2, PING)}))
                grid[i][p2].codes.append("tone.guping")
            elif e2 == PING:
                issues.append(Issue("tone.guping_rescued", "info",
                                    f"{where(i)}第{p0 + 1}字用仄、第{p2 + 1}字用平，为孤平拗救（本句自救），合律",
                                    line=i, pos=p0))
            else:
                issues.append(Issue("tone.guping", "info",
                                    f"{where(i)}第{p0 + 1}字仄；第{p2 + 1}字「{line[p2]}」平仄两读，须读平声方免孤平",
                                    line=i, pos=p2, char=line[p2]))
        elif kind == "D" and e2 == PING and ctx.eff(line[p3]) == PING and ctx.eff(line[o + 4]) == PING:
            sev = "error" if ctx.det(line[p2], line[p3], line[o + 4]) else "warning"
            issues.append(Issue("tone.sanpingwei", sev,
                                f"{where(i)}末三字「{line[p2:]}」皆平，犯三平尾（古体句法，近体所忌）；第{p2 + 1}字宜改仄",
                                line=i, pos=p2, span=3, char=line[p2], expected=ZE,
                                suggestions=ctx.chars(line, p2, ZE)))
        elif kind == "C":                    # 平平平仄仄: 特拗 / 三仄尾
            if p3 in V and e2 == ZE:
                if e0 in (PING, None):
                    V.pop(p3)
                    shape = "平平仄平仄" if m == 5 else "仄仄平平仄平仄"
                    issues.append(Issue("tone.teao", "info",
                                        f"{where(i)}用特拗句式（{shape}），合律", line=i, pos=p2, span=2))
                else:
                    notes[p3] = f"；若欲用特拗句式，第{p0 + 1}字须用平"
            elif e2 == ZE and ctx.eff(line[p3]) == ZE and ctx.eff(line[o + 4]) == ZE:
                issues.append(Issue("tone.sanzewei", "info",
                                    f"{where(i)}末三字皆仄（三仄尾），律诗中偶见，宜慎用", line=i, pos=p2, span=3))

        for p, (out, info) in sorted(V.items()):
            ch, req = line[p], T[p]
            label = _dui_nian(ctx, lines, i) if p == 1 else ""
            words = ctx.words(line, p, _template_tone(T, strict))
            ev: Dict = {"tones": list(info.dict_tones)}
            if words:
                ev["words"] = words
            if out == "violation":
                issues.append(Issue("tone.violation", "error",
                                    f"{where(i, p)}「{ch}」应{req}，此字为{info.dictionary}声{label}{notes.get(p, '')}",
                                    line=i, pos=p, char=ch, expected=req,
                                    suggestions=ctx.chars(line, p, req), evidence=ev))
            else:
                ev.update({"p_ping": info.p_ping, "votes": info.votes})
                issues.append(Issue("tone.risky", "warning",
                                    f"{where(i, p)}「{ch}」应{req}；{_usage_phrase(info)}，"
                                    f"若取{req}声读法可保留{label}{notes.get(p, '')}",
                                    line=i, pos=p, char=ch, expected=req,
                                    suggestions=ctx.chars(line, p, req), evidence=ev))
    return issues, checked


def _resolve_rhyme(ctx: Ctx, rhyme: Optional[str]) -> Optional[Rhyme]:
    if not rhyme:
        return None
    r = ctx.lib.rhymes.get(rhyme)
    if r is None:
        raise RhymeError(f"Unknown 平水韵 rhyme: {rhyme}", details={"hint": "e.g. 东, 阳, 下平七阳"})
    if r.tone != PING:
        raise RhymeError(f"{r.label} is not a level-tone rhyme; 近体 rhymes on 平声.")
    return r


def _jinti_rhyme(ctx: Ctx, lines: List[str], spec: FormSpec, qishi: str, requested: Optional[Rhyme],
                 grid: List[List[Cell]]) -> Tuple[List[Issue], Dict, int, int]:
    rb = ctx.lib.rhymes
    m = spec.chars_per_line or 0
    rl = FormRegistry.rhyme_lines(spec, qishi)
    feet = [(i, lines[i][-1]) for i in rl if i < len(lines) and len(lines[i]) == m]
    first_in = 0 in rl
    core = [(i, c) for i, c in feet if not (first_in and i == 0)] or feet
    target = requested
    if target is None:
        votes: Counter = Counter()
        weight: Counter = Counter()
        for _, c in core:
            for r in rb.rhymes_of(c, PING):
                votes[r.name] += 1
                weight[r.name] += r.usage.get(ctx.fold(c), 0)
        if votes:
            target = rb.rhymes[max(votes, key=lambda n: (votes[n], weight[n]))]
    issues: List[Issue] = []
    ok = 0
    seen: Dict[str, int] = {}
    members: List[str] = ctx.hints.rhyme_members(target.name, exclude=ctx.used) if (target and ctx.with_hints) else []
    neighbours = set(rb.neighbours(target.name)) if target else set()
    detail = []
    for i, c in feet:
        cell = grid[i][-1]
        cell.rhyme, cell.required, cell.strict = True, PING, True
        rs = rb.rhymes_of(c, PING)
        names = [r.name for r in rs]
        status = "ok"
        if target is not None and target.name in names:
            ok += 1
            cell.status = "ok"
        elif not rs:
            ze = rb.rhymes_of(c)
            info = ctx.info(c)
            if ze or info.effective == ZE:
                status = "not_ping"
                labels = "、".join(r.label for r in ze) or f"诗中多作仄声，{info.votes}例"
                issues.append(Issue("rhyme.not_ping", "error" if ze else "warning",
                                    f"{where(i, m - 1)}韵脚「{c}」为仄声（{labels}），近体须押平声韵",
                                    line=i, pos=m - 1, char=c, expected=target.name if target else PING,
                                    suggestions=ctx.rhyme_hints(lines[i], m - 1, members)))
            else:
                status = "unknown"
                issues.append(Issue("rhyme.unknown", "info",
                                    f"{where(i, m - 1)}韵脚「{c}」韵书无考，未能判定是否入{target.label if target else '韵'}",
                                    line=i, pos=m - 1, char=c))
        elif target is not None and neighbours & set(names):
            nb = next(r for r in rs if r.name in neighbours)
            if i == 0:
                ok += 1
                status = "neighbor_first"
                issues.append(Issue("rhyme.neighbor_first", "info",
                                    f"首句韵脚「{c}」属{nb.label}，为{target.label}之邻韵；首句借邻韵（孤雁出群）可用",
                                    line=0, pos=m - 1, char=c))
            else:
                status = "neighbor"
                issues.append(Issue("rhyme.neighbor", "error",
                                    f"{where(i, m - 1)}韵脚「{c}」属{nb.label}，与{target.label}虽为邻韵，近体不可通押（出韵）",
                                    line=i, pos=m - 1, char=c, expected=target.name,
                                    suggestions=ctx.rhyme_hints(lines[i], m - 1, members)))
        else:
            status = "out"
            labels = "、".join(r.label for r in rs)
            issues.append(Issue("rhyme.out", "error",
                                f"{where(i, m - 1)}韵脚「{c}」属{labels}，不在{target.label if target else '本韵'}（出韵）",
                                line=i, pos=m - 1, char=c, expected=target.name if target else "",
                                suggestions=ctx.rhyme_hints(lines[i], m - 1, members)))
        fc = ctx.fold(c)
        if fc in seen:
            issues.append(Issue("rhyme.repeated", "error",
                                f"{where(i, m - 1)}韵脚「{c}」与{where(seen[fc], m - 1)}重复（重韵）",
                                line=i, pos=m - 1, char=c, suggestions=ctx.rhyme_hints(lines[i], m - 1, members)))
        else:
            seen[fc] = i
        detail.append({"line": i, "char": c, "status": status, "rhymes": names})
    meta: Dict = {"standard": "平水韵", "feet": detail}
    if target is not None:
        meta.update({"name": target.name, "label": target.label, "width": target.width,
                     "shengqing": target.shengqing, "requested": requested is not None})
    return issues, meta, len(feet), ok


def check_jinti(ctx: Ctx, clauses: List[str], spec: FormSpec, *, qishi: Optional[str] = None,
                rhyme: Optional[str] = None) -> ProsodyResult:
    n, m = spec.lines or 4, spec.chars_per_line or 7
    lines, issues, structure_ok = segment_regular(clauses, n, m, spec.name)
    requested = _resolve_rhyme(ctx, rhyme)
    if qishi and qishi not in QISHI:
        raise RhymeError(f"Unknown 起式 {qishi}; use one of {', '.join(QISHI)}")
    candidates = [qishi] if qishi else list(QISHI)

    def evaluate(q: str, with_hints: bool) -> ProsodyResult:
        sub = Ctx(ctx.lib, ctx.hints, ctx.used, ctx.boost, ctx.palette, with_hints)
        tpl = ctx.lib.kb.qishi_template(q, m, n)
        grid = [_cells(sub, ln) for ln in lines]
        rl = set(FormRegistry.rhyme_lines(spec, q))
        t_issues, checked = _jinti_tones(sub, lines, tpl, rl, m, grid)
        r_issues, r_meta, feet, ok = _jinti_rhyme(sub, lines, spec, q, requested, grid)
        meta = {"qishi": q, "template": tpl, "rhyme": r_meta, "qishi_given": bool(qishi)}
        return ProsodyResult(lines, grid, t_issues + r_issues, meta, checked, feet, ok, structure_ok)

    default = spec.default_qishi or QISHI[0]
    scored = sorted(candidates, key=lambda q: (evaluate(q, False).cost, q != default, QISHI.index(q)))
    best = evaluate(scored[0], ctx.with_hints)
    best.issues = issues + best.issues
    return best


# ── 词 ────────────────────────────────────────────────────────────────
def _ci_eval(ctx: Ctx, chars: str, form: TuneForm) -> ProsodyResult:
    tones, rb = ctx.lib.tones, ctx.lib.rhymes
    lines: List[str] = []
    k = 0
    for c in form.clauses:
        lines.append(chars[k:k + c.length])
        k += c.length
    grid = [_cells(ctx, ln) for ln in lines]
    issues: List[Issue] = []
    checked = 0
    for li, (clause, line) in enumerate(zip(form.clauses, lines)):
        for p, (slot, ch) in enumerate(zip(clause.slots, line)):
            cell = grid[li][p]
            cell.required, cell.strict, cell.rhyme = slot.tone, slot.tone != "中", bool(slot.rhyme)
            if slot.lingzi:
                cell.codes.append("ci.lingzi")
            if slot.tone == "中" or slot.rhyme:
                continue
            checked += 1
            out, info = tones.check(ch, slot.tone)
            if out == "violation":
                issues.append(Issue("tone.violation", "error",
                                    f"{where(li, p)}「{ch}」应{slot.tone}（谱作{slot.mark}），此字为{info.dictionary}声",
                                    line=li, pos=p, char=ch, expected=slot.tone,
                                    suggestions=ctx.chars(line, p, slot.tone),
                                    evidence={"tones": list(info.dict_tones)}))
            elif out == "risky":
                issues.append(Issue("tone.risky", "warning",
                                    f"{where(li, p)}「{ch}」应{slot.tone}；{_usage_phrase(info)}，若取{slot.tone}声读法可保留",
                                    line=li, pos=p, char=ch, expected=slot.tone,
                                    suggestions=ctx.chars(line, p, slot.tone),
                                    evidence={"p_ping": info.p_ping, "votes": info.votes}))
            else:
                cell.status = "ambiguous" if out == "unknown" else "ok"
            if slot.qusheng and info.determinate and info.effective == ZE and "去" not in info.dict_tones:
                issues.append(Issue("tone.qusheng", "info",
                                    f"{where(li, p)}谱注宜用去声，「{ch}」为{''.join(info.dict_tones)}声",
                                    line=li, pos=p, char=ch, expected="去"))
        if clause.repeats_previous and li > 0 and ctx.fold(line) != ctx.fold(lines[li - 1]):
            issues.append(Issue("ci.repeat", "warning", f"{where(li)}为叠句，应重复上句「{lines[li - 1]}」",
                                line=li, expected=lines[li - 1]))

    # rhyme groups (词林正韵)
    feet: Dict[str, List[Tuple[int, int, str]]] = {}
    for li, clause in enumerate(form.clauses):
        for p, slot in enumerate(clause.slots):
            if slot.rhyme:
                feet.setdefault(slot.rhyme, []).append((li, p, lines[li][p]))
    group_tone = form.groups

    def majority(items: List[Tuple[str, Set[str]]]) -> Optional[str]:
        votes: Counter = Counter()
        for _, secs in items:
            votes.update(secs)
        if not votes:
            return None
        return max(sorted(votes), key=lambda s: votes[s])

    sections: Dict[str, Optional[str]] = {}
    if form.tongye:
        joint = [(ch, rb.cilin_sections_of(ch, group_tone.get(g, ZE))) for g, fs in feet.items() for _, _, ch in fs]
        sec = majority(joint)
        sections = {g: sec for g in feet}
    else:
        for g, fs in feet.items():
            sections[g] = majority([(ch, rb.cilin_sections_of(ch, group_tone.get(g, ZE))) for _, _, ch in fs])
    issues_r: List[Issue] = []
    n_feet = ok = 0
    groups_meta = []
    for g, fs in feet.items():
        tc = group_tone.get(g, ZE)
        sec = sections.get(g)
        members = ctx.hints.section_members(sec, tc, exclude=ctx.used) if (sec and ctx.with_hints) else []
        seen: Dict[str, Tuple[int, int]] = {}
        detail = []
        for li, p, ch in fs:
            n_feet += 1
            cell = grid[li][p]
            cell.required, cell.strict = tc, True
            has_tone = bool(rb.rhymes_of(ch, tc))
            secs = rb.cilin_sections_of(ch, tc)
            if not rb.rhymes_of(ch) and ctx.info(ch).effective in (tc, None):
                status = "unknown"
                issues_r.append(Issue("rhyme.unknown", "info", f"{where(li, p)}韵脚「{ch}」韵书无考，未能判定是否同部",
                                      line=li, pos=p, char=ch))
            elif not has_tone:
                issues_r.append(Issue("rhyme.tone", "error",
                                      f"{where(li, p)}韵脚「{ch}」应为{tc}声韵（谱作{g}）",
                                      line=li, pos=p, char=ch, expected=tc,
                                      suggestions=ctx.rhyme_hints(lines[li], p, members)))
                status = "tone"
            elif sec and sec in secs:
                ok += 1
                cell.status = "ok"
                status = "ok"
            else:
                status = "out"
                where_sec = "、".join(sorted(secs)) or "无考"
                issues_r.append(Issue("rhyme.out", "error",
                                      f"{where(li, p)}韵脚「{ch}」属{where_sec}，与本组{'（通叶）' if form.tongye else ''}韵{sec or ''}不同部（出韵）",
                                      line=li, pos=p, char=ch, expected=sec or "",
                                      suggestions=ctx.rhyme_hints(lines[li], p, members)))
            fc = ctx.fold(ch)
            if fc in seen and not form.clauses[li].repeats_previous:
                issues_r.append(Issue("rhyme.repeated", "warning",
                                      f"{where(li, p)}韵脚「{ch}」与{where(*seen[fc])}重复（重韵）",
                                      line=li, pos=p, char=ch, suggestions=ctx.rhyme_hints(lines[li], p, members)))
            else:
                seen.setdefault(fc, (li, p))
            detail.append({"line": li, "pos": p, "char": ch, "status": status})
        groups_meta.append({"mark": g, "tone": tc, "section": sec, "feet": detail})
    label = "；".join(f"{gm['mark']}{gm['section'] or '？'}" for gm in groups_meta) if len(groups_meta) > 1 \
        else (groups_meta[0]["section"] or "") if groups_meta else ""
    meta = {"variant": form.label, "layout": form.layout(), "category": form.category,
            "repeat_lines": [li for li, c in enumerate(form.clauses) if c.repeats_previous],
            "rhyme": {"standard": "词林正韵", "label": label, "tongye": form.tongye, "groups": groups_meta}}
    return ProsodyResult(lines, grid, issues + issues_r, meta, checked, n_feet, ok, True)


def check_ci(ctx: Ctx, clauses: List[str], spec: FormSpec, *, variant: Optional[str] = None) -> ProsodyResult:
    chars = "".join(clauses)
    forms = list(spec.variants) or ([spec.tune] if spec.tune else [])
    if variant:
        chosen = [f for f in forms if variant in f.label]
        if not chosen:
            raise RhymeError(f"《{spec.name}》 has no variant {variant!r}",
                             details={"variants": [f.label for f in forms]})
        forms = chosen
    fitting = [f for f in forms if f.n_chars == len(chars)]
    if not fitting:
        best = min(forms, key=lambda f: abs(f.n_chars - len(chars)))
        issues = [Issue("structure.char_count", "error",
                        f"《{spec.name}》{best.label}应为{best.n_chars}字，实为{len(chars)}字",
                        expected=str(best.n_chars),
                        evidence={"variants": {f.label: f.n_chars for f in forms}})]
        if len(clauses) == len(best.clauses):
            for k, (c, cl) in enumerate(zip(clauses, best.clauses)):
                if len(c) != cl.length:
                    issues.append(Issue("structure.clause_length", "error",
                                        f"{where(k)}「{c}」为{len(c)}字，谱为{cl.length}字（{cl.pattern}）",
                                        line=k, expected=cl.pattern))
        else:
            issues.append(Issue("structure.clause_count", "info",
                                f"句数{len(clauses)}，谱为{len(best.clauses)}句：{best.layout()}"))
        grid = [_cells(ctx, c) for c in clauses]
        return ProsodyResult(list(clauses), grid, issues,
                             {"variant": best.label, "layout": best.layout(), "category": best.category},
                             structure_ok=False)
    quick = Ctx(ctx.lib, ctx.hints, ctx.used, ctx.boost, ctx.palette, False)
    form = min(fitting, key=lambda f: _ci_eval(quick, chars, f).cost) if len(fitting) > 1 else fitting[0]
    res = _ci_eval(ctx, chars, form)
    if [len(c) for c in clauses] != [len(x) for x in res.lines] and len(clauses) > 1:
        res.issues.append(Issue("structure.resegmented", "info", f"句读与谱不尽相合，已依谱断句：{form.layout()}"))
    return res


# ── 古风 ──────────────────────────────────────────────────────────────
def check_gufeng(ctx: Ctx, clauses: List[str], spec: FormSpec) -> ProsodyResult:
    rb = ctx.lib.rhymes
    lines = list(clauses)
    m = spec.chars_per_line
    grid = [_cells(ctx, ln) for ln in lines]
    issues: List[Issue] = []
    for i, ln in enumerate(lines):
        if m and len(ln) != m:
            sev = "info" if m == 7 else "warning"    # 七言歌行 freely mixes line lengths
            issues.append(Issue("structure.line_length", sev,
                                f"{where(i)}为{len(ln)}字，{spec.name}以每句{m}字为常", line=i))
    if len(lines) % 2:
        issues.append(Issue("structure.line_count", "warning", f"古风宜为偶数句，今为{len(lines)}句"))

    def keys(ch: str) -> Set[Tuple[str, str]]:
        return {(s, r.tone_class) for r in rb.rhymes_of(ch) for s in r.cilin}

    feet = [(i, lines[i][-1]) for i in range(1, len(lines), 2) if lines[i]]
    segs: List[Dict] = []
    for i, ch in feet:
        k = keys(ch)
        if segs and segs[-1]["keys"] & k:
            segs[-1]["keys"] &= k
            segs[-1]["feet"].append((i, ch))
        else:
            segs.append({"keys": set(k), "feet": [(i, ch)]})
    # an isolated foot between two segments of one rhyme is an intruder, not a 换韵
    merged: List[Dict] = []
    intruders: List[Tuple[int, str]] = []
    for s in segs:
        if (len(merged) >= 2 and len(merged[-1]["feet"]) == 1 and merged[-2]["keys"] & s["keys"]):
            intruders.extend(merged.pop()["feet"])
            merged[-1]["keys"] &= s["keys"]
            merged[-1]["feet"].extend(s["feet"])
        else:
            merged.append(s)
    ok = 0
    for i, ch in intruders:
        issues.append(Issue("rhyme.out", "warning", f"{where(i, len(lines[i]) - 1)}韵脚「{ch}」与前后不押韵",
                            line=i, pos=len(lines[i]) - 1, char=ch))
    if len(feet) > 1:
        for s in merged:
            if len(s["feet"]) == 1:
                i, ch = s["feet"][0]
                issues.append(Issue("rhyme.isolated", "warning",
                                    f"{where(i, len(lines[i]) - 1)}韵脚「{ch}」与相邻韵脚不押（换韵宜每段两韵以上）",
                                    line=i, pos=len(lines[i]) - 1, char=ch))
            else:
                ok += len(s["feet"])
    elif feet:
        ok = 1
    runs = [s for s in merged if len(s["feet"]) > 1]
    if len(runs) > 1:
        issues.append(Issue("rhyme.switch", "info", f"全诗换韵{len(runs) - 1}次：" + " → ".join(
            "".join(ch for _, ch in s["feet"]) for s in runs)))
    for s in merged:
        for i, _ in s["feet"]:
            grid[i][-1].rhyme = True
            grid[i][-1].status = "ok" if len(s["feet"]) > 1 else grid[i][-1].status
    if merged and lines and lines[0] and keys(lines[0][-1]) & merged[0]["keys"]:
        grid[0][-1].rhyme = True                        # 首句入韵
    segs_meta: List[Dict[str, Any]] = [{"feet": [{"line": i, "char": ch} for i, ch in s["feet"]],
                  "sections": sorted({f"{a}{b}" for a, b in s["keys"]})} for s in merged]
    meta = {"rhyme": {"standard": "词林正韵（古体通押）", "segments": segs_meta,
                      "label": "、".join("/".join(x["sections"][:1]) for x in segs_meta if x["sections"])}}
    return ProsodyResult(lines, grid, issues, meta, 0, len(feet), ok, True)


# ── 对联 ──────────────────────────────────────────────────────────────
_PAIR_SPLIT = re.compile(r"[；;。！!？?]")


def split_couplet(text: str) -> Tuple[List[str], List[str]]:
    raw = [ln for ln in (text or "").splitlines() if cjk_runs(ln)]
    if len(raw) == 2:
        return cjk_runs(raw[0]), cjk_runs(raw[1])
    parts = [p for p in _PAIR_SPLIT.split(text or "") if cjk_runs(p)]
    if len(parts) == 2:
        return cjk_runs(parts[0]), cjk_runs(parts[1])
    runs = cjk_runs(text)
    if runs and len(runs) % 2 == 0:
        h = len(runs) // 2
        return runs[:h], runs[h:]
    return runs, []


def check_duilian(ctx: Ctx, text: str) -> ProsodyResult:
    up, down = split_couplet(text)
    up_s, down_s = "".join(up), "".join(down)
    lines = [up_s, down_s] if down else [up_s]
    grid = [_cells(ctx, ln) for ln in lines]
    issues: List[Issue] = []
    names = ("上联", "下联")
    if not down:
        issues.append(Issue("structure.couplet", "error", "未能分出上下联：请用换行或分号分隔上联与下联"))
        return ProsodyResult(lines, grid, issues, {}, structure_ok=False)
    structure_ok = [len(c) for c in up] == [len(c) for c in down]
    if not structure_ok:
        issues.append(Issue("structure.couplet", "error",
                            f"上下联句读不对等：上联{'/'.join(str(len(c)) for c in up)}字，"
                            f"下联{'/'.join(str(len(c)) for c in down)}字"))
    checked = 0
    for li, (s, want) in enumerate(((up_s, ZE), (down_s, PING))):
        if not s:
            continue
        checked += 1
        cell = grid[li][-1]
        cell.required, cell.strict = want, True
        out, info = ctx.lib.tones.check(s[-1], want)
        if out == "violation":
            issues.append(Issue("couplet.end_tone", "error",
                                f"{names[li]}末字「{s[-1]}」为{info.dictionary}声，{names[li]}应收{want}声（上仄下平）",
                                line=li, pos=len(s) - 1, char=s[-1], expected=want,
                                suggestions=ctx.chars(s, len(s) - 1, want)))
        elif out == "risky":
            issues.append(Issue("couplet.end_tone", "warning",
                                f"{names[li]}末字「{s[-1]}」平仄两读，多作{info.effective}声，{names[li]}应收{want}声",
                                line=li, pos=len(s) - 1, char=s[-1], expected=want))
        else:
            cell.status = "ok" if out == "ok" else "ambiguous"
    if structure_ok:
        offset = 0
        for k, (a, b) in enumerate(zip(up, down)):
            points = [p for p in (1, 3, 5) if p < len(a) - 1] + ([len(a) - 1] if k < len(up) - 1 else [])
            for p in points:
                checked += 1
                ea, eb = ctx.eff(a[p]), ctx.eff(b[p])
                if ea and eb and ea == eb and ctx.det(a[p], b[p]):
                    gp = offset + p
                    issues.append(Issue("couplet.rhythm", "warning",
                                        f"上下联第{gp + 1}字「{a[p]}」「{b[p]}」同为{ea}声（节奏点宜平仄相对）",
                                        line=1, pos=gp, char=b[p], expected=ZE if ea == PING else PING,
                                        suggestions=ctx.chars(down_s, gp, ZE if ea == PING else PING)))
            offset += len(a)
        pos_up: Dict[str, List[int]] = {}
        pos_dn: Dict[str, List[int]] = {}
        for i, ch in enumerate(ctx.fold(up_s)):
            pos_up.setdefault(ch, []).append(i)
        for i, ch in enumerate(ctx.fold(down_s)):
            pos_dn.setdefault(ch, []).append(i)
        for ch in pos_up.keys() & pos_dn.keys():
            if pos_up[ch] == pos_dn[ch] and ch in FUNCTION_CHARS:
                continue                                # 虚字 at the same place (…之事 / …之人)
            p = pos_dn[ch][0]
            issues.append(Issue("couplet.repeat", "warning",
                                f"上下联重字「{down_s[p]}」（上联第{pos_up[ch][0] + 1}字，下联第{p + 1}字）",
                                line=1, pos=p, char=down_s[p]))
    meta = {"clauses": {"up": up, "down": down}}
    return ProsodyResult(lines, grid, issues, meta, checked, 0, 0, structure_ok)


# ── 现代诗 ────────────────────────────────────────────────────────────
def check_modern(ctx: Ctx, text: str) -> ProsodyResult:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    grid = [[Cell(ch) for ch in ln] for ln in lines]
    return ProsodyResult(lines, grid, [], {}, 0, 0, 0, True)
