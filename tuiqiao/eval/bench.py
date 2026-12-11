"""The evaluation bench behind ``tuiqiao bench``.

Composition suites run every case through the full loop and score the final
poem from the poem itself, not from what the pipeline claims about it:

* **validity**: the verifier's verdict (no errors) and its overall score;
* **constraints**: form, target mood, acrostic, required and forbidden words,
  rhyme group, each checked on the final text;
* **atmosphere**: the analyzer's adherence to the target and the rank of the
  target among the 24 moods.  The loop optimises against the same analyzer,
  so read these as a consistency check.  The independent measure is the
  optional blind judge (``--judge``): a separate model call that sees only the
  poem and must pick its atmosphere from four options (chance: 25%);
* **originality**: the verifier's score for verbatim overlap with the corpus;
* **diversity** across the suite: distinct character bigrams, and lines that
  recur in more than one poem (template collapse shows up here);
* **cost**: wall time, model calls and US dollars per case.

Component suites measure parts in isolation:

* ``analyzer``: does the analyzer recognise the atmosphere of the atlas's own
  verified exemplar lines?  In-sample (the palettes were written with these
  canonical lines in mind), so this is an upper bound; chance is 1/24.
* ``retrieval``: what mood-only exemplar retrieval returns for each mood:
  verified seeds found, share of 元曲, of curated anthologies, author variety.
"""
from __future__ import annotations

import json
import math
import random
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from .._version import __version__
from ..errors import TuiqiaoError
from ..llm import LLMRequest, SystemBlock, get_llm
from ..llm.base import LLMSession
from ..retrieval.library import Library, get_library
from .suites import load_suite

Echo = Callable[[str], None]


# ── per-case scoring ─────────────────────────────────────────────────
def _cjk(text: str) -> str:
    return "".join(ch for ch in text if "㐀" <= ch <= "鿿" or "\U00020000" <= ch <= "\U0003134f")


def check_constraints(lib: Library, expect: Dict[str, Any], poem: Dict[str, Any]) -> Dict[str, bool]:
    """Each expectation of a case, checked on the final poem (``None`` = not asked)."""
    t2s = lib.kb.t2s
    body = t2s(poem.get("body") or poem.get("text") or "")
    lines = [t2s(ln) for ln in poem.get("lines") or []]
    out: Dict[str, bool] = {}
    if expect.get("form"):
        out["form"] = lib.forms.get(str(expect["form"])).id == poem.get("form_id")
    if expect.get("mood"):
        out["mood"] = expect["mood"] in (poem.get("mood_ids") or [])
    if expect.get("acrostic"):
        heads = "".join(_cjk(ln)[:1] for ln in lines)
        out["acrostic"] = heads.startswith(t2s(str(expect["acrostic"])))
    if expect.get("include"):
        out["include"] = all(t2s(w) in body for w in expect["include"])
    if expect.get("avoid"):
        out["avoid"] = not any(t2s(w) in body for w in expect["avoid"])
    if expect.get("rhyme"):
        out["rhyme"] = t2s(str(expect["rhyme"])) in t2s(str(poem.get("rhyme") or ""))
    return out


def mood_reading(lib: Library, text: str, mood_id: str) -> Dict[str, Any]:
    """Analyzer adherence to ``mood_id`` and the target's rank among all moods."""
    spec = lib.atlas.resolve(mood_id)
    ranking = [m.id for m, _, _ in lib.analyzer.rank_moods(text, top_k=24)]
    rank = ranking.index(mood_id) + 1 if mood_id in ranking else len(ranking) + 1
    return {"adherence": round(lib.analyzer.adherence(text, spec).score, 4), "rank": rank,
            "read_as": ranking[:3]}


JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "choice": {"type": "string", "enum": ["A", "B", "C", "D"]},
        "reason": {"type": "string", "description": "一两句，引诗中字句为据"},
    },
    "required": ["choice", "reason"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "你是古典诗词的评审。你只看到一首诗和四种意境（出自司空图《二十四诗品》）的简述，"
    "不知道作者想写哪一种。请依据诗中的意象、用字与声情，选出这首诗最接近的一种意境，"
    "并用一两句话说明依据。只评意境，不评格律与工拙。"
)


def judge_mood(session: LLMSession, lib: Library, text: str, target: str, rng: random.Random) -> Dict[str, Any]:
    """Blind four-way forced choice: can a separate reader tell the intended atmosphere?"""
    others = [m.id for m in lib.atlas.all() if m.id != target]
    options = [*rng.sample(others, 3), target]
    rng.shuffle(options)
    letters = "ABCD"
    menu = "\n".join(f"{letters[i]}. {lib.atlas.get(mid).name}——{lib.atlas.get(mid).gist}"
                     for i, mid in enumerate(options))
    req = LLMRequest(role="judge", system=[SystemBlock(JUDGE_SYSTEM, cache=True)],
                     messages=[{"role": "user", "content": f"【诗】\n{text}\n\n【意境选项】\n{menu}"}],
                     schema=JUDGE_SCHEMA, label="judge")
    result = session.complete(req)
    data = result.data if isinstance(result.data, dict) else {}
    choice = str(data.get("choice", ""))
    picked = options[letters.index(choice)] if choice in letters else ""
    return {"correct": picked == target, "picked": picked, "options": options,
            "reason": str(data.get("reason", ""))[:200]}


def score_case(lib: Library, case: Dict[str, Any], result: Any) -> Dict[str, Any]:
    poem, report, prov = result.poem, result.report, result.provenance
    expect = case.get("expect") or {}
    checks = check_constraints(lib, expect, poem)
    target = expect.get("mood") or (poem.get("mood_ids") or [None])[0]
    row: Dict[str, Any] = {
        "id": case["id"], "ok": bool(report.get("ok")), "form": poem.get("form_id"),
        "mood": target, "overall": report.get("scores", {}).get("overall"),
        "originality": report.get("scores", {}).get("originality"),
        "errors": report.get("counts", {}).get("error", 0),
        "warnings": report.get("counts", {}).get("warning", 0),
        "checks": checks, "constraints_ok": all(checks.values()) if checks else True,
        "stage": poem.get("stage"), "lines": poem.get("lines") or [], "text": poem.get("text", ""),
        "wall_ms": prov.get("wall_ms"),
        "calls": prov.get("usage", {}).get("total", {}).get("calls", 0),
        "cost_usd": prov.get("usage", {}).get("total", {}).get("cost_usd", 0.0),
        "budget_reached": bool(prov.get("budget_reached")),
    }
    if target:
        row.update(mood_reading(lib, poem.get("body") or poem.get("text", ""), target))
    return row


# ── suite-level metrics ──────────────────────────────────────────────
def diversity(poems: Sequence[Sequence[str]]) -> Dict[str, Any]:
    """distinct-2 over all lines, and the share of lines that occur in more than one poem."""
    grams: List[str] = []
    owners: Dict[str, set] = {}
    for i, lines in enumerate(poems):
        for ln in lines:
            s = _cjk(ln)
            grams.extend(s[j:j + 2] for j in range(len(s) - 1))
            if s:
                owners.setdefault(s, set()).add(i)
    n_lines = sum(1 for lines in poems for ln in lines if _cjk(ln))
    shared = sum(1 for lines in poems for ln in lines if len(owners.get(_cjk(ln), ())) > 1)
    return {"distinct_2": round(len(set(grams)) / len(grams), 4) if grams else None,
            "shared_lines": round(shared / n_lines, 4) if n_lines else None}


def _mean(xs: Sequence[float]) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return round(statistics.fmean(xs), 4) if xs else None


def _pct(xs: Sequence[float], q: float) -> Optional[float]:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))
    return round(xs[k], 1)


def aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    done = [r for r in rows if "error" not in r]
    per_check: Dict[str, List[bool]] = {}
    for r in done:
        for k, v in r["checks"].items():
            per_check.setdefault(k, []).append(v)
    ranked = [r for r in done if "rank" in r]
    judged = [r for r in done if "judge" in r]
    out: Dict[str, Any] = {
        "cases": len(rows), "completed": len(done), "failed": len(rows) - len(done),
        "valid_rate": _mean([float(r["ok"]) for r in done]),
        "constraint_rate": _mean([float(r["constraints_ok"]) for r in done]),
        "checks": {k: round(sum(v) / len(v), 4) for k, v in sorted(per_check.items())},
        "mean_overall": _mean([r["overall"] for r in done]),
        "mean_originality": _mean([r["originality"] for r in done]),
        "mean_adherence": _mean([r["adherence"] for r in ranked]),
        "mood_top1": _mean([float(r["rank"] == 1) for r in ranked]),
        "mood_top3": _mean([float(r["rank"] <= 3) for r in ranked]),
        "errors_per_poem": _mean([r["errors"] for r in done]),
        "warnings_per_poem": _mean([r["warnings"] for r in done]),
        "latency_ms": {"mean": _mean([r["wall_ms"] for r in done]),
                       "p50": _pct([r["wall_ms"] for r in done], 0.5),
                       "p95": _pct([r["wall_ms"] for r in done], 0.95)},
        "model_calls": sum(r["calls"] for r in done),
        "cost_usd": round(sum(r["cost_usd"] for r in done), 4),
        "budget_reached": sum(r["budget_reached"] for r in done),
        **diversity([r["lines"] for r in done]),
    }
    if judged:
        out["judge_accuracy"] = _mean([float(r["judge"]["correct"]) for r in judged])
        out["judge_cases"] = len(judged)
    by_family: Dict[str, List[Dict[str, Any]]] = {}
    for r in done:
        fam = str(r.get("form") or "?").split("·")[0]
        fam = "词" if fam == "词" else fam
        by_family.setdefault(fam, []).append(r)
    out["by_form"] = {k: {"n": len(v), "valid_rate": _mean([float(r["ok"]) for r in v]),
                          "mean_overall": _mean([r["overall"] for r in v])}
                      for k, v in sorted(by_family.items())}
    return out


# ── suites ───────────────────────────────────────────────────────────
def run_compose_suite(suite: Dict[str, Any], *, lib: Library, llm: Any, seed: int, echo: Echo,
                      judge: bool = False, budget_usd: Optional[float] = None) -> Dict[str, Any]:
    from ..compose import Composer
    composer = Composer(lib=lib, llm=llm)
    judge_session = LLMSession(llm) if judge else None
    rng = random.Random(seed)
    rows: List[Dict[str, Any]] = []
    echo(f"{'case':<28} {'form':<12} ok  overall adher rank cons   ms      $")
    for case in suite["cases"]:
        req = dict(case.get("fields") or {})
        if case.get("prompt"):
            req["prompt"] = case["prompt"]
        req.setdefault("seed", seed)
        if budget_usd is not None:
            req["budget_usd"] = budget_usd
        try:
            result = composer.compose(req)
            row = score_case(lib, case, result)
            if judge_session is not None and row.get("mood"):
                row["judge"] = judge_mood(judge_session, lib, row["text"], row["mood"], rng)
        except TuiqiaoError as exc:
            rows.append({"id": case["id"], "error": f"[{exc.code}] {exc.message}"})
            echo(f"{case['id']:<28} FAILED [{exc.code}] {exc.message}")
            continue
        rows.append(row)
        echo(_format_row(row))
    summary = aggregate(rows)
    if judge_session is not None:
        summary["judge_cost_usd"] = round(judge_session.meter.total.cost_usd, 4)
    return {"summary": summary, "cases": rows}


