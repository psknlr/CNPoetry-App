"""The deterministic verifier: one call, every check, one report.

``Verifier.verify(text, form, …)`` runs, in order:

1. prosody for the form family (:mod:`tuiqiao.verify.prosody`);
2. style — 重字 (近体: warning; 词: note) and 代字 (《人间词话》);
3. user constraints — 藏头 (acrostic), required and forbidden words;
4. originality against the 26 720-poem corpus (copied / stock / echo);
5. mood adherence to a target :class:`MoodSpec` (advisory, never blocking).

Nothing here calls a language model, so the same poem always gets the same
report — the composition loop relies on that to decide whether a revision
really improved a draft.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple, Union

from ..errors import InvalidRequest
from ..knowledge.originality import _CJK_RUN
from ..poetics.forms import FormSpec
from ..poetics.moods import MoodSpec
from .hints import SubstitutionHints, mood_boost
from .prosody import (
    Ctx,
    ProsodyResult,
    check_ci,
    check_duilian,
    check_gufeng,
    check_jinti,
    check_modern,
    cjk_runs,
)
from .report import WEIGHT, Issue, VerificationReport, mark_grid, where

_TITLE = re.compile(r"^\s*[《「〈](.+?)[》」〉]\s*$")

#: Weights of the component scores in ``overall`` (renormalised over present ones).
SCORE_WEIGHTS = {"structure": 0.15, "prosody": 0.25, "rhyme": 0.20, "originality": 0.15,
                 "mood": 0.15, "constraints": 0.10}


def split_title(text: str) -> Tuple[str, str]:
    """Detach a leading 《题目》 line, if any."""
    lines = (text or "").strip().splitlines()
    if len(lines) > 1:
        m = _TITLE.match(lines[0])
        if m:
            return m.group(1).strip(), "\n".join(lines[1:])
    return "", text or ""


class Verifier:
    def __init__(self, lib=None):
        if lib is None:
            from ..retrieval.library import get_library
            lib = get_library()
        self.lib = lib
        self.hints = SubstitutionHints(lib)

    # ── public API ────────────────────────────────────────────────────
    def verify(self, text: Union[str, Sequence[str]], form: Union[str, FormSpec], *,
               qishi: Optional[str] = None, rhyme: Optional[str] = None, variant: Optional[str] = None,
               mood: Union[str, MoodSpec, None] = None, constraints: Optional[Dict] = None,
               allow_quotes: bool = False, palette: Sequence = (), originality: bool = True,
               hints: bool = True) -> VerificationReport:
        spec = form if isinstance(form, FormSpec) else self.lib.forms.get(form)
        if not isinstance(text, str):
            text = "\n".join(text)
        title, body = split_title(text)
        if not cjk_runs(body):
            raise InvalidRequest("The poem contains no Chinese characters.")
        mood_spec = self._mood_spec(mood)
        kb = self.lib.kb
        ctx = Ctx(self.lib, self.hints, used=frozenset(kb.t2s("".join(cjk_runs(body)))),
                  boost=mood_boost(mood_spec.palette) if mood_spec else frozenset(),
                  palette=tuple(palette or ()), with_hints=hints)
        clauses = cjk_runs(body)
        family = spec.family
        if family == "jinti":
            res = check_jinti(ctx, clauses, spec, qishi=qishi, rhyme=rhyme)
        elif family == "ci":
            res = check_ci(ctx, clauses, spec, variant=variant)
        elif family == "gufeng":
            res = check_gufeng(ctx, clauses, spec)
        elif family == "duilian":
            res = check_duilian(ctx, body)
        else:
            res = check_modern(ctx, body)

        issues: List[Issue] = list(res.issues)
        issues += self._repeats(ctx, res, spec)
        issues += self._daizi(ctx, res)
        c_issues, c_score = self._constraints(ctx, res.lines, constraints)
        issues += c_issues
        mark_grid(res.grid, issues)

        o_issues, o_report, o_score = self._originality(ctx, res.lines, allow_quotes) if originality \
            else ([], None, None)
        m_issues, m_report, m_score = self._mood(res.lines, mood_spec)
        issues += o_issues + m_issues

        scores = self._scores(res, issues, o_score, m_score, c_score)
        meta = dict(res.meta)
        meta["family"] = family
        if constraints:
            meta["constraints"] = constraints
        return VerificationReport(form={"id": spec.id, "name": spec.name, "family": family},
                                  lines=res.lines, grid=res.grid, issues=issues, meta=meta,
                                  scores=scores, originality=o_report, mood=m_report, title=title)

    # ── parts ─────────────────────────────────────────────────────────
    def _mood_spec(self, mood: Union[str, MoodSpec, None]) -> Optional[MoodSpec]:
        if mood is None or isinstance(mood, MoodSpec):
            return mood
        if not str(mood).strip():
            return None
        return self.lib.atlas.resolve(str(mood), self.lib.analyzer)

    @staticmethod
    def _repeats(ctx: Ctx, res: ProsodyResult, spec: FormSpec) -> List[Issue]:
        """重字: repeated characters other than reduplication (叠字) and 叠句."""
        if spec.family not in ("jinti", "ci"):
            return []
        skip_lines = set(res.meta.get("repeat_lines", []))
        occ: Dict[str, List[Tuple[int, int]]] = {}
        for i, ln in enumerate(res.lines):
            if i in skip_lines:
                continue
            f = ctx.fold(ln)
            for p, ch in enumerate(f):
                if (p > 0 and f[p - 1] == ch) or (p + 1 < len(f) and f[p + 1] == ch):
                    continue
                occ.setdefault(ch, []).append((i, p))
        out: List[Issue] = []
        sev = "warning" if spec.family == "jinti" else "info"
        for _ch, places in occ.items():
            if len(places) < 2:
                continue
            if all(res.grid[i][p].rhyme for i, p in places):
                continue                     # already reported as 重韵
            # report at the last occurrence that is not a rhyme foot, so that a
            # hint never breaks the rhyme
            i, p = next(((a, b) for a, b in reversed(places) if not res.grid[a][b].rhyme), places[-1])
            cell = res.grid[i][p]
            req = cell.required if cell.required in ("平", "仄") else None
            tail = "；近体忌重字" if spec.family == "jinti" else ""
            out.append(Issue("style.repeat_char", sev,
                             f"「{res.lines[i][p]}」重出（{'、'.join(where(a, b) for a, b in places)}）{tail}",
                             line=i, pos=p, char=res.lines[i][p],
                             suggestions=ctx.chars(res.lines[i], p, req) if sev == "warning" else []))
        return out

    def _daizi(self, ctx: Ctx, res: ProsodyResult) -> List[Issue]:
        atlas = self.lib.atlas
        found = []
        for d in atlas.daizi:
            w = ctx.fold(d["word"])
            for i, ln in enumerate(res.lines):
                p = ctx.fold(ln).find(w)
                if p >= 0:
                    found.append((d, i, p))
                    break
        if not found:
            return []
        pr = atlas.principle("daizi")
        sev = "warning" if len(found) >= 2 else "info"
        return [Issue("style.daizi", sev,
                      f"{where(i, p)}用代字「{res.lines[i][p:p + len(d['word'])]}」（代「{d['means']}」），"
                      f"宜直写其物，以意足语妙为上", line=i, pos=p, span=len(d["word"]),
                      ref=pr.ref if pr else "")
                for d, i, p in found]

    @staticmethod
    def _constraints(ctx: Ctx, lines: List[str], constraints: Optional[Dict]) -> Tuple[List[Issue], Optional[float]]:
        if not constraints:
            return [], None
        issues: List[Issue] = []
        total = ok = 0
        folded = [ctx.fold(ln) for ln in lines]
        acro = "".join(cjk_runs(str(constraints.get("acrostic") or "")))
        for k, ch in enumerate(acro):
            total += 1
            if k >= len(lines):
                issues.append(Issue("constraint.acrostic", "error",
                                    f"藏头「{acro}」需{len(acro)}句，诗只有{len(lines)}句", expected=acro))
                break
            m = _CJK_RUN.search(lines[k])
            if m and ctx.fold(m.group()[0]) == ctx.fold(ch):
                ok += 1
            else:
                first = m.group()[0] if m else ""
                issues.append(Issue("constraint.acrostic", "error",
                                    f"{where(k, m.start() if m else 0)}应以「{ch}」起（藏头），今为「{first}」",
                                    line=k, pos=m.start() if m else 0, char=first, expected=ch))
        whole = "\n".join(folded)
        for w in constraints.get("include") or []:
            total += 1
            if ctx.fold(w) in whole:
                ok += 1
            else:
                issues.append(Issue("constraint.include", "error", f"未用指定字词「{w}」", expected=w))
        for w in constraints.get("avoid") or []:
            total += 1
            fw = ctx.fold(w)
            locs = [(i, f.find(fw)) for i, f in enumerate(folded) if fw and fw in f]
            if not locs:
                ok += 1
            for i, p in locs:
                issues.append(Issue("constraint.avoid", "error", f"{where(i, p)}用了须回避的「{w}」",
                                    line=i, pos=p, span=len(w), char=lines[i][p:p + len(w)]))
        return issues, (ok / total if total else None)

    def _originality(self, ctx: Ctx, lines: List[str], allow_quotes: bool) -> Tuple[List[Issue], Optional[Dict], Optional[float]]:
        runs: List[Tuple[int, int, str]] = []
        for i, ln in enumerate(lines):
            for m in _CJK_RUN.finditer(ln):
                runs.append((i, m.start(), m.group()))
        if not runs:
            return [], None, None
        rep = self.lib.originality.check([r[2] for r in runs])
        issues: List[Issue] = []
        counts = {"copied": 0, "stock": 0, "echo": 0}
        for o in rep.overlaps:
            i, off, _ = runs[o.clause_index]
            counts[o.kind] += 1
            cite = self._cite(o.sources)
            text = lines[i][off + o.start:off + o.end]
            pos = off + o.start
            ev = {"occurrences": o.occurrences, "sources": [x.to_dict() for x in o.sources[:3]]}
            if o.kind == "copied":
                head = f"{where(i)}「{text}」整句与{cite}相同" if o.full_clause \
                    else f"{where(i, pos)}起「{text}」与{cite}重合{o.length}字"
                issues.append(Issue("originality.copied", "warning" if allow_quotes else "error",
                                    head + ("（引用）" if allow_quotes else "，属照搬，须改写"),
                                    line=i, pos=pos, span=o.length, evidence=ev))
            elif o.kind == "stock":
                issues.append(Issue("originality.stock", "warning",
                                    f"{where(i, pos)}起「{text}」为习见套语（语料中{o.occurrences}见），宜求新",
                                    line=i, pos=pos, span=o.length, evidence=ev))
            else:
                issues.append(Issue("originality.echo", "info", f"{where(i, pos)}起「{text}」近于{cite}，属化用",
                                    line=i, pos=pos, span=o.length, evidence=ev))
        penalty = (0.2 if allow_quotes else 0.6) * bool(counts["copied"]) \
            + 0.15 * min(2, counts["stock"]) + 0.03 * min(3, counts["echo"])
        return issues, rep.to_dict(), max(0.0, 1.0 - penalty)

    def _cite(self, sources) -> str:
        """「唐·王之涣《登鹳雀楼》」 — up to two attributions, in simplified script."""
        t2s = self.lib.kb.t2s
        parts: List[str] = []
        authors = set()
        for s in sources:
            if s.author in authors:
                continue
            authors.add(s.author)
            parts.append(f"{t2s(s.dynasty)}·{t2s(s.author)}《{t2s(s.title)}》")
            if len(parts) == 2:
                break
        if not parts:
            return "古人成句"
        line = t2s(sources[0].line)
        more = f"等{len(sources)}处" if len(sources) > 2 else ""
        return f"{'、'.join(parts)}{more}「{line}」"

    def _mood(self, lines: List[str], spec: Optional[MoodSpec]) -> Tuple[List[Issue], Optional[Dict], Optional[float]]:
        if spec is None:
            return [], None, None
        adh = self.lib.analyzer.adherence("\n".join(lines), spec)
        issues = [Issue("mood.conflict" if ai.status == "conflict" else "mood.absent",
                        "warning" if ai.status == "conflict" else "info", ai.message,
                        evidence={"axis": ai.axis, "target": round(ai.target, 3), "actual": round(ai.actual, 3),
                                  "hints": ai.suggestions[:6]})
                  for ai in adh.issues]
        issues += [Issue("mood.emotion", "warning", f"情感与目标意境相悖：{c}") for c in adh.emotion_conflicts]
        report = adh.to_dict()
        report["target"] = spec.to_dict()
        return issues, report, adh.score

    @staticmethod
    def _scores(res: ProsodyResult, issues: List[Issue], o_score: Optional[float], m_score: Optional[float],
                c_score: Optional[float]) -> Dict[str, float]:
        scores: Dict[str, float] = {"structure": 1.0 if res.structure_ok else 0.0}
        if res.checked:
            cost = sum(WEIGHT[i.severity] for i in issues if i.category in ("tone", "couplet"))
            scores["prosody"] = max(0.0, 1.0 - cost / res.checked)
        if res.feet:
            rep = sum(WEIGHT[i.severity] for i in issues if i.code == "rhyme.repeated")
            scores["rhyme"] = max(0.0, (res.feet_ok - rep) / res.feet)
        for key, val in (("originality", o_score), ("mood", m_score), ("constraints", c_score)):
            if val is not None:
                scores[key] = val
        present = {k: v for k, v in scores.items() if k in SCORE_WEIGHTS}
        wsum = sum(SCORE_WEIGHTS[k] for k in present)
        scores["overall"] = sum(SCORE_WEIGHTS[k] * v for k, v in present.items()) / wsum if wsum else 0.0
        return scores
