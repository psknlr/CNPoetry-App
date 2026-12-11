"""The 推敲 composition loop.

    brief → research (deterministic RAG) → conceive K 立意 → draft each (in parallel)
    → verify → targeted revision (accepted only when it verifiably improves)
    → critic (listwise, 《人间词话》 questions) → select → optional polish
    → provenance card and 【创作声明】

Every stage that needs judgement is an :class:`LLMRequest` with a JSON schema,
so the same loop runs on Claude or, offline, on the deterministic handlers in
:mod:`tuiqiao.compose.offline`.  Everything that can be checked is checked by
the verifier, never by the model.
"""
from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from .._version import __version__
from ..config import Settings, get_settings
from ..errors import (
    BudgetExceeded,
    InvalidRequest,
    LLMError,
    RhymeError,
    TuiqiaoError,
    UnknownForm,
    UnknownMood,
)
from ..llm import LLM, Budget, LLMRequest, LLMResult, LLMSession, StreamEvent, SystemBlock, get_llm
from ..poetics.forms import QISHI
from ..retrieval.library import Library, get_library
from ..verify import VerificationReport, Verifier
from . import prompts as P
from .format import clean_line, format_poem
from .localpoet import stable_seed
from .research import Dossier, Plan, gather, resolve_plan
from .schemas import BRIEF, CONCEPTIONS, CRITIQUE, DRAFT, REVISION, SCORE_KEYS
from .types import (
    DECLARATION,
    DECLARATION_EN,
    Brief,
    Candidate,
    CompositionRequest,
    CompositionResult,
    Conception,
    Version,
)

Event = Dict[str, Any]
EventCallback = Callable[[Event], None]

#: Request fields that override what the brief stage reads from the prompt.
EXPLICIT_FIELDS = ("theme", "form", "mood", "qishi", "rhyme", "variant", "style_of", "acrostic",
                   "include", "avoid")
#: Selection weights: verifier overall score vs. the critic's mean score.
W_VERIFIER, W_CRITIC, ERROR_PENALTY = 0.4, 0.6, 0.25


def _user(text: str) -> Dict[str, Any]:
    return {"role": "user", "content": text}


def _swap_qishi(q: str) -> str:
    return ("仄" if q.startswith("平") else "平") + q[1:]


def _mood_key(plan: Plan) -> str:
    return ",".join(f"{m.id}:{w:.3f}" for m, w in plan.mood.components)


def _light(report: Dict[str, Any]) -> Dict[str, Any]:
    return {k: report.get(k) for k in ("summary", "scores", "counts", "issues")}


def version_key(v: Version) -> Tuple[int, int, float]:
    """Lower is better: errors first, then warnings, then the verifier's overall score."""
    counts = v.report.get("counts", {})
    return (int(counts.get("error", 0)), int(counts.get("warning", 0)), -v.overall)


class _Run:
    """Per-run state shared by the stages (thread-safe event emission)."""

    def __init__(self, llm: LLM, budget: Budget, on_event: Optional[EventCallback]):
        self.id = uuid.uuid4().hex[:12]
        self.on_event = on_event
        self._lock = threading.Lock()
        self.session = LLMSession(llm, budget=budget, on_event=self._relay)
        self.warnings: List[str] = []
        self.budget_reached = False
        self.timings: Dict[str, float] = {}

    def emit(self, event: Event) -> None:
        if self.on_event is None:
            return
        with self._lock, contextlib.suppress(Exception):    # a broken UI sink must never break the run
            self.on_event(event)

    def _relay(self, ev: StreamEvent) -> None:
        self.emit({"type": "llm", **ev.to_dict()})

    def warn(self, message: str, **data: Any) -> None:
        self.warnings.append(message)
        self.emit({"type": "warning", "message": message, **data})

    def stage(self, name: str, status: str, **data: Any) -> None:
        if status == "start":
            self.timings[name] = time.monotonic()
        elif name in self.timings and status == "done":
            self.timings[name] = round((time.monotonic() - self.timings[name]) * 1000, 1)
        self.emit({"type": "stage", "stage": name, "status": status, **data})

    def call(self, req: LLMRequest) -> LLMResult:
        try:
            result = self.session.complete(req)
        except BudgetExceeded:
            self.budget_reached = True
            raise
        if req.schema is not None and result.data is None:
            from ..errors import LLMOutputError
            raise LLMOutputError(f"{req.label or req.role}: no structured answer",
                                 details={"stop_reason": result.stop_reason})
        return result