def _format_row(r: Dict[str, Any]) -> str:
    cons = "ok" if r["constraints_ok"] else ",".join(k for k, v in r["checks"].items() if not v)
    adher = f"{r['adherence']:.2f}" if "adherence" in r else "  - "
    rank = f"{r['rank']:>4}" if "rank" in r else "   -"
    judge = ""
    if "judge" in r:
        judge = "  judge:" + ("✓" if r["judge"]["correct"] else f"✗({r['judge']['picked']})")
    return (f"{r['id']:<28} {str(r['form'])[:12]:<12} {'✓' if r['ok'] else '✗':<3} "
            f"{(r['overall'] or 0):.3f}   {adher} {rank} {cons:<5} {r['wall_ms'] or 0:6.0f} "
            f"{r['cost_usd']:6.3f}{judge}")


def run_analyzer_suite(lib: Library, echo: Echo) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    confusion: Counter = Counter()
    for m in lib.atlas.all():
        for ex in lib.atlas.exemplars(m.id):
            ranking = [mm.id for mm, _, _ in lib.analyzer.rank_moods(ex.text, top_k=24)]
            rank = ranking.index(m.id) + 1 if m.id in ranking else 25
            rows.append({"mood": m.id, "text": ex.text, "citation": ex.citation(), "rank": rank,
                         "read_as": ranking[:3]})
            if rank != 1:
                confusion[(m.id, ranking[0])] += 1
    per_mood: Dict[str, Dict[str, Any]] = {}
    for m in lib.atlas.all():
        mine = [r for r in rows if r["mood"] == m.id]
        if mine:
            per_mood[m.id] = {"name": m.name, "n": len(mine),
                              "top3": round(sum(r["rank"] <= 3 for r in mine) / len(mine), 3)}
    n = len(rows) or 1
    summary = {
        "exemplars": len(rows),
        "top1": round(sum(r["rank"] == 1 for r in rows) / n, 4),
        "top3": round(sum(r["rank"] <= 3 for r in rows) / n, 4),
        "mrr": round(sum(1 / r["rank"] for r in rows) / n, 4),
        "chance_top1": round(1 / 24, 4), "chance_top3": round(3 / 24, 4),
        "most_confused": [{"target": a, "read_as": b, "count": c} for (a, b), c in confusion.most_common(8)],
        "per_mood": per_mood,
        "note": "in-sample: the atlas palettes were written with these canonical lines in mind",
    }
    echo(f"analyzer on {summary['exemplars']} verified exemplar lines: top-1 {summary['top1']:.1%}, "
         f"top-3 {summary['top3']:.1%}, MRR {summary['mrr']:.3f} (chance {summary['chance_top1']:.1%} / "
         f"{summary['chance_top3']:.1%})")
    weakest = sorted(per_mood.items(), key=lambda kv: kv[1]["top3"])[:5]
    echo("weakest moods (top-3): " + "，".join(f"{v['name']} {v['top3']:.0%}" for _, v in weakest))
    return {"summary": summary, "cases": rows}


