"""The tool registry: one definition per capability, shared by every front-end.

The same :class:`Tool` objects are exposed to Claude in the agent loop (as
strict client tools), to MCP clients (``tools/list`` / ``tools/call``) and to
the HTTP API (``POST /api/tools/{name}``).  Each tool validates its input
against its own JSON schema before running, whoever the caller is, and
returns plain JSON-serialisable data.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..errors import InvalidRequest, TuiqiaoError, UnknownMood
from ..llm.schema import object_schema, validate
from ..llm.types import ToolSpec
from ..retrieval.library import Library, get_library

Handler = Callable[["ToolContext", Dict[str, Any]], Dict[str, Any]]

_CJK = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134F]")


@dataclass
class Tool:
    name: str
    title: str
    description: str
    input_schema: Dict[str, Any]
    handler: Handler
    #: Read-only tools touch nothing but the corpus; compose_poem may call a model.
    read_only: bool = True

    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.name, description=self.description, input_schema=self.input_schema)

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description,
                "input_schema": self.input_schema, "read_only": self.read_only}


@dataclass
class ToolContext:
    """What a tool may use.  ``llm`` and ``on_event`` matter only to compose_poem.

    ``detail`` adds fields meant for renderers rather than for a model's context, such as the
    per-character tone grid of verify_poem; the HTTP API sets it, the agent and MCP do not.
    """

    lib: Library = field(default_factory=get_library)
    llm: Any = None
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None
    budget_usd: Optional[float] = None
    detail: bool = False
    _verifier: Any = None
    _composer: Any = None
    _hints: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def verifier(self):
        with self._lock:
            if self._verifier is None:
                from ..verify import Verifier
                self._verifier = Verifier(self.lib)
            return self._verifier

    @property
    def hints(self):
        with self._lock:
            if self._hints is None:
                from ..verify import SubstitutionHints
                self._hints = SubstitutionHints(self.lib)
            return self._hints

    @property
    def composer(self):
        with self._lock:
            if self._composer is None:
                from ..compose import Composer
                self._composer = Composer(self.lib, self.llm)
            return self._composer


@dataclass
class ToolOutcome:
    ok: bool
    data: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        # ``ok`` reports the call; verdicts inside the data are named ``passed`` / ``original``.
        return {**(self.data or {}), "ok": True} if self.ok else {"ok": False, "error": self.error}


# ── helpers ──────────────────────────────────────────────────────────
def _s(description: str, **extra: Any) -> Dict[str, Any]:
    return {"type": "string", "description": description, **extra}


def _int(description: str, lo: int, hi: int) -> Dict[str, Any]:
    return {"type": "integer", "description": f"{description} ({lo}–{hi})", "minimum": lo, "maximum": hi}


def _strs(description: str) -> Dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def _lines(text: str) -> List[str]:
    from ..compose.format import body_lines
    from ..verify.verifier import split_title
    return body_lines(split_title(text)[1])


def guess_form(text: str) -> str:
    """A form for an unlabelled poem from its shape: 绝/律 by length, 对联, 古风, else 现代诗."""
    lines = _lines(text)
    lengths = {len(x) for x in lines}
    if len(lengths) == 1 and lengths <= {5, 7}:
        m = lengths.pop()
        if len(lines) == 4:
            return "五绝" if m == 5 else "七绝"
        if len(lines) == 8:
            return "五律" if m == 5 else "七律"
        if len(lines) % 2 == 0 and len(lines) >= 6:
            return "五古" if m == 5 else "七古"
    if len(lines) == 2 and len(lines[0]) == len(lines[1]):
        return "对联"
    return "现代诗"


def _poem_brief(p: Any, kb: Any) -> Dict[str, Any]:
    who = f"{p.dynasty}·{p.author}" if p.dynasty else p.author
    return {"poem_id": p.poem_id, "title": p.title, "author": p.author, "dynasty": p.dynasty,
            "genre": p.genre, "cipai": p.cipai, "citation": f"{who}《{p.title}》〔{p.poem_id}〕"}


def _mood(ctx: ToolContext, mood: str):
    """Resolve a mood; free descriptions are read by the analyzer only when they are Chinese."""
    return ctx.lib.atlas.resolve(mood, ctx.lib.analyzer if _CJK.search(mood) else None)


# ── handlers ─────────────────────────────────────────────────────────
def _compose(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    from ..compose import CompositionRequest
    fields = ("prompt", "theme", "form", "mood", "rhyme", "qishi", "acrostic", "style_of", "lang")
    text: Dict[str, Any] = {k: str(a[k]) for k in fields if a.get(k)}
    req = CompositionRequest(**text, include=list(a.get("include") or []), avoid=list(a.get("avoid") or []),
                             candidates=a.get("candidates"), budget_usd=ctx.budget_usd)
    result = ctx.composer.compose(req, on_event=ctx.on_event)
    poem = result.poem
    return {
        "poem": {k: poem[k] for k in ("title", "text", "form", "variant", "mood", "rhyme", "qishi", "note")},
        "verification": {"passed": result.report["ok"], "summary": result.report["summary"],
                         "scores": result.report["scores"]},
        "candidates": [{"id": c.id, "title": c.best.title if c.best else "", "score": round(c.score, 3),
                        "summary": c.best.report.get("summary", "") if c.best else c.error,
                        "critique": (c.critique or {}).get("comment", ""), "chosen": c.id == result.chosen}
                       for c in result.candidates],
        "evidence": result.provenance["evidence"][:6],
        "run_id": result.provenance["run_id"],
        "declaration": result.declaration,
    }


def _verify(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    text = a["text"]
    form = (a.get("form") or "").strip() or guess_form(text)
    constraints = {k: a[k] for k in ("acrostic", "include", "avoid") if a.get(k)}
    known = _known_poem(ctx, _lines(text))
    report = ctx.verifier.verify(text, form, qishi=a.get("qishi") or None, rhyme=a.get("rhyme") or None,
                                 variant=a.get("variant") or None, mood=a.get("mood") or None,
                                 constraints=constraints or None,
                                 allow_quotes=bool(a.get("allow_quotes")) or known is not None)
    issues = [{"where": i.where, "severity": i.severity, "code": i.code, "message": i.message,
               **({"suggestions": i.suggestions[:8]} if i.suggestions else {}),
               **({"words": i.evidence["words"][:6]} if i.evidence.get("words") else {})}
              for i in report.issues if i.severity != "info"][:24]
    out: Dict[str, Any] = {"passed": report.ok, "summary": report.summary(), "form": report.form,
                           "form_guessed": not (a.get("form") or "").strip(), "lines": report.lines,
                           "meta": {k: v for k, v in report.meta.items() if k in ("qishi", "variant", "rhyme",
                                                                                 "layout", "family")},
                           "scores": {k: round(v, 3) for k, v in report.scores.items()},
                           "issues": issues, "feedback": report.feedback()}
    if known is not None:
        out["known_poem"] = known
    if report.originality:
        out["originality"] = {k: report.originality.get(k) for k in ("ok", "max_run", "novelty")}
    if report.mood:
        out["mood"] = {k: report.mood.get(k) for k in ("score", "verdict", "detected")}
    if ctx.detail:
        full = report.to_dict()
        out["grid"], out["counts"] = full["grid"], full["counts"]
    return out


def _known_poem(ctx: ToolContext, lines: List[str]) -> Optional[Dict[str, Any]]:
    """The corpus poem a text reproduces (most of its lines verbatim), if any."""
    if not lines:
        return None
    orig, kb = ctx.lib.originality, ctx.lib.kb
    hits = [ln for ln in (kb.t2s(x) for x in lines) if orig.is_corpus_clause(ln)]
    if len(hits) < max(1, round(0.6 * len(lines))):
        return None
    sources = [x.to_dict() for x in orig.sources(hits[0], limit=3)]
    return {"sources": sources,
            "note": "This text reproduces a poem in the corpus: its prosody is checked as written and "
                    "shared lines are reported as quotation, not as copying."}


def _suggest(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    line = "".join(_CJK.findall(a["line"]))
    pos = int(a["position"]) - 1
    if not 0 <= pos < len(line):
        raise InvalidRequest(f"position must be between 1 and {len(line)}")
    tone = a.get("tone") or None
    if tone not in (None, "平", "仄"):
        raise InvalidRequest("tone must be 平 or 仄")
    exclude = set("".join(_CJK.findall(a.get("context", "")))) | set(line)
    chars = ctx.hints.chars(line, pos, tone, exclude=exclude, k=int(a.get("k") or 10))
    tones = ctx.lib.tones
    return {"line": line, "position": pos + 1, "current": line[pos], "tone": tone or "any",
            "candidates": [{"char": c, "tone": tones.info(c).effective, "line": line[:pos] + c + line[pos + 1:]}
                           for c in chars]}


def _search(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    kb = ctx.lib.kb
    hits = kb.search(a["query"], top_k=int(a.get("k") or 8), author=a.get("author") or None,
                     dynasty=a.get("dynasty") or None, genre=a.get("genre") or None)
    out = []
    for h in hits:
        who = f"{h.get('dynasty')}·{h.get('author')}" if h.get("dynasty") else h.get("author", "")
        out.append({"poem_id": h.get("poem_id"), "title": h.get("title"), "author": h.get("author"),
                    "dynasty": h.get("dynasty"), "genre": h.get("genre"), "quote": h.get("quote"),
                    "citation": f"{who}《{h.get('title')}》〔{h.get('poem_id')}〕"})
    return {"query": a["query"], "results": out}


def _get_poem(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    kb = ctx.lib.kb
    ref = a["ref"].strip()
    poem = kb.poem(ref)
    m = re.match(r"^([^\s《》]{1,6}?)\s*[《\s]\s*([^》]+?)》?$", ref)
    if poem is None and m:            # 「李白 静夜思」 / 「李白《静夜思》」
        author, title = m.group(1), kb.t2s(m.group(2))
        for hit in kb.search(title, top_k=8, author=author):
            if kb.t2s(str(hit.get("title", ""))) == title:
                poem = kb.poem(str(hit.get("poem_id")))
                break
    if poem is None:
        r = kb.resolve(ref)
        if r.get("status") == "unique":
            poem = r.get("poem") or r.get("selected")
        elif r.get("status") == "ambiguous":
            cands = [c for c in r.get("candidates", []) if hasattr(c, "poem_id")]
            return {"status": "ambiguous", "candidates": [_poem_brief(c, kb) for c in cands[:10]]}
    if poem is None or not hasattr(poem, "poem_id"):
        return {"status": "not_found", "ref": ref}
    return {"status": "found", **_poem_brief(poem, kb), "lines": list(poem.lines),
            "text_simplified": kb.t2s(poem.text), "tags": list(poem.tags)[:12]}


def _exemplars(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    lib = ctx.lib
    spec = _mood(ctx, a["mood"]) if a.get("mood") else None
    form = lib.forms.get(a["form"]) if a.get("form") else None
    if spec is None and not a.get("theme") and not a.get("author"):
        raise InvalidRequest("give at least a mood, a theme or an author")
    ev = lib.retriever.retrieve(query=a.get("theme", ""), spec=spec, form=form, author=a.get("author", ""),
                                k=int(a.get("k") or 5))
    out: Dict[str, Any] = {"exemplars": [{"citation": e.citation(), "excerpt": e.excerpt, "genre": e.genre,
                                          "score": round(e.score, 3)} for e in ev]}
    if spec is not None:
        out["mood"] = spec.label
        out["verified_mood_lines"] = [x.citation() for m, _ in spec.components
                                      for x in lib.atlas.exemplars(m.id)[:3]]
    return out


def _describe_mood(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    atlas = ctx.lib.atlas
    if not (a.get("mood") or "").strip():
        return {"moods": [m.to_dict(brief=True) for m in atlas.all()],
                "note": "二十四诗品 (司空图). Blends such as 苍凉, 空灵, 婉约, 豪放 and English names also resolve."}
    spec = _mood(ctx, a["mood"])
    out = spec.to_dict()
    out["details"] = [{"id": m.id, "name": m.name, "trad": m.trad, "gist": m.gist, "reading": m.reading,
                       "source_text": m.source_text, "beauty": m.beauty, "stance": m.stance}
                      for m, _ in spec.components]
    out["verified_lines"] = [x.citation() for m, _ in spec.components for x in atlas.exemplars(m.id)[:3]]
    return out


def _analyze(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    analyzer = ctx.lib.analyzer
    text = a["text"]
    if not _CJK.search(text):
        raise InvalidRequest("the text contains no Chinese characters")
    out: Dict[str, Any] = {"analysis": analyzer.analyze(text).to_dict()}
    if a.get("target_mood"):
        spec = _mood(ctx, a["target_mood"])
        out["target"] = spec.label
        out["adherence"] = analyzer.adherence(text, spec).to_dict()
    return out


def _tones(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    tones = ctx.lib.tones
    lines = _lines(a["text"]) or ["".join(_CJK.findall(a["text"]))]
    if not any(lines):
        raise InvalidRequest("the text contains no Chinese characters")
    chars = list(dict.fromkeys("".join(lines)))[:60]
    return {"lines": [{"text": ln, "pattern": tones.pattern(ln)} for ln in lines[:20]],
            "chars": [tones.info(c).to_dict() for c in chars]}


def _rhyme(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    lib = ctx.lib
    rb = lib.rhymes
    q = lib.kb.t2s(a["query"].strip())
    k = int(a.get("k") or 40)
    section = re.fullmatch(r"第[一二三四五六七八九十]{1,3}部", q)
    if section:
        meta = rb.shengqing(q) or {}
        return {"standard": "词林正韵", "section": q, "shengqing": meta,
                "members": {t: ctx.hints.section_members(q, t, k=k) for t in ("平", "仄")}}
    r = rb.get(q)
    if r is not None:
        d = r.to_dict(max_members=k)
        d["neighbours"] = rb.neighbours(r.name)
        return {"standard": "平水韵", "rhyme": d}
    chars = [c for c in q if _CJK.match(c)][:12]
    if not chars:
        raise InvalidRequest("give a rhyme name (东, 下平七阳, 第七部) or Chinese characters")
    return {"chars": [{"char": c, "pingshui": [x.label for x in rb.rhymes_of(c)],
                       "cilin": sorted(rb.cilin_sections_of(c)), "tone": lib.tones.info(c).effective}
                      for c in chars]}


def _form_info(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    forms = ctx.lib.forms
    if not (a.get("form") or "").strip():
        return {"catalogue": forms.catalogue()}
    spec = forms.get(a["form"] if not a.get("variant") else f"{a['form']}（{a['variant']}）")
    out = spec.to_dict()
    out["card"] = forms.card(spec, a.get("qishi") or None)
    if spec.family == "jinti":
        out["templates"] = forms.templates(spec)
    return out


def _poet(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    prof = ctx.lib.poets.profile(a["name"])
    if prof is None:
        r = ctx.lib.kb.resolve_author(a["name"])
        return {"status": r.get("status", "not_found"), "candidates": [str(c) for c in r.get("candidates", [])][:10]}
    return {"status": "found", **prof}


def _originality(ctx: ToolContext, a: Dict[str, Any]) -> Dict[str, Any]:
    lines = _lines(a["text"])
    if not lines:
        raise InvalidRequest("the text contains no Chinese characters")
    rep = ctx.lib.originality.check(lines).to_dict()
    rep["overlaps"] = rep.get("overlaps", [])[:12]
    return {"original": rep.pop("ok"), **rep}


# ── the registry ─────────────────────────────────────────────────────
_FORM = _s("Form: 五绝 七绝 五律 七律 五古 七古 对联 现代诗, or a ci tune name such as 浣溪沙 念奴娇")

TOOLS: Dict[str, Tool] = {t.name: t for t in [
    Tool("compose_poem", "Compose a poem",
         "Write a new poem with Tuiqiao's full 推敲 loop: retrieve exemplars and the mood's "
         "二十四诗品 description, draft several conceptions, verify every draft character by "
         "character (平仄, rhyme, form, originality), revise the faults, critique the candidates with "
         "《人间词话》 questions and return the best one with its verification summary. Use this for any "
         "request to write, compose or fill in (填词) a poem; pass the user's words as `prompt` and set "
         "the other fields only when the user stated them. Takes 10 s – 2 min.",
         object_schema({
             "prompt": _s("The request in the user's own words, e.g. 写一首秋夜怀友的七绝，要空灵一些"),
             "form": _FORM, "mood": _s("Mood or atmosphere, e.g. 空灵, 苍凉而雄浑, melancholy"),
             "theme": _s("Subject, e.g. 秋夜怀友"), "rhyme": _s("平水韵 rhyme, e.g. 阳 or 下平七阳"),
             "qishi": _s("近体起式", enum=["平起入韵", "平起不入韵", "仄起入韵", "仄起不入韵"]),
             "acrostic": _s("藏头 characters, one per line"),
             "include": _strs("Words the poem must contain"), "avoid": _strs("Words the poem must not contain"),
             "style_of": _s("A poet whose manner to learn from, e.g. 王维"),
             "candidates": _int("How many conceptions to draft", 1, 4),
             "lang": _s("Language of explanations", enum=["zh", "en"]),
         }, required=["prompt"]), _compose, read_only=False),
    Tool("verify_poem", "Verify a poem",
         "Check a poem against its form: 平仄 position by position (with 拗救), rhyme under 平水韵 "
         "or 词林正韵, line and character counts, repeated characters, copying from the 26,720-poem "
         "corpus, optional 藏头/required/forbidden words and, if `mood` is given, mood adherence. "
         "Returns every issue with its position and replacement suggestions that already fit the tone "
         "and context. If `form` is omitted it is guessed from the shape (4×7 → 七绝 …).",
         object_schema({
             "text": _s("The poem, lines separated by punctuation or newlines; an optional first line 《题》"),
             "form": _FORM, "qishi": _s("近体起式 to check against; detected when omitted"),
             "rhyme": _s("Required 平水韵 rhyme, if any"), "variant": _s("Variant label of a ci tune"),
             "mood": _s("Target mood to check adherence against"), "acrostic": _s("Required 藏头 characters"),
             "include": _strs("Words that must appear"), "avoid": _strs("Words that must not appear"),
             "allow_quotes": {"type": "boolean",
                              "description": "Report lines shared with the corpus as quotation rather than "
                                             "copying (automatic when the text is a known corpus poem)"},
         }, required=["text"]), _verify),
    Tool("suggest_characters", "Suggest replacement characters",
         "Characters that could replace the one at `position` (1-based) of `line`: of the required "
         "tone, attested next to their neighbours in the corpus, not already used in the poem.",
         object_schema({
             "line": _s("The line, e.g. 明月松间照"), "position": _int("1-based position", 1, 40),
             "tone": _s("Required tone", enum=["平", "仄"]),
             "context": _s("The whole poem, so characters it already uses are excluded"),
             "k": _int("How many candidates", 1, 30),
         }, required=["line", "position"]), _suggest),
    Tool("search_poems", "Search the corpus",
         "Search the CNPoetry-Hermes corpus (26,720 classical poems, 诗经 to 近代) by words, imagery or "
         "theme, optionally filtered by author, dynasty or genre. Returns titles, authors, a matching "
         "line and a citation with the poem id.",
         object_schema({
             "query": _s("Words to search, e.g. 秋夜 月 怀人"), "author": _s("Author filter, e.g. 杜甫"),
             "dynasty": _s("Dynasty filter, e.g. 唐 宋"), "genre": _s("Genre filter, e.g. 七律 词"),
             "k": _int("How many results", 1, 20),
         }, required=["query"]), _search),
    Tool("get_poem", "Get a poem",
         "Full text and metadata of one corpus poem, by poem id (CNP_…) or by title, optionally "
         "with the author (e.g. 李白 静夜思). Ambiguous titles return the candidates to choose from.",
         object_schema({"ref": _s("Poem id, title, or author plus title")}, required=["ref"]), _get_poem),
    Tool("find_exemplars", "Find exemplars",
         "Exemplar poems for a mood, theme and form: ranked by mood agreement and relevance with "
         "diversity, plus lines verified to embody each 二十四诗品 mood. Use before explaining or "
         "imitating a manner.",
         object_schema({
             "mood": _s("Mood, e.g. 雄浑, 冲淡, 空灵"), "theme": _s("Theme words, e.g. 边塞 秋"),
             "form": _FORM, "author": _s("Restrict to one poet"), "k": _int("How many exemplars", 1, 10),
         }, required=[]), _exemplars),
    Tool("describe_mood", "Describe a mood",
         "The mood atlas: for a mood name, blend or description (雄浑, 苍凉而空灵, desolate) the "
         "resolved 二十四诗品 components with 司空图's original text, a modern reading, tonal axes, "
         "imagery palette, diction, craft advice, clichés to avoid and verified exemplar lines. "
         "Without a mood, lists all twenty-four.",
         object_schema({"mood": _s("Mood name, blend or description; empty to list all")}, required=[]),
         _describe_mood),
    Tool("analyze_mood", "Analyze a text's mood",
         "Read the atmosphere of a text: tonal axes (冷暖, 晦明, 静动, 细阔 …) with the words that "
         "carry them, imagery, emotions, the closest 二十四诗品 moods and, if `target_mood` is given, "
         "how well the text holds that mood and what conflicts with it.",
         object_schema({"text": _s("Poem or passage"), "target_mood": _s("Mood to check adherence to")},
                       required=["text"]), _analyze),
    Tool("tone_lookup", "Look up tones",
         "平仄 of each character (with its readings in 《广韵》/平水韵, and how the corpus actually "
         "uses multi-reading characters such as 看 and 望) and the tone pattern of each line.",
         object_schema({"text": _s("Characters, a line or a poem")}, required=["text"]), _tones),
    Tool("rhyme_lookup", "Look up rhymes",
         "Rhyme groups: given a 平水韵 rhyme (东, 下平七阳) its members and neighbours; given a 词林正韵 "
         "section (第七部) its 平 and 仄 members; given characters, the rhymes and sections they belong to.",
         object_schema({"query": _s("Rhyme name, 词林 section or characters"),
                        "k": _int("Maximum members to list", 5, 120)}, required=["query"]), _rhyme),
    Tool("form_info", "Describe a form",
         "Rules and templates of a form: the four 近体 tone templates with rhyme positions, or a ci "
         "tune's clause-by-clause pattern (○平 ●仄 ⊙中, rhyme marks) and its variants. Without a "
         "form, lists the catalogue (including all ci tunes).",
         object_schema({"form": _FORM, "qishi": _s("近体起式 for the card"),
                        "variant": _s("Variant label of a ci tune")}, required=[]), _form_info),
    Tool("poet_style", "Profile a poet",
         "Style profile of a poet in the corpus: number of poems, preferred genres, characteristic "
         "characters and imagery compared with the corpus.",
         object_schema({"name": _s("Poet, e.g. 王维 李清照")}, required=["name"]), _poet),
    Tool("check_originality", "Check originality",
         "Find runs of five or more characters a text shares with the corpus (copied phrasing), "
         "with their sources.",
         object_schema({"text": _s("Poem or lines")}, required=["text"]), _originality),
]}


def tool_specs(names: Optional[List[str]] = None) -> List[ToolSpec]:
    return [TOOLS[n].spec() for n in (names or list(TOOLS))]


def call_tool(name: str, args: Any, ctx: ToolContext) -> ToolOutcome:
    """Validate and run one tool; every failure becomes an error outcome, never an exception."""
    tool = TOOLS.get(name)
    if tool is None:
        return ToolOutcome(False, error={"code": "UNKNOWN_TOOL", "message": f"no tool named {name!r}",
                                         "details": {"tools": sorted(TOOLS)}})
    if not isinstance(args, dict):
        return ToolOutcome(False, error={"code": "INVALID_REQUEST", "message": "arguments must be an object"})
    problems = validate(args, tool.input_schema)
    if problems:
        return ToolOutcome(False, error={"code": "INVALID_REQUEST", "message": "invalid arguments",
                                         "details": {"problems": problems}})
    try:
        return ToolOutcome(True, data=tool.handler(ctx, args))
    except UnknownMood as exc:
        return ToolOutcome(False, error=exc.to_dict())
    except TuiqiaoError as exc:
        return ToolOutcome(False, error=exc.to_dict())
    except Exception as exc:  # a tool bug must not kill the conversation
        return ToolOutcome(False, error={"code": "TOOL_FAILED", "message": f"{type(exc).__name__}: {exc}"})


__all__ = ["TOOLS", "Tool", "ToolContext", "ToolOutcome", "call_tool", "guess_form", "tool_specs"]
