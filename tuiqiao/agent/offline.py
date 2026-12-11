"""Offline policy for the agent role: a deterministic intent router.

Without a language model the agent still works for the common requests: it
reads the last user message, picks one tool by rule (compose, verify, explain
a mood, look up tones, rhymes or a form, search the corpus), and once the tool
has answered, renders the result as a reply.  A short elliptical follow-up
(「那「思」呢？」) asks the previous lookup again about a new subject.  It is
deliberately simple and transparent; with Claude the same loop is driven by
the model.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..errors import UnknownMood
from ..llm.local import register_local_handler
from ..llm.types import LLMRequest, OfflineAnswer
from ..retrieval.library import get_library

_CJK = "一-鿿㐀-䶿"
_CLAUSES = re.compile(r"[" + _CJK + r"]{3,}")

_VERIFY = re.compile(r"检查|校验|检验|看看|看一下|平仄对|合律|合不合|格律|对不对|有没有问题|挑错|check|verify|scan", re.I)
_EXPLAIN = re.compile(r"什么是|何谓|何为|解释|介绍|讲讲|说说|是什么|含义|describe|explain|what is", re.I)
_RHYME = re.compile(r"押什么韵|什么韵|韵部|哪个韵|哪一韵|韵字|同韵|rhyme", re.I)
_TONE = re.compile(r"平仄|平声|仄声|几声|声调|[读念]平|[读念]仄|平还是仄|仄还是平|是平是仄|\btones?\b", re.I)
_TONE_WORDS = (r"平仄|平声|仄声|几声|声调|[读念]?平还是仄|[读念]?仄还是平|是平是仄|[读念][平仄]|在?诗[中里]|"
               r"的|是|什么|怎么|tones?")
_FORM = re.compile(r"词谱|格律是|怎么填|格式|规则|平仄谱|pattern|template", re.I)
_SEARCH = re.compile(r"找|搜|查|有哪些|search|find", re.I)
_EXEMPLAR = re.compile(r"范例|例子|例诗|名篇|代表作|exemplar|example", re.I)
_STYLE = re.compile(r"风格|诗风|特点|style", re.I)
_WRITE = re.compile(r"写|作|填|赋|来一首|创作|compose|write", re.I)


def _last_user(messages: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
    """(text, tool_results) of the last user turn."""
    for m in reversed(messages):
        if m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, str):
            return content, []
        if not isinstance(content, list):
            return "", []
        texts = [b.get("text", "") for b in content if b.get("type") == "text"]
        results = [b for b in content if b.get("type") == "tool_result"]
        return "\n".join(texts), results
    return "", []


def _calls_by_id(messages: List[Dict[str, Any]]) -> Dict[str, str]:
    out = {}
    for m in messages:
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            for b in m["content"]:
                if b.get("type") == "tool_use":
                    out[b["id"]] = b["name"]
    return out


_VERSE = re.compile(r"(?:[" + _CJK + r"]{3,}[，。、；！？,.;!?\s]+)+[" + _CJK + r"]{3,}[，。、；！？,.;!?]?")
_LEAD_IN = re.compile(r"这首|这阕|这阙|这副|如下|以下|帮|请|一下")
#: "写一首…", "填一阕…": a request, never a line of verse.
_REQUEST = re.compile(r"(?:写|作|填|赋|来|创作|拟)(?:一|两|二|三|几)?[首阕阙副篇组]")


def _poem_block(text: str) -> str:
    """The longest run of two or more punctuated verse clauses in a message, minus any lead-in."""
    runs = sorted((m.group(0) for m in _VERSE.finditer(text)), key=len, reverse=True)
    if not runs:
        return ""
    clauses = re.split(r"(?<=[，。、；！？,.;!?\s])", runs[0].strip())
    while clauses and (_LEAD_IN.search(clauses[0]) or _VERIFY.search(clauses[0]) or _REQUEST.search(clauses[0])):
        clauses.pop(0)
    block = "".join(clauses).strip()
    return block if len(_CLAUSES.findall(block)) >= 2 else ""


def _quoted_or_plain(text: str, strip: str) -> str:
    """Characters a question is about: quoted ones if any, else what is left after ``strip``."""
    quoted = re.findall(r"[“「『\"']([" + _CJK + r"]{1,12})[”」』\"']", text)
    if quoted:
        return "".join(quoted)
    rest = re.sub(strip, "", text, flags=re.I)
    rest = re.sub(r"(?<=[" + _CJK + r"])字(?=$|[的是有])", "", rest)      # 「看字的平仄」 → 看
    return "".join(re.findall(r"[" + _CJK + r"]", rest))


def _find_mood(text: str) -> Optional[str]:
    lib = get_library()
    try:
        spec = lib.atlas.resolve(text)
    except UnknownMood:
        return None
    return "、".join(spec.matched) or None


def _find_form(text: str, loose: bool = False) -> str:
    from ..compose.offline import find_form
    return find_form(get_library(), text, loose=loose)[0]


def choose(text: str) -> Tuple[str, Dict[str, Any]]:
    """The tool and arguments for a user message."""
    poem = _poem_block(text)
    if poem and _REQUEST.search(poem) and not _VERIFY.search(text):
        poem = ""
    form = _find_form(text)
    if poem and (_VERIFY.search(text) or not _WRITE.search(text.replace(poem, ""))):
        args: Dict[str, Any] = {"text": poem}
        if form:
            args["form"] = form
        return "verify_poem", args
    if _RHYME.search(text):
        chars = _quoted_or_plain(text, r"押什么韵|什么韵|韵部|哪个韵|哪一韵|韵字|同韵|属于|的|是|有哪些|rhyme")
        return "rhyme_lookup", {"query": chars[:12] or text[:12]}
    if _FORM.search(text):
        loose = form or _find_form(text, loose=True)
        if loose:
            return "form_info", {"form": loose}
    if _TONE.search(text) and not _WRITE.search(text):
        chars = _quoted_or_plain(text, _TONE_WORDS)
        if chars:
            return "tone_lookup", {"text": chars[:40]}
    mood = _find_mood(text)
    if _EXPLAIN.search(text) and mood:
        return "describe_mood", {"mood": mood}
    if _EXEMPLAR.search(text):
        args = {"k": 5}
        if mood:
            args["mood"] = mood
        if form:
            args["form"] = form
        theme = re.sub(r"范例|例子|例诗|名篇|代表作|找|给我|几首|一些|的|有哪些|exemplars?|examples?", "",
                       text, flags=re.I)
        theme = "".join(re.findall(r"[" + _CJK + r"]", theme))[:8]
        if theme and not mood:
            args["theme"] = theme
        if len(args) > 1:
            return "find_exemplars", args
    if _STYLE.search(text) and not _WRITE.search(text):
        rest = re.sub(r"风格|诗风|词风|特点|特色|介绍|说说|谈谈|请|一下|的|是|有|什么|怎样|如何|哪些|吗|呢|style",
                      "", text, flags=re.I)
        rest = "".join(re.findall(r"[" + _CJK + r"]", rest))
        kb = get_library().kb
        for n in (4, 3, 2):                 # the longest leading run that names one poet
            if len(rest) >= n and kb.resolve_author(rest[:n]).get("status") == "unique":
                return "poet_style", {"name": rest[:n]}
    if re.match(r"\s*(?:请|帮我|给我)?(?:找|搜|查)", text) or (_SEARCH.search(text) and not _WRITE.search(text)):
        q = re.sub(r"找|搜索|搜|查|一下|有哪些|关于|一些|几首|写|描写|的|诗|search|find|poems?", " ", text, flags=re.I)
        q = " ".join(re.findall(r"[" + _CJK + r"]{1,8}", q))
        if q:
            return "search_poems", {"query": q, "k": 5}
    return "compose_poem", {"prompt": text.strip()[:500]}


# ── follow-ups: 「那「思」呢？」 ─────────────────────────────────────────
_ELLIPSIS = re.compile(r"^\s*(?:那么?|还有|换成)|(?:呢|又如何|又怎样|怎么样)\s*[？?。！!]*\s*$")
_ELLIPSIS_WORDS = r"那么|那|还有|换成|呢|又如何|又怎样|怎么样"
_INTENTS = (_VERIFY, _EXPLAIN, _RHYME, _TONE, _FORM, _SEARCH, _EXEMPLAR, _STYLE, _WRITE)
#: Lookups whose one subject a follow-up can replace, and the argument that holds it.
_SUBJECT_ARG = {"tone_lookup": "text", "rhyme_lookup": "query", "describe_mood": "mood",
                "poet_style": "name", "form_info": "form", "search_poems": "query"}


def _previous_call(messages: List[Dict[str, Any]]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The last tool call made before the current user turn."""
    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    for m in reversed(messages[:users[-1]] if users else messages):
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            calls = [b for b in m["content"] if b.get("type") == "tool_use"]
            if calls:
                return calls[-1]["name"], dict(calls[-1].get("input") or {})
    return None