def run_retrieval_suite(lib: Library, echo: Echo, k: int = 6) -> Dict[str, Any]:
    from ..retrieval.exemplars import CANON
    rows: List[Dict[str, Any]] = []
    for m in lib.atlas.all():
        spec = lib.atlas.resolve(m.id)
        seeds = {ex.poem_id for ex in lib.atlas.exemplars(m.id)}
        hits = lib.retriever.retrieve(spec=spec, k=k)
        authors = {lib.kb.t2s(e.author) for e in hits}
        rows.append({
            "mood": m.id, "name": m.name,
            "results": [e.citation() for e in hits],
            "seed_found": any(e.poem_id in seeds for e in hits),
            "qu_share": round(sum(e.genre == "曲" for e in hits) / max(1, len(hits)), 3),
            "canon_share": round(sum(e.poem_id.startswith(CANON) for e in hits) / max(1, len(hits)), 3),
            "author_variety": round(len(authors) / max(1, len(hits)), 3),
            "mean_fit": round(statistics.fmean(lib.mood_index.score(e.poem_id, spec) for e in hits), 4)
            if hits else None,
        })
        echo(f"{m.name}  " + "；".join(c.split("〔")[0] for c in rows[-1]["results"][:4]))
    summary = {
        "moods": len(rows), "k": k,
        "seed_found_rate": _mean([float(r["seed_found"]) for r in rows]),
        "mean_qu_share": _mean([r["qu_share"] for r in rows]),
        "mean_canon_share": _mean([r["canon_share"] for r in rows]),
        "mean_author_variety": _mean([r["author_variety"] for r in rows]),
        "mean_fit": _mean([r["mean_fit"] for r in rows]),
    }
    return {"summary": summary, "cases": rows}


# ── entry point ──────────────────────────────────────────────────────
def run_bench(suite: str = "core", backend: Optional[str] = None, out: Optional[str] = None,
              limit: Optional[int] = None, seed: int = 0, echo: Echo = print, as_json: bool = False,
              judge: bool = False, budget_usd: Optional[float] = None) -> int:
    """Run a suite; print a summary (or the full JSON report); return an exit code."""
    spec = load_suite(suite)
    if limit is not None:
        spec["cases"] = spec["cases"][:max(0, limit)]
    lib = get_library()
    started = time.perf_counter()
    report: Dict[str, Any] = {"suite": spec["name"], "kind": spec["kind"], "tuiqiao": __version__,
                              "corpus": {"version": lib.kb.version, "poems": len(lib.kb.poems)},
                              "seed": seed, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if spec["kind"] == "analyzer":
        report.update(run_analyzer_suite(lib, echo))
    elif spec["kind"] == "retrieval":
        report.update(run_retrieval_suite(lib, echo))
    else:
        llm = get_llm(backend)
        if judge and llm.name == "local":
            echo("note: --judge needs a model backend; skipped with the offline engine")
            judge = False
        report["backend"] = llm.describe()
        report.update(run_compose_suite(spec, lib=lib, llm=llm, seed=seed, echo=echo, judge=judge,
                                        budget_usd=budget_usd))
        _print_summary(report["summary"], echo)
    report["wall_s"] = round(time.perf_counter() - started, 2)
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        echo(f"report written to {path}")
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    failed = report.get("summary", {}).get("failed", 0)
    return 1 if failed else 0


def _print_summary(s: Dict[str, Any], echo: Echo) -> None:
    def pct(x: Optional[float]) -> str:
        return "—" if x is None else f"{x:.1%}"
    echo("")
    echo(f"cases {s['completed']}/{s['cases']}  valid {pct(s['valid_rate'])}  "
         f"constraints {pct(s['constraint_rate'])}  overall {s['mean_overall']}")
    if s["checks"]:
        echo("  checks: " + "  ".join(f"{k} {pct(v)}" for k, v in s["checks"].items()))
    echo(f"  atmosphere: adherence {s['mean_adherence']}  target in analyzer top-3 {pct(s['mood_top3'])}"
         f" (top-1 {pct(s['mood_top1'])})")
    if "judge_accuracy" in s:
        echo(f"  blind judge: {pct(s['judge_accuracy'])} of {s['judge_cases']} (chance 25%)")
    echo(f"  originality {s['mean_originality']}  distinct-2 {s['distinct_2']}  "
         f"shared lines {pct(s['shared_lines'])}")
    lat = s["latency_ms"]
    echo(f"  latency p50 {lat['p50']} ms, p95 {lat['p95']} ms;  model calls {s['model_calls']};  "
         f"cost ${s['cost_usd']:.4f}" + (f" (+ judge ${s['judge_cost_usd']:.4f})" if "judge_cost_usd" in s else ""))
