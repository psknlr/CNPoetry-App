"""JSON schemas of every structured answer in the composition loop.

They serve three purposes at once: the ``output_config.format`` sent to
Claude, the local validation of every answer, and the contract the offline
handlers are tested against.
"""
from __future__ import annotations

from typing import Any, Dict

from ..llm.schema import object_schema

STR = {"type": "string"}


def _str(description: str, **extra: Any) -> Dict[str, Any]:
    return {"type": "string", "description": description, **extra}


def _list(description: str, **extra: Any) -> Dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description, **extra}


BRIEF = object_schema({
    "theme": _str("题材与对象，简明（如「秋夜怀友」）"),
    "scene": _str("具体时空场景；未提及则为空字符串"),
    "occasion": _str("缘起或场合；未提及则为空字符串"),
    "form": _str("体裁或词牌（如 七绝、五律、浣溪沙、对联、现代诗）；未指定则为空字符串"),
    "mood": _str("意境/氛围要求，尽量用原话；未指定则为空字符串"),
    "style_of": _str("指定参照风格的诗人；未指定则为空字符串"),
    "rhyme": _str("指定韵部（如 下平七阳、东）；未指定则为空字符串"),
    "acrostic": _str("藏头字（按句序）；没有则为空字符串"),
    "include": _list("必须嵌入诗中的词语"),
    "avoid": _list("必须回避的字词"),
    "persona": _str("抒情主人公或视角；未提及则为空字符串"),
    "notes": _str("其他要求；没有则为空字符串"),
})

CONCEPTION = object_schema({
    "title": _str("诗题（2–8字）", maxLength=12),
    "angle": _str("立意：一句话说明此诗独到的切入点"),
    "images": _list("意象序列，按出现顺序，3–8个具体意象", minItems=3, maxItems=8),
    "structure": _list("章法：每一联或每一片写什么（起承转合／上片下片）", minItems=2, maxItems=8),
    "eye": _str("诗眼：着力锤炼的字或词"),
    "turn": _str("转折所在及其手法"),
    "rhyme": _str("选用的韵（须取自给定选项）；不押韵的体裁为空字符串"),
    "qishi": _str("近体诗起式（平起入韵等）；非近体为空字符串"),
    "avoid": _list("此稿要特别避开的俗套或词语"),
})

CONCEPTIONS = object_schema({
    "conceptions": {"type": "array", "items": CONCEPTION, "minItems": 1, "maxItems": 8,
                    "description": "彼此明显不同的若干立意"},
})

DRAFT = object_schema({
    "title": _str("诗题", maxLength=16),
    "lines": _list("诗句：近体/古风/对联每句一项，词按词谱逐句（含韵句、豆前后均分开）一项，"
                   "现代诗每行一项；不要标点", minItems=1, maxItems=60),
    "note": _str("创作说明：立意与炼字要点，80字以内", maxLength=200),
})

CHANGE = object_schema({
    "line": {"type": "integer", "description": "改动所在句序号（从1起）"},
    "before": _str("原句"),
    "after": _str("改后句"),
    "reason": _str("改动理由（格律／用韵／意境），一句话"),
})

REVISION = object_schema({
    "title": _str("诗题", maxLength=16),
    "lines": _list("修改后的全部诗句，格式同初稿", minItems=1, maxItems=60),
    "changes": {"type": "array", "items": CHANGE, "description": "逐条改动"},
    "note": _str("修改说明，60字以内", maxLength=160),
})

_SCORE = {"type": "integer", "minimum": 1, "maximum": 10}

SCORES = object_schema({
    "yijing": {**_SCORE, "description": "意境：与目标意境的契合度"},
    "jingjie": {**_SCORE, "description": "境界：真景物、真感情，不隔"},
    "liyi": {**_SCORE, "description": "立意：新颖、不落俗套"},
    "lianzi": {**_SCORE, "description": "炼字：用字准确传神，无凑韵、无代字"},
    "zhangfa": {**_SCORE, "description": "章法：起承转合、层次与收束"},
    "shengyun": {**_SCORE, "description": "声韵：音节流转，韵脚妥帖"},
})

SCORE_KEYS = tuple(SCORES["properties"])

REVIEW = object_schema({
    "id": _str("候选稿编号"),
    "scores": SCORES,
    "gejie": {"type": "string", "enum": ["不隔", "略隔", "隔"],
              "description": "《人间词话》隔与不隔的判断"},
    "best_line": _str("最佳一句（原文）"),
    "weak_line": _str("最弱一句（原文）"),
    "comment": _str("评语，120字以内", maxLength=300),
    "suggestion": _str("一条最值得做的具体修改建议（指明句与字）；无则为空字符串"),
})

CRITIQUE = object_schema({
    "reviews": {"type": "array", "items": REVIEW, "minItems": 1, "maxItems": 8},
    "ranking": _list("候选稿编号，按综合水平从高到低"),
})
