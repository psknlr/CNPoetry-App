"""Command-line interface: ``tuiqiao <command>`` (also ``python -m tuiqiao``).

Exit codes: 0 success · 1 the poem failed verification (``check``) ·
2 invalid request · 3 model unavailable or failed · 4 corpus unavailable.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from typing import Any, Dict, List, Optional, Sequence

from ._version import __version__
from .errors import InvalidRequest, KnowledgeBaseUnavailable, LLMError, TuiqiaoError

EXIT_FAILED, EXIT_INVALID, EXIT_LLM, EXIT_KB = 1, 2, 3, 4


def _out(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def _dump(data: Any) -> None:
    _out(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


def _read_text(value: Optional[str], file: Optional[str]) -> str:
    if file:
        with open(file, encoding="utf-8") as fh:
            return fh.read()
    if value in (None, "-"):
        return sys.stdin.read()
    return value or ""


def _split(v: Optional[str]) -> List[str]:
    return [x.strip() for x in (v or "").replace("，", ",").replace("、", ",").split(",") if x.strip()]


def _tool(name: str, args: Dict[str, Any], *, backend: Optional[str] = None) -> Dict[str, Any]:
    from .agent.tools import ToolContext, call_tool
    from .llm import get_llm
    ctx = ToolContext(llm=get_llm(backend) if name == "compose_poem" else None)
    outcome = call_tool(name, {k: v for k, v in args.items() if v not in (None, "", [])}, ctx)
    if not outcome.ok:
        err = outcome.error or {}
        raise InvalidRequest(err.get("message", "tool failed"), details=err.get("details"))
    return outcome.data or {}


# ── commands ─────────────────────────────────────────────────────────
def cmd_compose(a: argparse.Namespace) -> int:
    from .compose import Composer, CompositionRequest
    from .llm import get_llm
    req = CompositionRequest(prompt=" ".join(a.prompt), form=a.form or "", mood=a.mood or "", theme=a.theme or "",
                             rhyme=a.rhyme or "", qishi=a.qishi or "", acrostic=a.acrostic or "",
                             include=_split(a.include), avoid=_split(a.avoid), style_of=a.style_of or "",
                             candidates=a.candidates, max_revisions=a.revisions, polish=not a.no_polish,
                             lang=a.lang, budget_usd=a.budget, seed=a.seed)
    req.validate()
    composer = Composer(llm=get_llm(a.backend))

    def trace(ev: Dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "stage" and ev.get("status") == "start":
            _err(f"· {ev['stage']} …")
        elif t == "version":
            v = ev["version"]
            mark = "✓" if v.get("accepted") else "×"
            _err(f"  {mark} {ev['candidate']} {v['stage']}: {v.get('summary', '')}")
        elif t == "warning":
            _err(f"  ! {ev['message']}")
        elif t == "llm" and ev.get("kind") == "fallback":
            _err(f"  ↪ {ev.get('text', 'fallback model')}")

    result = composer.compose(req, on_event=trace if a.trace else None)
    if a.json:
        _dump(result.to_dict(full=a.full))
        return 0
    p = result.poem
    _out(p["text"])
    _out()
    _out(f"〔{p['form']}{('·' + p['variant']) if p.get('variant') else ''}｜意境 {p['mood']}"
         f"{('｜' + p['rhyme']) if p.get('rhyme') else ''}{('｜' + p['qishi']) if p.get('qishi') else ''}〕")
    _out(f"校验：{result.report['summary']}")
    if p.get("note"):
        _out(f"说明：{p['note']}")
    if a.verbose:
        for c in result.candidates:
            best = c.best
            _out(f"  候选 {c.id}{'（入选）' if c.id == result.chosen else ''}：score {c.score:.3f}　"
                 f"{best.report.get('summary', '') if best else c.error}")
            if c.critique:
                _out(f"    评：{c.critique.get('comment', '')}")
        _out("参照：" + "；".join(result.provenance["evidence"][:4]))
        usage = result.provenance["usage"]["total"]
        _out(f"用量：{usage.get('calls', 0)} 次调用，约 ${usage.get('cost_usd', 0):.4f}，"
             f"{result.provenance['wall_ms'] / 1000:.1f} s，后端 {result.provenance['backend']}")
    _out()
    _out(result.declaration)
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    from .agent.tools import guess_form
    from .retrieval.library import get_library
    from .verify import Verifier
    text = _read_text(a.text, a.file)
    lib = get_library()
    form = a.form or guess_form(text)
    constraints = {k: v for k, v in (("acrostic", a.acrostic), ("include", _split(a.include)),
                                     ("avoid", _split(a.avoid))) if v}
    from .agent.tools import ToolContext, _known_poem, _lines
    known = _known_poem(ToolContext(lib=lib), _lines(text))
    report = Verifier(lib).verify(text, form, qishi=a.qishi, rhyme=a.rhyme, variant=a.variant, mood=a.mood,
                                  constraints=constraints or None, allow_quotes=a.allow_quotes or known is not None)
    if a.json:
        _dump(report.to_dict())
        return 0 if report.ok else EXIT_FAILED
    if not a.form:
        _err(f"（未指定体裁，按{report.form['name']}检查；可用 --form 指定）")
    if known is not None and known["sources"]:
        src = known["sources"][0]
        _err(f"（此诗见于语料：{src.get('author', '')}《{src.get('title', '')}》，相同诗句按引用处理）")
    for i, ln in enumerate(report.lines):
        marks = {iss.pos for iss in report.issues if iss.line == i and iss.pos is not None
                 and iss.severity == "error"}
        pattern = lib.tones.pattern(ln)
        flag = "".join("^" if j in marks else " " for j in range(len(ln)))
        _out(f"{i + 1:>2}  {ln}　{pattern}")
        if marks:
            _out(f"    {''.join('＾' if c == '^' else '　' for c in flag)}")
    _out(report.feedback(max_items=a.max_issues))
    return 0 if report.ok else EXIT_FAILED


def cmd_moods(a: argparse.Namespace) -> int:
    data = _tool("describe_mood", {"mood": " ".join(a.mood)})
    if a.json:
        _dump(data)
        return 0
    if "moods" in data:
        for m in data["moods"]:
            _out(f"{m['name']}  {m['id']:<10} {m['en']:<24} {m['gist']}")
        _out()
        _out(data.get("note", ""))
        return 0
    _out(f"意境：{data['label']}{'（推断）' if data.get('inferred') else ''}")
    for d in data["details"]:
        _out(f"\n【{d['name']}·{d['trad']}】{d['gist']}")
        _out(f"  原文：{d['source_text']}")
        _out(f"  解读：{d['reading']}")
    _out(f"\n倾向：{'；'.join(data.get('axis_summary', [])) or '均衡'}　立场：{data.get('stance', '')}")
    _out(f"意象：{'、'.join(data.get('palette', [])[:16])}")
    _out(f"用字：{'、'.join(data.get('diction', [])[:12])}")
    _out(f"技法：{'；'.join(data.get('craft', []))}")
    _out(f"避免：{'；'.join(data.get('avoid', []))}")
    for line in data.get("verified_lines", [])[:4]:
        _out(f"  例：{line}")
    return 0


def cmd_analyze(a: argparse.Namespace) -> int:
    data = _tool("analyze_mood", {"text": _read_text(a.text, a.file), "target_mood": a.target})
    if a.json:
        _dump(data)
        return 0
    an = data["analysis"]
    for axis, v in an.get("axes", {}).items():
        if v.get("hits"):
            ev = v.get("evidence", {})
            _out(f"{axis}  {v['value']:+.2f}  （{'、'.join(ev.get('neg', []) + ev.get('pos', []))}）")
    top = an.get("moods") or an.get("ranking") or []
    if top:
        _out("最接近：" + "、".join(f"{m.get('name', m.get('id'))} {m.get('score', 0):.2f}" for m in top[:5]))
    if data.get("adherence"):
        ad = data["adherence"]
        _out(f"目标 {data['target']}：{ad['verdict']}（{ad['score']:.2f}）")
        for issue in ad.get("issues", []):
            _out(f"  - {issue['message']}")
    return 0


def cmd_simple(name: str, render) -> Any:
    def run(a: argparse.Namespace) -> int:
        args = render.args(a)
        data = _tool(name, args)
        if a.json:
            _dump(data)
        else:
            render.text(data)
        return 0
    return run


class _Search:
    @staticmethod
    def args(a):
        return {"query": " ".join(a.query), "author": a.author, "dynasty": a.dynasty, "genre": a.genre, "k": a.k}

    @staticmethod
    def text(d):
        for r in d["results"]:
            _out(f"{r['citation']}　{r.get('quote', '')}")


class _Poem:
    @staticmethod
    def args(a):
        return {"ref": " ".join(a.ref)}

    @staticmethod
    def text(d):
        if d["status"] == "found":
            _out(d["citation"])
            for ln in d["lines"]:
                _out(f"  {ln}")
        elif d["status"] == "ambiguous":
            _out("有多首同名作品：")
            for c in d["candidates"]:
                _out(f"  {c['citation']}")
        else:
            _out("没有找到。")


class _Exemplars:
    @staticmethod
    def args(a):
        return {"mood": a.mood, "theme": a.theme, "form": a.form, "author": a.author, "k": a.k}

    @staticmethod
    def text(d):
        for e in d["exemplars"]:
            _out(f"{e['citation']}\n  {'，'.join(e['excerpt'])}")
        for x in d.get("verified_mood_lines", []):
            _out(f"例句：{x}")


class _Tones:
    @staticmethod
    def args(a):
        return {"text": " ".join(a.text)}

    @staticmethod
    def text(d):
        for ln in d["lines"]:
            _out(f"{ln['text']}　{ln['pattern']}")
        for c in d["chars"]:
            if c.get("dictionary") not in ("平", "仄"):
                _out(f"  {c['char']}：{c.get('effective') or '？'}（{c.get('dictionary', '')}，"
                     f"{c.get('confidence', '')}）")


class _Rhyme:
    @staticmethod
    def args(a):
        return {"query": " ".join(a.query), "k": a.k}

    @staticmethod
    def text(d):
        if "rhyme" in d:
            r = d["rhyme"]
            _out(f"{r['label']}（{r['width']}韵，声情{r['shengqing']}，词林{'、'.join(r['cilin'])}）")
            _out("".join(r["members"]))
        elif "section" in d:
            _out(f"词林正韵{d['section']}（{d['shengqing'].get('rhymes', '')}，{d['shengqing'].get('quality', '')}）")
            for t, chars in d["members"].items():
                _out(f"  {t}：{''.join(chars)}")
        else:
            for c in d["chars"]:
                _out(f"{c['char']}（{c['tone']}）平水韵：{'、'.join(c['pingshui']) or '—'}；词林正韵：{'、'.join(c['cilin']) or '—'}")


class _Form:
    @staticmethod
    def args(a):
        return {"form": " ".join(a.form), "qishi": a.qishi, "variant": a.variant}

    @staticmethod
    def text(d):
        if "catalogue" in d:
            for fam, names in d["catalogue"].items():
                _out(f"{fam}：{' '.join(names)}")
            return
        _out(d["card"])
        if d.get("variants"):
            _out("格体：" + "、".join(d["variants"]))


class _Poet:
    @staticmethod
    def args(a):
        return {"name": a.name}

    @staticmethod
    def text(d):
        if d.get("status") != "found":
            _out(f"未找到（{d.get('status')}）：{'、'.join(d.get('candidates', []))}")
            return
        _out(f"{d.get('author')}（{d.get('dynasty', '')}），{d.get('n_poems')} 首")
        _out("体裁：" + "、".join(f"{f} {n}" for f, n in d.get("forms", [])[:6]))
        _out("意象：" + "、".join(d.get("imagery", [])[:12]))
        if d.get("distinctive"):
            _out("特征字：" + "".join(x[0] if isinstance(x, (list, tuple)) else str(x) for x in d["distinctive"][:20]))


def cmd_ask(a: argparse.Namespace) -> int:
    from .agent import PoetAgent
    from .llm import get_llm
    agent = PoetAgent(llm=get_llm(a.backend))
    reply = agent.ask(" ".join(a.message), on_event=_agent_trace if a.trace else None)
    if a.json:
        _dump(reply.to_dict())
    else:
        _out(reply.text)
    return 0


def _agent_trace(ev: Dict[str, Any]) -> None:
    if ev.get("type") == "tool_call":
        _err(f"  → {ev['name']} {json.dumps(ev.get('input'), ensure_ascii=False)[:160]}")
    elif ev.get("type") == "tool_result":
        _err(f"  ← {ev['name']}: {ev.get('summary', '')}")


def cmd_chat(a: argparse.Namespace) -> int:
    from .agent import PoetAgent
    from .llm import get_llm
    agent = PoetAgent(llm=get_llm(a.backend))
    history: Optional[List[Dict[str, Any]]] = None
    _out(f"推敲 Tuiqiao {__version__}（{agent.llm.name}）— 输入 /reset 重新开始，/quit 退出。")
    while True:
        try:
            line = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            _out()
            return 0
        if not line:
            continue
        if line in ("/quit", "/exit"):
            return 0
        if line == "/reset":
            history = None
            _out("（已重新开始）")
            continue
        try:
            reply = agent.ask(line, history, on_event=_agent_trace)
        except TuiqiaoError as exc:
            _err(f"出错：{exc.message}")
            continue
        history = reply.messages
        _out(f"推敲> {reply.text}\n")


def cmd_serve(a: argparse.Namespace) -> int:
    from .server.http import serve
    serve(a.host, a.port, backend=a.backend, verbose=a.verbose)
    return 0


def cmd_mcp(a: argparse.Namespace) -> int:
    if a.backend:
        os.environ["TUIQIAO_LLM_BACKEND"] = a.backend
        from .config import set_settings
        set_settings(None)
    from .server.mcp import main
    return main()


def cmd_bench(a: argparse.Namespace) -> int:
    from .config import get_settings
    from .eval.bench import run_bench
    from .eval.suites import load_suite
    suite = load_suite(a.suite)
    backend = (a.backend or get_settings().resolve_backend()).lower()
    if backend == "auto":
        backend = get_settings().resolve_backend()
    if suite["kind"] == "compose" and backend != "local" and not a.yes:
        n = len(suite["cases"][:a.limit] if a.limit is not None else suite["cases"])
        _err(f"`{a.suite}` would run {n} compositions on the {backend} backend (about {6 * n}+ model "
             f"calls{', plus one judge call each' if a.judge else ''}), which costs money. "
             "Re-run with --yes to proceed, --budget to cap each composition, or --backend local.")
        return EXIT_INVALID
    return run_bench(suite=a.suite, backend=a.backend, out=a.out, limit=a.limit, seed=a.seed,
                     echo=_err if a.json else _out, as_json=a.json, judge=a.judge, budget_usd=a.budget)


def cmd_doctor(a: argparse.Namespace) -> int:
    from .config import get_settings
    s = get_settings()
    rows: List[tuple] = [("tuiqiao", __version__), ("python", platform.python_version())]
    try:
        import anthropic
        rows.append(("anthropic SDK", anthropic.__version__))
    except ImportError:
        rows.append(("anthropic SDK", "not installed (pip install 'cnpoetry-tuiqiao[claude]')"))
    creds = [k for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") if os.environ.get(k)]
    rows.append(("credentials", ", ".join(f"{k} set" for k in creds) or "none in environment"))
    rows.append(("backend", f"{s.backend} → {s.resolve_backend()}"))
    rows.append(("model", s.default_model))
    rows.append(("fallbacks", s.fallbacks))
    rows.append(("cache dir", str(s.cache_dir)))
    ok = True
    try:
        from .retrieval.library import get_library
        kb = get_library().kb
        rows.append(("corpus", f"{kb.root} — {'ready' if kb.ready else 'NOT BUILT'}"))
        if kb.ready:
            rows.append(("poems", str(len(kb.poems))))
        ok = kb.ready
    except TuiqiaoError as exc:
        rows.append(("corpus", f"unavailable: {exc.message}"))
        ok = False
    if a.json:
        _dump(dict(rows))
    else:
        width = max(len(k) for k, _ in rows)
        for k, v in rows:
            _out(f"{k:<{width}}  {v}")
    return 0 if ok else EXIT_KB


def cmd_bootstrap(a: argparse.Namespace) -> int:
    from .retrieval.library import get_library
    lib = get_library()
    if not lib.kb.ready:
        code = lib.kb.build(echo=_out)
        if code != 0:
            _err(f"the CNPoetry-Hermes pipeline failed (exit {code}); see the output above")
            return EXIT_KB
    lib.kb.require_ready()
    timings = lib.warm(echo=_out)
    _out(f"ready: {', '.join(f'{k} {v:.1f}s' for k, v in timings.items())}")
    return 0


# ── parser ───────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tuiqiao", description="推敲 Tuiqiao — compose and verify Chinese poetry")
    p.add_argument("--version", action="version", version=f"tuiqiao {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, help_: str, fn, json_flag: bool = True) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(fn=fn)
        if json_flag:
            sp.add_argument("--json", action="store_true", help="machine-readable output")
        return sp

    def backend(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--backend", choices=["auto", "claude", "local"], default=None,
                        help="model backend (default: TUIQIAO_LLM_BACKEND or auto)")

    sp = add("compose", "compose a poem", cmd_compose)
    sp.add_argument("prompt", nargs="+", help="the request, e.g. 写一首秋夜怀友的七绝，要空灵一些")
    sp.add_argument("--form", help="五绝 七绝 五律 七律 五古 七古 对联 现代诗 or a ci tune")
    sp.add_argument("--mood", help="e.g. 空灵, 苍凉而雄浑, melancholy")
    sp.add_argument("--theme")
    sp.add_argument("--rhyme", help="平水韵 rhyme, e.g. 阳")
    sp.add_argument("--qishi", choices=["平起入韵", "平起不入韵", "仄起入韵", "仄起不入韵"])
    sp.add_argument("--acrostic", help="藏头 characters")
    sp.add_argument("--include", help="comma-separated words to include")
    sp.add_argument("--avoid", help="comma-separated words to avoid")
    sp.add_argument("--style-of", help="a poet to learn from, e.g. 王维")
    sp.add_argument("-n", "--candidates", type=int, help="conceptions to draft (1–8)")
    sp.add_argument("--revisions", type=int, help="revision rounds per candidate (0–5)")
    sp.add_argument("--no-polish", action="store_true", help="skip the final polish")
    sp.add_argument("--lang", choices=["zh", "en"], default="zh", help="language of explanations")
    sp.add_argument("--budget", type=float, help="estimated cost ceiling in USD")
    sp.add_argument("--seed", type=int, default=0, help="seed for the offline engine")
    sp.add_argument("--trace", action="store_true", help="show the stages on stderr")
    sp.add_argument("-v", "--verbose", action="store_true", help="show candidates, sources and usage")
    sp.add_argument("--full", action="store_true", help="with --json: include candidates and evidence")
    backend(sp)

    sp = add("check", "verify a poem's form, tones, rhyme and originality", cmd_check)
    sp.add_argument("text", nargs="?", help="the poem (or - / nothing for stdin)")
    sp.add_argument("-f", "--file")
    sp.add_argument("--form")
    sp.add_argument("--qishi")
    sp.add_argument("--rhyme")
    sp.add_argument("--variant")
    sp.add_argument("--mood")
    sp.add_argument("--acrostic")
    sp.add_argument("--include")
    sp.add_argument("--avoid")
    sp.add_argument("--allow-quotes", action="store_true", help="report corpus lines as quotation")
    sp.add_argument("--max-issues", type=int, default=20)

    sp = add("moods", "list the moods, or describe one", cmd_moods)
    sp.add_argument("mood", nargs="*")

    sp = add("analyze", "read the mood of a text", cmd_analyze)
    sp.add_argument("text", nargs="?")
    sp.add_argument("-f", "--file")
    sp.add_argument("--target", help="mood to check adherence to")

    sp = add("search", "search the corpus", cmd_simple("search_poems", _Search))
    sp.add_argument("query", nargs="+")
    sp.add_argument("--author")
    sp.add_argument("--dynasty")
    sp.add_argument("--genre")
    sp.add_argument("-k", type=int, default=8)

    sp = add("poem", "show a corpus poem by id or title", cmd_simple("get_poem", _Poem))
    sp.add_argument("ref", nargs="+")

    sp = add("exemplars", "exemplars for a mood / theme / form", cmd_simple("find_exemplars", _Exemplars))
    sp.add_argument("--mood")
    sp.add_argument("--theme")
    sp.add_argument("--form")
    sp.add_argument("--author")
    sp.add_argument("-k", type=int, default=5)

    sp = add("tones", "平仄 of characters or lines", cmd_simple("tone_lookup", _Tones))
    sp.add_argument("text", nargs="+")

    sp = add("rhyme", "rhyme groups and members", cmd_simple("rhyme_lookup", _Rhyme))
    sp.add_argument("query", nargs="+")
    sp.add_argument("-k", type=int, default=60)

    sp = add("form", "a form's rules and templates (no name: catalogue)", cmd_simple("form_info", _Form))
    sp.add_argument("form", nargs="*")
    sp.add_argument("--qishi")
    sp.add_argument("--variant")

    sp = add("poet", "a poet's style profile", cmd_simple("poet_style", _Poet))
    sp.add_argument("name")

    sp = add("ask", "ask the poetry agent one question", cmd_ask)
    sp.add_argument("message", nargs="+")
    sp.add_argument("--trace", action="store_true", help="show tool calls on stderr")
    backend(sp)

    sp = add("chat", "talk with the poetry agent", cmd_chat, json_flag=False)
    backend(sp)

    sp = add("serve", "run the HTTP API and studio", cmd_serve, json_flag=False)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("-v", "--verbose", action="store_true")
    backend(sp)

    sp = add("mcp", "run the MCP server on stdio", cmd_mcp, json_flag=False)
    backend(sp)

    sp = add("bench", "run the evaluation suite", cmd_bench)
    sp.add_argument("--suite", default="core", help="suite name or path to a JSON suite")
    sp.add_argument("--limit", type=int, help="run only the first N cases")
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--out", help="write the full report (JSON) here")
    sp.add_argument("--judge", action="store_true",
                    help="add a blind model judge of each poem's atmosphere (model backends only)")
    sp.add_argument("--budget", type=float, help="spending cap per composition, in US dollars")
    sp.add_argument("--yes", action="store_true", help="confirm a run that calls a paid model")
    backend(sp)

    add("doctor", "check the installation", cmd_doctor)
    add("bootstrap", "build the derived indexes (first run)", cmd_bootstrap, json_flag=False)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    a = parser.parse_args(argv)
    try:
        return int(a.fn(a) or 0)
    except KnowledgeBaseUnavailable as exc:
        _err(f"corpus unavailable: {exc.message}")
        return EXIT_KB
    except LLMError as exc:
        _err(f"model error [{exc.code}]: {exc.message}")
        return EXIT_LLM
    except TuiqiaoError as exc:
        _err(f"[{exc.code}] {exc.message}")
        if exc.details:
            _err(json.dumps(exc.details, ensure_ascii=False, default=str)[:600])
        return EXIT_INVALID
    except (OSError, ValueError) as exc:
        _err(str(exc))
        return EXIT_INVALID
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