class Composer:
    """Runs the composition loop.  One instance can serve many concurrent runs."""

    def __init__(self, lib: Optional[Library] = None, llm: Optional[LLM] = None,
                 settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.lib = lib or get_library()
        self.llm = llm or get_llm(settings=self.settings)
        self.verifier = Verifier(self.lib)

    @property
    def offline(self) -> bool:
        return self.llm.name == "local"

    # ── entry point ──────────────────────────────────────────────────
    def compose(self, request: Union[CompositionRequest, Dict[str, Any], str],
                on_event: Optional[EventCallback] = None) -> CompositionResult:
        if isinstance(request, str):
            request = CompositionRequest(prompt=request)
        elif isinstance(request, dict):
            request = CompositionRequest.from_dict(request)
        request.validate()
        budget_usd = request.budget_usd if request.budget_usd is not None else self.settings.budget_usd
        run = _Run(self.llm, Budget(max_usd=budget_usd or None), on_event)
        run.emit({"type": "run", "id": run.id, "backend": self.llm.name, "request": request.to_dict()})
        started = time.monotonic()

        run.stage("brief", "start")
        brief, explicit = self._brief(run, request)
        run.emit({"type": "brief", "brief": brief.to_dict()})
        run.stage("brief", "done")

        run.stage("research", "start")
        plan = self._plan(run, brief, explicit)
        dossier = gather(self.lib, brief, plan)
        system = [SystemBlock(text, cache) for text, cache in P.system_blocks(dossier)]
        run.emit({"type": "plan", "plan": plan.to_dict(),
                  "evidence": [e.to_dict() for e in dossier.evidence],
                  "palette": [w.word for w in dossier.palette[:24]],
                  "principles": [p.ref for p in dossier.principles]})
        run.stage("research", "done")

        run.stage("conceive", "start")
        conceptions = self._conceive(run, request, brief, plan, system)
        run.emit({"type": "conceptions", "conceptions": [c.to_dict() for c in conceptions]})
        run.stage("conceive", "done")

        run.stage("draft", "start")
        candidates = [Candidate(id=c.id, conception=c) for c in conceptions]
        workers = max(1, min(len(candidates), 4 if not self.offline else 1))
        max_rev = request.max_revisions if request.max_revisions is not None else self.settings.max_revisions
        if workers == 1:
            for cand in candidates:
                self._develop(run, request, plan, system, cand, max_rev)
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tuiqiao-draft") as pool:
                list(pool.map(lambda cd: self._develop(run, request, plan, system, cd, max_rev), candidates))
        run.stage("draft", "done")
        alive = [c for c in candidates if c.best is not None]
        if not alive:
            first = next((c.error for c in candidates if c.error), "no draft was produced")
            raise LLMError(f"every candidate failed: {first}",
                           details={"candidates": [c.to_dict() for c in candidates]})

        run.stage("critic", "start")
        self._critique(run, request, plan, system, alive)
        run.stage("critic", "done")

        chosen = self._select(alive)
        run.emit({"type": "selected", "candidate": chosen.id,
                  "scores": {c.id: round(c.score, 4) for c in alive}})

        if request.polish and not self.offline:
            run.stage("polish", "start")
            self._polish(run, request, plan, system, chosen)
            run.stage("polish", "done")

        result = self._result(run, request, brief, plan, dossier, candidates, chosen, started)
        self._log(result)
        run.emit({"type": "result", "result": result.to_dict(full=False)})
        return result

    # ── brief ────────────────────────────────────────────────────────
    def _brief(self, run: _Run, request: CompositionRequest) -> Tuple[Brief, Dict[str, Any]]:
        explicit = {k: getattr(request, k) for k in EXPLICIT_FIELDS if getattr(request, k)}
        data: Dict[str, Any] = {}
        if request.prompt.strip():
            res = run.call(LLMRequest(
                role="brief", system=[SystemBlock(P.BRIEF_SYSTEM)],
                messages=[_user(P.brief_message(request.prompt, explicit))], schema=BRIEF,
                task={"prompt": request.prompt, "explicit": explicit}, label="brief"))
            data = dict(res.data or {})
        data.update(explicit)
        notes = str(data.get("notes", ""))
        qishi = str(data.get("qishi", "")) or next((q for q in QISHI if q in notes), "")
        theme = str(data.get("theme") or request.theme or clean_line(request.prompt)[:12] or "山水")
        brief = Brief(theme=theme.strip()[:40], scene=str(data.get("scene", "")),
                      occasion=str(data.get("occasion", "")), form=str(data.get("form", "")),
                      mood=str(data.get("mood", "")), style_of=str(data.get("style_of", "")),
                      rhyme=str(data.get("rhyme", "")), qishi=qishi, variant=str(data.get("variant", "")),
                      acrostic=clean_line(str(data.get("acrostic", ""))),
                      include=[clean_line(w) for w in data.get("include", []) if clean_line(w)],
                      avoid=[clean_line(w) for w in data.get("avoid", []) if clean_line(w)],
                      persona=str(data.get("persona", "")), notes=notes)
        return brief, explicit

    def _plan(self, run: _Run, brief: Brief, explicit: Dict[str, Any]) -> Plan:
        """Resolve the plan; a field the model inferred (not the user) is dropped if unusable."""
        for _ in range(5):
            try:
                return resolve_plan(self.lib, brief)
            except UnknownForm:
                if "form" in explicit or not brief.form:
                    raise
                run.warn(f"体裁「{brief.form}」无法识别，改由意境推定。")
                brief.form, brief.variant = "", ""
            except UnknownMood:
                if "mood" in explicit or not brief.mood:
                    raise
                run.warn(f"意境「{brief.mood}」无法识别，改由题材推定。")
                brief.mood = ""
            except RhymeError:
                if "rhyme" not in explicit and brief.rhyme:
                    run.warn(f"韵部「{brief.rhyme}」不可用，改为自动选韵。")
                    brief.rhyme = ""
                elif "qishi" not in explicit and brief.qishi:
                    brief.qishi = ""
                else:
                    raise
        return resolve_plan(self.lib, brief)

    # ── conceive ─────────────────────────────────────────────────────
    def _base_task(self, request: CompositionRequest, plan: Plan) -> Dict[str, Any]:
        spec = plan.form
        words = [w.word for w in plan.palette] or list(plan.mood.palette)
        return {"form": spec.id, "family": spec.family, "variant": plan.variant or "",
                "qishi": plan.qishi or "", "rhyme": plan.rhyme or "", "mood": _mood_key(plan),
                "mood_axes": plan.mood.axes, "constraints": plan.constraints, "palette": words,
                "palette_weights": [(w.word, w.weight) for w in plan.palette], "lang": request.lang}

    def _conceive(self, run: _Run, request: CompositionRequest, brief: Brief, plan: Plan,
                  system: List[SystemBlock]) -> List[Conception]:
        k = request.candidates or self.settings.candidates
        spec = plan.form
        default_q = plan.qishi or spec.default_qishi or QISHI[0]
        task = {**self._base_task(request, plan), "k": k, "theme": brief.theme, "seed": request.seed,
                "theme_images": self.lib.palette.theme_imagery(f"{brief.theme}{brief.scene}")[:12],
                "rhyme_options": [o["name"] for o in plan.rhyme_options],
                "qishi_pool": [default_q, _swap_qishi(default_q)] if spec.family == "jinti" else [],
                "n_lines": plan.n_lines or 8, "mood_name": plan.mood.label}
        res = run.call(LLMRequest(role="conceive", system=system,
                                  messages=[_user(P.conceive_message(plan, k, request.lang))],
                                  schema=CONCEPTIONS, task=task, label="conceive"))
        out: List[Conception] = []
        for i, raw in enumerate((res.data or {}).get("conceptions", [])[:k]):
            out.append(self._normalise_conception(plan, raw, i))
        if not out:
            raise LLMError("the conception stage returned nothing")
        return out

    def _normalise_conception(self, plan: Plan, raw: Dict[str, Any], i: int) -> Conception:
        spec = plan.form
        rhyme = str(raw.get("rhyme", "")).strip()
        if plan.rhyme:
            rhyme = plan.rhyme
        elif plan.rhyme_options:
            opt = plan.option(rhyme) or next((o for o in plan.rhyme_options
                                              if rhyme and (rhyme in o["label"] or o["name"] in rhyme)), None)
            rhyme = opt["name"] if opt else plan.rhyme_options[i % len(plan.rhyme_options)]["name"]
        else:
            rhyme = ""
        qishi = ""
        if spec.family == "jinti":
            qishi = plan.qishi or (raw.get("qishi") if raw.get("qishi") in QISHI else "") \
                or spec.default_qishi or QISHI[0]
        return Conception(id=chr(ord("A") + i), title=clean_line(raw.get("title", ""))[:12] or "无题",
                          angle=str(raw.get("angle", "")), images=[str(x) for x in raw.get("images", [])],
                          structure=[str(x) for x in raw.get("structure", [])], eye=str(raw.get("eye", "")),
                          turn=str(raw.get("turn", "")), rhyme=rhyme, qishi=str(qishi),
                          avoid=[str(x) for x in raw.get("avoid", [])])

    # ── draft and revise one candidate ───────────────────────────────
    def _task(self, request: CompositionRequest, plan: Plan, c: Conception, **extra: Any) -> Dict[str, Any]:
        task = self._base_task(request, plan)
        task.update({"qishi": c.qishi or plan.qishi or "", "conception": c.to_dict(),
                     "theme": c.title, "seed": stable_seed(request.seed, c.id)})
        task.update(extra)
        return task

    def verify(self, plan: Plan, c: Conception, title: str, lines: Sequence[str]) -> VerificationReport:
        spec = plan.form
        return self.verifier.verify(
            "\n".join(lines), spec,
            qishi=(c.qishi or plan.qishi or spec.default_qishi) if spec.family == "jinti" else None,
            rhyme=plan.rhyme or None, variant=plan.variant if spec.family == "ci" else None,
            mood=plan.mood, constraints=plan.constraints or None, palette=plan.palette)

    def _version(self, plan: Plan, c: Conception, stage: str, data: Dict[str, Any]) -> Tuple[Version, VerificationReport]:
        spec = plan.form
        raw = [str(x) for x in data.get("lines", [])]
        lines = [x.strip() for x in raw if x.strip()] if spec.family == "modern" else \
            [clean_line(x) for x in raw if clean_line(x)]
        if not lines:
            raise LLMError(f"{stage}: the answer contains no lines")
        title = clean_line(data.get("title", "")) or c.title
        report = self.verify(plan, c, title, lines)
        rd = report.to_dict()
        version = Version(stage=stage, title=title, lines=lines, text=format_poem(spec, lines, title),
                          report=rd, note=str(data.get("note", "")), changes=list(data.get("changes", [])))
        return version, report

    def _develop(self, run: _Run, request: CompositionRequest, plan: Plan, system: List[SystemBlock],
                 cand: Candidate, max_revisions: int) -> None:
        c = cand.conception
        try:
            res = run.call(LLMRequest(role="draft", system=system,
                                      messages=[_user(P.draft_message(self.lib, plan, c, request.lang))],
                                      schema=DRAFT, task=self._task(request, plan, c), label=f"draft·{c.id}"))
            best, report = self._version(plan, c, "draft", res.data)
        except TuiqiaoError as exc:
            cand.error = f"{exc.code}: {exc.message}"
            run.warn(f"候选稿 {c.id} 初稿失败：{exc.message}", candidate=c.id, code=exc.code)
            return
        cand.versions.append(best)
        run.emit({"type": "version", "candidate": c.id, "version": best.to_dict()})
        misses = 0
        for rnd in range(1, max_revisions + 1):
            if version_key(best)[:2] == (0, 0):
                break
            try:
                res = run.call(LLMRequest(
                    role="revise", system=system,
                    messages=[_user(P.revise_message(plan, c, best.title, best.lines, report.feedback(),
                                                     request.lang))],
                    schema=REVISION, label=f"revise·{c.id}#{rnd}",
                    task=self._task(request, plan, c, title=best.title, lines=best.lines, mode="revise")))
                new, new_report = self._version(plan, c, f"revise#{rnd}", res.data)
            except BudgetExceeded:
                run.warn(f"预算已用尽，候选稿 {c.id} 停止修改。", candidate=c.id)
                break
            except TuiqiaoError as exc:
                run.warn(f"候选稿 {c.id} 第{rnd}轮修改失败：{exc.message}", candidate=c.id, code=exc.code)
                break
            new.accepted = version_key(new) < version_key(best)
            cand.versions.append(new)
            run.emit({"type": "version", "candidate": c.id, "version": new.to_dict()})
            if new.accepted:
                best, report, misses = new, new_report, 0
            else:
                misses += 1
                if self.offline or misses >= 2:
                    break

    # ── critic and selection ─────────────────────────────────────────
    def _critique(self, run: _Run, request: CompositionRequest, plan: Plan, system: List[SystemBlock],
                  alive: List[Candidate]) -> None:
        entries = []
        for cand in alive:
            v = cand.best
            assert v is not None
            entries.append({"id": cand.id, "title": v.title, "text": format_poem(plan.form, v.lines),
                            "summary": v.report.get("summary", ""), "lines": v.lines,
                            "report": _light(v.report)})
        questions = [p.critic_question for p in self.lib.atlas.principles_for("critic") if p.critic_question]
        try:
            res = run.call(LLMRequest(
                role="critic", system=system,
                messages=[_user(P.critic_message(plan, entries, questions[:6], request.lang))],
                schema=CRITIQUE, task={"entries": entries}, label="critic"))
        except TuiqiaoError as exc:
            run.warn(f"评审未完成（{exc.message}），按校验分数择优。", code=exc.code)
            return
        data = res.data or {}
        by_id = {c.id: c for c in alive}
        for review in data.get("reviews", []):
            target = by_id.get(str(review.get("id", "")).strip())
            if target is None:
                continue
            scores = review.get("scores") or {}
            review["scores"] = {k: max(1, min(10, int(scores.get(k, 5)))) for k in SCORE_KEYS}
            review["mean"] = round(mean(review["scores"].values()), 3)
            target.critique = review
        ranking = [r for r in data.get("ranking", []) if r in by_id]
        for pos, cid in enumerate(ranking):
            critique = by_id[cid].critique
            if critique is not None:
                critique["rank"] = pos + 1
        run.emit({"type": "critique", "reviews": [c.critique for c in alive if c.critique],
                  "ranking": ranking})

    @staticmethod
    def score(cand: Candidate) -> float:
        v = cand.best
        if v is None:
            return float("-inf")
        critic = (cand.critique or {}).get("mean")
        critic_part = (critic / 10.0) if critic is not None else 0.5
        return W_VERIFIER * v.overall + W_CRITIC * critic_part - ERROR_PENALTY * min(v.errors, 4)

    def _select(self, alive: List[Candidate]) -> Candidate:
        for cand in alive:
            cand.score = self.score(cand)
        return min(alive, key=lambda c: (-c.score, (c.critique or {}).get("rank", 99), c.id))

    # ── polish ───────────────────────────────────────────────────────
    def _polish(self, run: _Run, request: CompositionRequest, plan: Plan, system: List[SystemBlock],
                cand: Candidate) -> None:
        review = cand.critique or {}
        best = cand.best
        if best is None or not str(review.get("suggestion", "")).strip():
            return
        c = cand.conception
        try:
            res = run.call(LLMRequest(
                role="revise", system=system, schema=REVISION, label=f"polish·{c.id}",
                messages=[_user(P.polish_message(plan, best.title, best.lines, review, request.lang))],
                task=self._task(request, plan, c, title=best.title, lines=best.lines, mode="polish")))
            new, _ = self._version(plan, c, "polish", res.data)
        except TuiqiaoError as exc:
            run.warn(f"精修未完成：{exc.message}", code=exc.code)
            return
        old_e, old_w, old_o = version_key(best)
        new_e, new_w, new_o = version_key(new)
        new.accepted = new.lines != best.lines and new_e <= old_e and new_w <= old_w and new_o <= old_o + 0.05
        cand.versions.append(new)
        run.emit({"type": "version", "candidate": c.id, "version": new.to_dict()})

    # ── result ───────────────────────────────────────────────────────
    def _result(self, run: _Run, request: CompositionRequest, brief: Brief, plan: Plan, dossier: Dossier,
                candidates: List[Candidate], chosen: Candidate, started: float) -> CompositionResult:
        v = chosen.best
        assert v is not None
        spec = plan.form
        c = chosen.conception
        opt = plan.option(c.rhyme) if c.rhyme else None
        poem = {"title": v.title, "text": format_poem(spec, v.lines, v.title), "body": format_poem(spec, v.lines),
                "lines": v.lines, "form": spec.name, "form_id": spec.id, "family": spec.family,
                "variant": plan.variant, "mood": plan.mood.label, "mood_ids": plan.mood.ids,
                "rhyme": (opt or {}).get("label", c.rhyme), "qishi": c.qishi, "note": v.note,
                "stage": v.stage, "conception": c.to_dict()}
        kb = self.lib.kb
        provenance = {
            "run_id": run.id, "engine": f"tuiqiao {__version__}", "backend": self.llm.name,
            "llm": self.llm.describe(), "usage": run.session.meter.summary(),
            "corpus": {"name": "CNPoetry-Hermes", "version": kb.version, "fingerprint": kb.fingerprint[:16],
                       "poems": len(kb.poems)},
            "evidence": [e.citation() for e in dossier.evidence],
            "mood_sources": [f"《二十四诗品》·{m.trad}" for m, _ in plan.mood.components]
            + [e.citation() for e in dossier.mood_lines],
            "principles": [p.ref for p in dossier.principles],
            "seed": request.seed, "budget_reached": run.budget_reached, "warnings": run.warnings,
            "stage_ms": {k: v for k, v in run.timings.items() if isinstance(v, float) and v < 1e7},
            "wall_ms": round((time.monotonic() - started) * 1000, 1),
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return CompositionResult(request=request.to_dict(), brief=brief.to_dict(), plan=plan.to_dict(),
                                 evidence=[e.to_dict() for e in dossier.evidence], candidates=candidates,
                                 chosen=chosen.id, poem=poem, report=v.report, provenance=provenance,
                                 declaration=DECLARATION_EN if request.lang == "en" else DECLARATION)

    def _log(self, result: CompositionResult) -> None:
        directory = self.settings.run_log_dir
        if not directory:
            return
        try:
            path = Path(directory)
            path.mkdir(parents=True, exist_ok=True)
            day = datetime.now(timezone.utc).strftime("%Y%m%d")
            with open(path / f"runs-{day}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(result.to_dict(full=True), ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass


_composers: Dict[Tuple[int, int], Composer] = {}
_composers_lock = threading.Lock()


def compose(request: Union[CompositionRequest, Dict[str, Any], str], *, llm: Optional[LLM] = None,
            on_event: Optional[EventCallback] = None) -> CompositionResult:
    """Compose one poem with the default library and backend (or the given ``llm``)."""
    lib = get_library()
    backend = llm or get_llm()
    key = (id(lib), id(backend))
    with _composers_lock:
        composer = _composers.get(key)
        if composer is None:
            composer = _composers[key] = Composer(lib, backend)
    return composer.compose(request, on_event=on_event)


__all__ = ["EXPLICIT_FIELDS", "Composer", "InvalidRequest", "compose", "version_key"]
