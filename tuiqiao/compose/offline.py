"""Offline handlers for the composition roles (brief, conceive, draft, revise, critic).

Each handler reads the structured ``task`` of an :class:`LLMRequest` and
returns an answer that satisfies the same schema Claude answers with.
"""
from __future__ import annotations

import random
import re
from statistics import mean
from typing import Any, Dict, List, Sequence, Tuple

from ..errors import UnknownMood
from ..llm.local import register_local_handler
from ..llm.types import LLMRequest, OfflineAnswer
from ..poetics.forms import _ALIASES, _JINTI, QISHI, FormSpec
from ..retrieval.library import Library, get_library
from .format import clean_line
from .localpoet import LineSpec, get_local_poet, mood_penalties, stable_seed
from .schemas import SCORE_KEYS

# ── brief: rule-based reading of a request ────────────────────────────
_BOILERPLATE = ("调寄", "词牌", "填词", "主题是", "主题", "题目是", "题目", "请你", "请", "帮我", "给我", "替我", "麻烦", "能否", "可以", "写一首", "写首", "作一首",
                "填一阕", "填一阙", "填一首", "赋一首", "来一首", "写一副", "写一阕", "写一篇", "写", "作",
                "填", "赋", "一首", "一阕", "一阙", "一副", "一篇", "关于", "题为", "为题", "以", "要求",
                "风格", "意境", "氛围", "感觉", "味道", "一些", "一点", "些", "要", "带有", "带", "有",
                "诗词", "诗歌", "古诗", "诗", "词", "的", "地", "得", "之", "吧", "呢", "啊")
_EN_THEMES = (("autumn", "秋"), ("spring", "春"), ("summer", "夏"), ("winter", "冬"), ("night", "夜"),
              ("moon", "月"), ("river", "江"), ("mountain", "山"), ("rain", "雨"), ("snow", "雪"),
              ("wind", "风"), ("friend", "友"), ("farewell", "送别"), ("homesick", "思乡"),
              ("home", "故乡"), ("frontier", "边塞"), ("border", "边塞"), ("plum", "梅"),
              ("bamboo", "竹"), ("lotus", "荷"), ("flower", "花"), ("sea", "海"), ("lake", "湖"),
              ("temple", "寺"), ("journey", "羁旅"), ("travel", "羁旅"), ("love", "相思"),
              ("dawn", "晓"), ("dusk", "暮"), ("willow", "柳"), ("boat", "舟"), ("geese", "雁"),
              ("goose", "雁"), ("bird", "鸟"), ("city", "城"), ("pine", "松"), ("cloud", "云"))
_CJK = r"一-鿿㐀-䶿"


_FORM_CANDIDATES: Dict[int, List[Tuple[str, str, float]]] = {}


def _form_candidates(lib: Library) -> List[Tuple[str, str, float]]:
    """``(name, canonical, prior)`` for every form name: shi forms outrank tune names."""
    cached = _FORM_CANDIDATES.get(id(lib))
    if cached is None:
        out: Dict[str, Tuple[str, str, float]] = {}
        for name in [*_JINTI, "五古", "七古", "对联", "现代诗"]:
            out[name] = (name, name, 1.5)
        for alias, target in _ALIASES.items():
            if len(alias) >= 2:
                out.setdefault(alias, (alias, target, 1.5 if not alias.isascii() else 1.2))
        for r in lib.kb.cipu_records():
            for name in [r["cipai"], *r.get("aliases", [])]:
                if len(name) >= 2:
                    out.setdefault(name, (name, r["cipai"], 0.0))
        cached = _FORM_CANDIDATES[id(lib)] = sorted(out.values(), key=lambda t: -len(t[0]))
    return cached


_BEFORE_TUNE = re.compile(r"(填|调寄|词牌|阕|阙|首|曲|按|用)[：:\s]*$")


