"""Built-in evaluation suites.

A composition case is a request (a natural-language ``prompt`` and/or explicit
fields, exactly as :class:`~tuiqiao.compose.CompositionRequest` takes them)
plus what a correct answer must satisfy (``expect``):

``form``      form name the result must be in (resolved through the form registry)
``mood``      atlas mood id the result must target
``acrostic``  characters the lines must open with
``include``   words that must appear;  ``avoid``: words that must not
``rhyme``     a character of the rhyme group the result must use

``core`` covers every one of the 24 moods once, across regulated verse, nine
ci tunes, old-style verse, couplets and modern verse, and exercises every
constraint the request language supports.  ``smoke`` is a four-case subset
for CI.  A JSON file with ``{"name": ..., "cases": [...]}`` in the same shape
can be passed instead of a suite name.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from ..errors import InvalidRequest

Case = Dict[str, Any]

CORE: List[Case] = [
    {"id": "xionghun-qilv", "prompt": "七律，登楼远眺，写大江落日，雄浑",
     "expect": {"form": "七律", "mood": "xionghun"}},
    {"id": "chongdan-wujue", "prompt": "五绝，山居晚步，冲淡",
     "expect": {"form": "五绝", "mood": "chongdan"}},
    {"id": "xiannong-huanxisha", "prompt": "填一阕浣溪沙，写春日庭院，纤秾，要用『秋千』",
     "expect": {"form": "浣溪沙", "mood": "xiannong", "include": ["秋千"]}},
    {"id": "chenzhuo-wulv", "prompt": "五律，客中秋夜怀人，沉著",
     "expect": {"form": "五律", "mood": "chenzhuo"}},
    {"id": "gaogu-wugu", "prompt": "五言古诗，访隐者不遇，高古",
     "expect": {"form": "五古", "mood": "gaogu"}},
    {"id": "dianya-qilv-rhyme", "prompt": "七律，书斋雅集，典雅，押东韵",
     "expect": {"form": "七律", "mood": "dianya", "rhyme": "东"}},
    {"id": "xilian-qijue", "prompt": "七绝，雪后寒江，洗炼",
     "expect": {"form": "七绝", "mood": "xilian"}},
    {"id": "jingjian-manjianghong", "prompt": "满江红，写边关将士，劲健",
     "expect": {"form": "满江红", "mood": "jingjian"}},
    {"id": "qili-pusaman", "prompt": "菩萨蛮，写元夕灯火，绮丽",
     "expect": {"form": "菩萨蛮", "mood": "qili"}},
    {"id": "ziran-wujue", "prompt": "五绝，雨后田家，自然",
     "expect": {"form": "五绝", "mood": "ziran"}},
    {"id": "hanxu-qijue-avoid", "prompt": "七绝，闺中怀远，含蓄，不要用『愁』",
     "expect": {"form": "七绝", "mood": "hanxu", "avoid": ["愁"]}},
    {"id": "haofang-niannujiao", "prompt": "念奴娇，写长江，豪放",
     "expect": {"form": "念奴娇", "mood": "haofang"}},
    {"id": "jingshen-qijue-acrostic", "prompt": "七绝，早春新柳，精神，藏头「春风得意」",
     "expect": {"form": "七绝", "mood": "jingshen", "acrostic": "春风得意"}},
    {"id": "zhenmi-shengshengman", "prompt": "声声慢，写秋夜听雨，缜密",
     "expect": {"form": "声声慢", "mood": "zhenmi"}},
    {"id": "shuye-wugu", "prompt": "五言古诗，田园野趣，疏野",
     "expect": {"form": "五古", "mood": "shuye"}},
    {"id": "qingqi-wulv", "prompt": "五律，月夜古寺，清奇",
     "expect": {"form": "五律", "mood": "qingqi"}},
    {"id": "weiqu-dielianhua", "prompt": "蝶恋花，写离别，委曲",
     "expect": {"form": "蝶恋花", "mood": "weiqu"}},
    {"id": "shijing-wujue", "prompt": "五绝，夏日午后，实境",
     "expect": {"form": "五绝", "mood": "shijing"}},
    {"id": "beikai-qilv", "prompt": "七律，写战乱流离，悲慨",
     "expect": {"form": "七律", "mood": "beikai"}},
    {"id": "xingrong-busuanzi", "prompt": "卜算子，咏梅，形容",
     "expect": {"form": "卜算子", "mood": "xingrong"}},
    {"id": "chaoyi-wulv", "prompt": "五律，登山望云，超诣",
     "expect": {"form": "五律", "mood": "chaoyi"}},
    {"id": "piaoyi-shuidiaogetou", "prompt": "水调歌头，月下独酌，飘逸",
     "expect": {"form": "水调歌头", "mood": "piaoyi"}},
    {"id": "kuangda-dingfengbo", "prompt": "定风波，途中遇雨，旷达",
     "expect": {"form": "定风波", "mood": "kuangda"}},
    {"id": "liudong-qigu", "prompt": "七言古诗，写江水奔流，流动",
     "expect": {"form": "七古", "mood": "liudong"}},
    {"id": "duilian-chunlian", "prompt": "写一副春联",
     "expect": {"form": "对联"}},
    {"id": "modern-city-night", "prompt": "写一首现代诗，城市夜晚，含蓄",
     "expect": {"form": "现代诗", "mood": "hanxu"}},
    {"id": "english-quatrain", "prompt": "Write a quatrain about autumn rain, desolate and quiet",
     "expect": {}},
    {"id": "fields-wulv-xian", "fields": {"theme": "秋思", "form": "五律", "mood": "chenzhuo",
                                          "rhyme": "下平一先"},
     "expect": {"form": "五律", "mood": "chenzhuo", "rhyme": "先"}},
]

SMOKE_IDS = ("chongdan-wujue", "xiannong-huanxisha", "jingshen-qijue-acrostic", "duilian-chunlian")

SUITES: Dict[str, List[Case]] = {
    "core": CORE,
    "smoke": [c for c in CORE if c["id"] in SMOKE_IDS],
}

#: Suites that evaluate components rather than compositions.
COMPONENT_SUITES = ("analyzer", "retrieval")


def load_suite(name: str) -> Dict[str, Any]:
    """A built-in suite by name, or a JSON suite file ``{"name", "cases"}``."""
    if name in SUITES:
        return {"name": name, "kind": "compose", "cases": [dict(c) for c in SUITES[name]]}
    if name in COMPONENT_SUITES:
        return {"name": name, "kind": name, "cases": []}
    path = Path(name)
    if not path.is_file():
        known = ", ".join([*SUITES, *COMPONENT_SUITES])
        raise InvalidRequest(f"unknown suite {name!r} (built-in: {known}; or a path to a JSON suite)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InvalidRequest(f"cannot read suite {path}: {exc}") from exc
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not all(isinstance(c, dict) for c in cases):
        raise InvalidRequest(f"{path}: expected an object with a list of case objects under 'cases'")
    for i, c in enumerate(cases):
        c.setdefault("id", f"case-{i + 1}")
        if not (c.get("prompt") or c.get("fields")):
            raise InvalidRequest(f"{path}: case {c['id']!r} needs 'prompt' or 'fields'")
        if not isinstance(c.get("expect", {}), dict):
            raise InvalidRequest(f"{path}: case {c['id']!r}: 'expect' must be an object")
    return {"name": str(data.get("name") or path.stem), "kind": "compose", "cases": cases}