def follow_up(text: str, messages: List[Dict[str, Any]]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The previous lookup asked again about a new subject, if ``text`` is a bare follow-up.

    「那「思」呢？」 after a tone question means 「「思」读平还是仄？」, not 「写一首诗」.  Only short
    messages with an elliptical marker and no intent of their own qualify.
    """
    if len(text.strip()) > 16 or not _ELLIPSIS.search(text) or any(p.search(text) for p in _INTENTS):
        return None
    previous = _previous_call(messages)
    if previous is None or previous[0] not in _SUBJECT_ARG:
        return None
    subject = _quoted_or_plain(text, _ELLIPSIS_WORDS)
    if not subject:
        return None
    name, args = previous
    kept = {k: v for k, v in args.items() if k == "k"}
    return name, {**kept, _SUBJECT_ARG[name]: subject[:40]}


# ── rendering a reply from tool results ──────────────────────────────
def _render(name: str, data: Dict[str, Any]) -> str:
    if not data.get("ok", True):
        err = data.get("error") or {}
        return f"抱歉，{name} 未能完成：{err.get('message', '未知错误')}"
    if name == "compose_poem":
        p, v = data["poem"], data["verification"]
        rows = [p["text"], "", f"校验：{v['summary']}"]
        if p.get("note"):
            rows.append(f"说明：{p['note']}")
        if data.get("evidence"):
            rows.append("参照：" + "；".join(data["evidence"][:3]))
        rows += ["", data.get("declaration", "")]
        return "\n".join(rows).strip()
    if name == "verify_poem":
        rows = [f"校验结论：{data['summary']}"]
        if data.get("form_guessed"):
            rows.append(f"（未指明体裁，按{data['form']['name']}检查）")
        if data.get("known_poem"):
            src = data["known_poem"]["sources"][:1]
            if src:
                rows.append(f"此诗见于语料：{src[0].get('author', '')}《{src[0].get('title', '')}》。")
        issues = [i for i in data.get("issues", []) if i["severity"] == "error"][:8] or data.get("issues", [])[:5]
        for i in issues:
            tail = f"（可换：{'、'.join(i['suggestions'][:5])}）" if i.get("suggestions") else ""
            rows.append(f"- {i['message']}{tail}")
        return "\n".join(rows)
    if name == "describe_mood":
        if "moods" in data:
            return "二十四诗品：" + "、".join(m["name"] for m in data["moods"])
        rows = [f"意境：{data['label']}"]
        for d in data.get("details", []):
            rows += [f"【{d['name']}】{d['gist']}", f"司空图原文：{d['source_text']}", f"解读：{d['reading']}"]
        if data.get("palette"):
            rows.append("常用意象：" + "、".join(data["palette"][:12]))
        if data.get("verified_lines"):
            rows.append("例句：" + "；".join(data["verified_lines"][:3]))
        return "\n".join(rows)
    if name == "rhyme_lookup":
        if "rhyme" in data:
            r = data["rhyme"]
            return f"{r['label']}（{r.get('width', '')}，声情{r.get('shengqing', '')}）：{''.join(r['members'][:40])}"
        if "section" in data:
            m = data["members"]
            return f"词林正韵{data['section']}：平声 {''.join(m.get('平', [])[:30])}；仄声 {''.join(m.get('仄', [])[:30])}"
        return "\n".join(f"{c['char']}：平水韵 {'、'.join(c['pingshui']) or '—'}；词林正韵 {'、'.join(c['cilin']) or '—'}"
                         for c in data.get("chars", []))
    if name == "tone_lookup":
        chars = data.get("chars", [])
        rows = [f"{ln['text']}：{ln['pattern']}" for ln in data.get("lines", []) if len(ln["text"]) > 1]
        for c in chars[:12]:
            tones = "、".join(f"{t}声" for t in c.get("dict_tones", []))
            if c.get("dictionary") == "两读":
                usage = (f"；语料{c['votes']}例中读平约{round(100 * c['p_ping'])}%"
                         if c.get("p_ping") is not None and c.get("votes") else "")
                verdict = f"诗中通常按{c['effective']}声处理" if c.get("effective") else "平仄须看上下文"
                rows.append(f"「{c['char']}」两读（韵书有{tones}）{usage}，{verdict}。")
            elif c.get("dictionary") == "无考":
                rows.append(f"「{c['char']}」韵书无考。")
            elif len(chars) == 1:
                rows.append(f"「{c['char']}」{c['dictionary']}声" + (f"（{tones}）" if c["dictionary"] == "仄" else "") + "。")
        return "\n".join(rows)
    if name == "form_info":
        return data.get("card") or json.dumps(data.get("catalogue", {}), ensure_ascii=False)
    if name == "search_poems":
        return "\n".join(f"- {r['citation']}：{r.get('quote', '')}" for r in data.get("results", [])) or "没有找到。"
    if name == "find_exemplars":
        rows = [f"- {e['citation']}：{'，'.join(e['excerpt'][:2])}" for e in data.get("exemplars", [])]
        rows += [f"- {x}" for x in data.get("verified_mood_lines", [])[:3]]
        return "\n".join(rows) or "没有找到。"
    if name == "poet_style":
        if data.get("status") != "found":
            return "语料中没有找到这位诗人。"
        forms = "、".join(f"{f}{n}首" for f, n in data.get("forms", [])[:4])
        return f"{data.get('author')}（{data.get('dynasty', '')}，{data.get('n_poems')}首）：常用体裁 {forms}；常见意象 {'、'.join(data.get('imagery', [])[:10])}。"
    return json.dumps(data, ensure_ascii=False)[:600]


@register_local_handler("agent")
def agent_policy(req: LLMRequest) -> OfflineAnswer:
    messages = (req.task or {}).get("messages") or req.messages
    text, results = _last_user(messages)
    if results:
        names = _calls_by_id(messages)
        parts = []
        for block in results:
            try:
                data = json.loads(block.get("content") or "{}")
            except (TypeError, ValueError):
                data = {"ok": False, "error": {"message": str(block.get("content"))[:200]}}
            parts.append(_render(names.get(block.get("tool_use_id", ""), ""), data))
        return OfflineAnswer(text="\n\n".join(p for p in parts if p) + "\n\n（离线模式：由规则调用工具作答。）",
                             stop_reason="end_turn")
    name, args = follow_up(text, messages) or choose(text)
    return OfflineAnswer(text="", tool_calls=[(name, args)], stop_reason="tool_use")