def find_form(lib: Library, text: str, *, loose: bool = False) -> Tuple[str, str]:
    """The most plausible form named in ``text``: ``(canonical, matched)`` or ``("", "")``.

    A name counts for more inside 《》, after 填/调寄/一阕…, or before punctuation, so
    「写江南春雨」 does not read as the tune 江南春 while 「填一首浣溪沙，」 does.  With
    ``loose`` a tune name counts wherever it appears (for questions about a tune).
    """
    low = text.lower()
    best: Tuple[float, str, str] = (0.0, "", "")
    for name, canonical, prior in _form_candidates(lib):
        hay = low if name.isascii() else text
        for m in re.finditer((r"\b" + re.escape(name) + r"\b") if name.isascii() else re.escape(name), hay):
            before, after = hay[max(0, m.start() - 4):m.start()], hay[m.end():m.end() + 1]
            score = prior + 0.01 * len(name)
            if before.endswith(("《", "「")) and after in ("》", "」"):
                score += 3.0
            if _BEFORE_TUNE.search(before):
                score += 2.0
            if not after or after in "，。、；！？,.;!? 》」）)词":
                score += 1.0
            if score > best[0] and (prior > 0 or score >= 1.0 or loose):
                best = (score, canonical, name)
    return best[1], best[2]


_NEGATION = ("不", "无", "别", "勿", "免")


def parse_request(lib: Library, prompt: str) -> Dict[str, Any]:
    """Extract a brief from free text without a model (Chinese and simple English)."""
    kb = lib.kb
    text = kb.t2s(prompt or "").strip()
    low = text.lower()
    out: Dict[str, Any] = {k: "" for k in ("theme", "scene", "occasion", "form", "mood", "style_of",
                                           "rhyme", "acrostic", "persona", "notes")}
    out["include"], out["avoid"] = [], []
    rest = text
    form, matched = find_form(lib, text)
    if form:
        out["form"] = form
        if not matched.isascii():
            rest = rest.replace(f"《{matched}》", " ").replace(matched, " ")
    rest = re.sub(r"(?:不要|不用|无需|无须|不必|别|勿|免)藏头(?:诗)?|藏头(?:诗)?(?:就)?(?:不要|不用|免了|不必)", " ", rest)
    m = re.search(r"(?<![不无别勿免])藏头(?:诗)?[：:\s「“\"'『]*([" + _CJK + r"]{2,8})", rest)
    if m and not m.group(1).startswith(_NEGATION):
        out["acrostic"] = m.group(1)
        rest = rest.replace(m.group(0), " ")
    # avoid first: 「不要用『愁』」 must not also read as 「要用『愁』」
    for pat, key in ((r"(?:不要|避免|勿用|不用|别用|不许|忌用)(?:出现|用)?[「“『\"']([^」”』\"']{1,8})[」”』\"']", "avoid"),
                     (r"(?<![不别勿])(?:嵌入|包含|含有|嵌|要有|用上|要用|须用|需用|用到|带上|写进)"
                      r"[「“『\"']([^」”』\"']{1,8})[」”』\"']", "include")):
        for mm in re.finditer(pat, rest):
            out[key].append(mm.group(1))
        rest = re.sub(pat, " ", rest)
    m = re.search(r"(上平|下平)[一二三四五六七八九十]{1,3}[" + _CJK + "]", rest) or \
        re.search(r"(?:押|用)([" + _CJK + r"]{1,2})韵", rest)
    if m:
        out["rhyme"] = m.group(0) if m.group(0).startswith(("上平", "下平")) else m.group(1)
        rest = rest.replace(m.group(0), " ")
    for q in QISHI:
        if q in rest:
            out["notes"] = q
            rest = rest.replace(q, " ")
    m = re.search(r"(?:学|仿|拟|效|模仿|仿照|像)([" + _CJK + r"]{2,4}?)(?:那样|一样|的风格|风格|笔意|笔法|体|诗风|口吻)", rest)
    if m and lib.kb.resolve_author(m.group(1)).get("status") == "unique":
        out["style_of"] = m.group(1)
        rest = rest.replace(m.group(0), " ")
    m = re.search(r"in the style of ([a-z][a-z ]{2,20})", low)
    if m:
        out["style_of"] = m.group(1).strip()
    try:
        spec = lib.atlas.resolve(rest)
        out["mood"] = "、".join(spec.matched)
        for key in spec.matched:
            rest = rest.replace(key, " ")
    except UnknownMood:
        pass
    for token in _BOILERPLATE:
        rest = rest.replace(token, " ")
    runs = [r for r in re.findall(r"[" + _CJK + r"]+", rest) if len(r) >= 2]
    theme = max(runs, key=len) if runs else ""
    if len(runs) >= 2 and max(len(r) for r in runs[:2]) <= 4:
        theme = runs[0] + runs[1]          # 「城市」「夜晚」 → 城市夜晚
    if not theme and text.isascii():
        found = [zh for en, zh in _EN_THEMES if re.search(rf"\b{en}s?\b", low)]
        theme = "".join(dict.fromkeys(found))
    if not theme and matched in ("春联", "春節", "春节"):
        theme = "新春"
    out["theme"] = theme[:16] or "山水"
    return out


@register_local_handler("brief")
def brief(req: LLMRequest) -> OfflineAnswer:
    task = req.task or {}
    data = parse_request(get_library(), str(task.get("prompt", "")))
    for key, value in (task.get("explicit") or {}).items():
        if key in data and value:
            data[key] = value
    return OfflineAnswer(data=data)


# ── conceive ──────────────────────────────────────────────────────────
def _images(task: Dict[str, Any]) -> List[str]:
    words = [w for w in task.get("theme_images", []) if len(w) == 2]
    words += [w for w in task.get("palette", []) if len(w) == 2 and w not in words]
    return words or ["青山", "白云", "流水", "孤月"]


_TITLE_SUFFIX = ("吟", "怀", "思", "望", "咏", "夜", "行", "寄")


@register_local_handler("conceive")
def conceive(req: LLMRequest) -> OfflineAnswer:
    task = req.task or {}
    k = int(task.get("k", 3))
    theme = str(task.get("theme") or "山水")
    family = task.get("family", "jinti")
    images_all = _images(task)
    options = list(task.get("rhyme_options") or [])
    qishi_pool = [task["qishi"]] if task.get("qishi") else list(task.get("qishi_pool") or [""])
    n_lines = int(task.get("n_lines") or 4)
    mood_name = str(task.get("mood_name", ""))
    out = []
    for i in range(k):
        rng = random.Random(stable_seed(task.get("seed", 0), "conceive", i))
        pool = images_all[:]
        rng.shuffle(pool)
        n = max(3, min(8, n_lines + 1))
        images = pool[:n] if len(pool) >= n else (pool * 3)[:n]
        title = theme[:8] if i == 0 else (images[0] + _TITLE_SUFFIX[(i + rng.randrange(8)) % 8])[:8]
        if family == "jinti" and n_lines == 4:
            structure = [f"起：{images[0]}", f"承：{images[1]}", f"转：{images[2]}", f"合：{images[-1]}寄{theme}之情"]
        elif family == "ci":
            structure = [f"上片：{images[0]}、{images[1]}", f"下片：{images[2]}、{images[-1]}"]
        else:
            structure = [f"首联/开篇：{images[0]}", f"中段：{images[1]}、{images[2]}", f"收束：{images[-1]}"]
        out.append({
            "title": title,
            "angle": f"以「{images[0]}」起兴，借「{images[1]}」写{theme}，求{mood_name}之境。",
            "images": images,
            "structure": structure,
            "eye": images[1][-1],
            "turn": f"由{images[1]}转入{images[2]}",
            "rhyme": options[i % len(options)] if options else "",
            "qishi": qishi_pool[i % len(qishi_pool)] if family == "jinti" else "",
            "avoid": [],
        })
    return OfflineAnswer(data={"conceptions": out})


# ── draft ─────────────────────────────────────────────────────────────
_MODERN = ("{a}落在{b}的边缘", "我听见{a}在{b}里醒来", "{a}是{b}写给夜的信", "把{a}折进{b}",
           "{a}慢慢说出{b}", "只有{a}还记得{b}", "{a}的影子穿过{b}", "风把{a}吹成{b}",
           "{a}和{b}之间，隔着一盏灯", "我在{a}里等{b}", "{b}替{a}守着沉默", "所有的{a}都向{b}倾斜")


def _spec(lib: Library, task: Dict[str, Any]) -> FormSpec:
    name = str(task["form"])
    if task.get("variant") and lib.forms.get(name).family == "ci":
        try:
            return lib.forms.get(f"{name}（{task['variant']}）")
        except Exception:  # pragma: no cover - variant labels come from the spec itself
            pass
    return lib.forms.get(name)


def _boost(task: Dict[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for word, weight in task.get("palette_weights", []):
        for c in word:
            out[c] = max(out.get(c, 0.0), 0.6 * float(weight))
    for w in task.get("conception", {}).get("images", []):
        for c in w:
            out[c] = max(out.get(c, 0.0), 0.9)
    return out


def _distribute(images: Sequence[str], n: int, bonus: float = 2.5) -> List[Dict[str, float]]:
    per: List[Dict[str, float]] = [dict() for _ in range(n)]
    for j, w in enumerate(images):
        per[min(n - 1, j * n // max(1, len(images)))][w] = bonus
    return per


def _ci_members(lib: Library, section: str, tone_class: str) -> List[str]:
    from ..verify.hints import SubstitutionHints
    return SubstitutionHints(lib).section_members(section, tone_class, k=80)


def write_draft(lib: Library, task: Dict[str, Any], seed: int) -> Tuple[str, List[str]]:
    spec = _spec(lib, task)
    poet = get_local_poet(lib)
    c = task.get("conception", {})
    images = [w for w in c.get("images", []) if len(w) == 2]
    constraints = task.get("constraints") or {}
    acrostic = str(constraints.get("acrostic", ""))
    include = [w for w in constraints.get("include", []) if len(w) == 2]
    avoid_chars = "".join(constraints.get("avoid", []))
    boost = _boost(task)
    pen = mood_penalties(lib, task.get("mood_axes") or [])
    title = str(c.get("title") or task.get("theme") or "无题")[:8]
    fam = spec.family
    rhyme = str(c.get("rhyme") or task.get("rhyme") or "")
    if fam == "jinti":
        q = c.get("qishi") or task.get("qishi") or spec.default_qishi or QISHI[0]
        tpl = lib.kb.qishi_template(q, spec.chars_per_line or 7, spec.lines or 4)
        feet = set(lib.forms.rhyme_lines(spec, q))
        members = lib.rhymes.candidates(rhyme, k=90, require_tone="平") if rhyme else None
        per = _distribute(images, len(tpl))
        specs = [LineSpec.regulated(t, rhyme=members if i in feet else None, words=per[i],
                                    first=acrostic[i] if i < len(acrostic) else None,
                                    turn=(i == len(tpl) - 2)) for i, t in enumerate(tpl)]
        specs = poet.assign_required(specs, include)
        lines = poet.compose(specs, boost=boost, seed=seed, avoid=avoid_chars, penalties=pen)
    elif fam == "ci" and spec.tune is not None:
        tune = spec.tune
        clauses = tune.clauses
        per = _distribute(images, len(clauses))
        members_by_mark: Dict[str, List[str]] = {}
        for mark, tone_class in tune.groups.items():
            members_by_mark[mark] = _ci_members(lib, rhyme or "第二部", tone_class) if rhyme else []
        specs = []
        for i, cl in enumerate(clauses):
            tones = "".join(s.tone for s in cl.slots)
            last = cl.slots[-1]
            foot_chars = members_by_mark.get(last.rhyme or "") if last.rhyme else None
            specs.append(LineSpec.from_slots(tones, rhyme=foot_chars or None, words=per[i],
                                             first=acrostic[i] if i < len(acrostic) else None))
        specs = poet.assign_required(specs, include)
        lines = poet.compose(specs, boost=boost, seed=seed, avoid=avoid_chars, penalties=pen)
        for i, cl in enumerate(clauses):            # 叠句 repeat the previous clause
            if cl.repeats_previous and i > 0 and len(lines[i - 1]) == cl.length:
                lines[i] = lines[i - 1]
    elif fam == "gufeng":
        m = spec.chars_per_line or 5
        n = 8
        members = lib.rhymes.candidates(rhyme or "阳", k=90, require_tone="平")
        per = _distribute(images, n)
        specs = [LineSpec(template="中" * (m - 1) + ("平" if i % 2 else "仄"), strict={m - 1},
                          rhyme=members if i % 2 else None, words=per[i],
                          first=acrostic[i] if i < len(acrostic) else None) for i in range(n)]
        specs = poet.assign_required(specs, include)
        lines = poet.compose(specs, boost=boost, seed=seed, avoid=avoid_chars, penalties=pen)
    elif fam == "duilian":
        per = _distribute(images, 2)
        specs = [LineSpec.regulated("平平仄仄平平仄", words=per[0], first=acrostic[:1] or None),
                 LineSpec.regulated("仄仄平平仄仄平", words=per[1], first=acrostic[1:2] or None)]
        specs = poet.assign_required(specs, include)
        lines = poet.compose(specs, boost=boost, seed=seed, avoid=avoid_chars, penalties=pen)
    else:
        rng = random.Random(seed)
        pool = list(dict.fromkeys(include + images + [w for w in task.get("palette", []) if len(w) == 2]))
        pool = pool if len(pool) >= 2 else [*pool, "月光", "河流", "旧信", "灯火"]
        templates = rng.sample(_MODERN, len(_MODERN))
        lines = []
        for i in range(8):
            a = pool[i % len(pool)]
            b = pool[(i + 1 + len(pool) // 2) % len(pool)]
            if b == a:
                b = pool[(i + 1) % len(pool)]
            lines.append(templates[i].format(a=a, b=b))
    return title, [clean_line(x) if fam != "modern" else x for x in lines]


@register_local_handler("draft")
def draft(req: LLMRequest) -> OfflineAnswer:
    task = req.task or {}
    lib = get_library()
    title, lines = write_draft(lib, task, int(task.get("seed", 0)))
    c = task.get("conception", {})
    note = f"离线引擎依立意「{c.get('angle', '')}」按格律模板逐句生成。"[:180]
    return OfflineAnswer(data={"title": title, "lines": lines, "note": note})


# ── revise: verifier-guided substitution search ───────────────────────
def _verify(lib: Library, task: Dict[str, Any], lines: Sequence[str]) -> Any:
    spec = _spec(lib, task)
    return _verifier(lib).verify("\n".join(lines), spec,
                                 qishi=(task.get("qishi") or None) if spec.family == "jinti" else None,
                                 rhyme=task.get("rhyme") or None,
                                 variant=(task.get("variant") or None) if spec.family == "ci" else None,
                                 mood=task.get("mood") or None, constraints=task.get("constraints") or None)


_verifiers: Dict[int, Any] = {}


def _verifier(lib: Library) -> Any:
    from ..verify import Verifier
    v = _verifiers.get(id(lib))
    if v is None:
        v = _verifiers[id(lib)] = Verifier(lib)
    return v


def _key(report: Any) -> Tuple[int, int, float]:
    return (len(report.errors), len(report.warnings), -report.overall)


def repair(lib: Library, task: Dict[str, Any], lines: List[str], max_rounds: int = 6
           ) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Greedy repair: try the verifier's own substitution hints, keep strict improvements."""
    report = _verify(lib, task, lines)
    best = _key(report)
    changes: List[Dict[str, Any]] = []
    for _ in range(max_rounds):
        targets = [i for i in report.issues if i.severity in ("error", "warning")
                   and i.line is not None and i.pos is not None and i.suggestions]
        improved = False
        for issue in targets:
            line = lines[issue.line]
            for cand in issue.suggestions[:8]:
                if len(cand) != issue.span or issue.pos + issue.span > len(line):
                    continue
                new_line = line[:issue.pos] + cand + line[issue.pos + issue.span:]
                trial = list(lines)
                trial[issue.line] = new_line
                r = _verify(lib, task, trial)
                if _key(r) < best:
                    changes.append({"line": issue.line + 1, "before": line, "after": new_line,
                                    "reason": f"{issue.code}：{issue.message}"[:120]})
                    lines, report, best, improved = trial, r, _key(r), True
                    break
            if improved:
                break
        if not improved:
            break
    return lines, changes


@register_local_handler("revise")
def revise(req: LLMRequest) -> OfflineAnswer:
    task = req.task or {}
    lib = get_library()
    lines = [clean_line(x) if task.get("family") != "modern" else x for x in task.get("lines", [])]
    title = str(task.get("title") or "无题")
    if task.get("mode") == "polish":
        return OfflineAnswer(data={"title": title, "lines": lines, "changes": [],
                                   "note": "离线模式不做文学性精修，保持原稿。"})
    fixed, changes = repair(lib, task, list(lines))
    report = _verify(lib, task, fixed)
    if report.errors and any(i.code.startswith("structure.") for i in report.errors):
        _, fresh = write_draft(lib, task, int(task.get("seed", 0)) + 101)
        fresh_report = _verify(lib, task, fresh)
        if _key(fresh_report) < _key(report):
            changes = [{"line": 0, "before": "", "after": "", "reason": "结构不合，按格律模板重写全篇"}]
            fixed = fresh
    note = f"依校验提示改动 {len(changes)} 处。" if changes else "未找到更优的替换。"
    return OfflineAnswer(data={"title": title, "lines": fixed, "changes": changes, "note": note})


# ── critic: metric-based review ───────────────────────────────────────
def _review(entry: Dict[str, Any], turn_words: Sequence[str]) -> Dict[str, Any]:
    report = entry.get("report") or {}
    scores = report.get("scores") or {}
    counts = report.get("counts") or {}
    lines = entry.get("lines") or []
    mood = float(scores.get("mood", 0.6))
    prosody = float(scores.get("prosody", 1.0))
    rhyme = float(scores.get("rhyme", 1.0))
    orig = float(scores.get("originality", 1.0))
    warnings = int(counts.get("warning", 0))
    errors = int(counts.get("error", 0))
    turn = 1 if len(lines) >= 3 and any(w in lines[-2] for w in turn_words) else 0

    def clamp(x: float) -> int:
        return max(1, min(10, round(x)))

    s = {"yijing": clamp(2 + 7 * mood), "jingjie": clamp(3 + 5 * mood - warnings * 0.5),
         "liyi": clamp(3 + 4 * orig), "lianzi": clamp(7 - warnings - 2 * errors),
         "zhangfa": clamp(5 + 2 * turn - errors), "shengyun": clamp(1 + 4.5 * (prosody + rhyme))}
    weak = ""
    for issue in report.get("issues", []):
        line = issue.get("line")
        if issue.get("severity") in ("error", "warning") and line is not None and line < len(lines):
            weak = lines[line]
            break
    return {"id": entry["id"], "scores": s, "gejie": "不隔" if mood >= 0.7 else "略隔",
            "best_line": lines[0] if lines else "", "weak_line": weak or (lines[-1] if lines else ""),
            "comment": f"（离线评审，依程序指标估分）{report.get('summary', '')}"[:280],
            "suggestion": ""}


@register_local_handler("critic")
def critic(req: LLMRequest) -> OfflineAnswer:
    from .localpoet import TURN_WORDS
    entries = (req.task or {}).get("entries", [])
    reviews = [_review(e, TURN_WORDS) for e in entries]
    ranking = [r["id"] for r in sorted(reviews, key=lambda r: -mean(r["scores"][k] for k in SCORE_KEYS))]
    return OfflineAnswer(data={"reviews": reviews, "ranking": ranking})

