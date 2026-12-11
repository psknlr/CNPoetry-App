"""The shared tool registry, called the way every front-end calls it."""
from __future__ import annotations

import pytest

from tuiqiao.agent import TOOLS, ToolContext, call_tool, guess_form, tool_specs


@pytest.fixture(scope="module")
def ctx(lib, local_llm):
    return ToolContext(lib=lib, llm=local_llm)


def test_registry_is_complete_and_strict():
    assert len(TOOLS) == 13
    for spec in tool_specs():
        schema = spec.input_schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert set(schema.get("required", [])) <= set(schema["properties"])
        assert spec.description and len(spec.description) > 40
    assert not TOOLS["compose_poem"].read_only
    assert all(t.read_only for name, t in TOOLS.items() if name != "compose_poem")


def test_unknown_tool_and_bad_input(ctx):
    out = call_tool("no_such_tool", {}, ctx)
    assert not out.ok and out.error["code"] == "UNKNOWN_TOOL"
    out = call_tool("tone_lookup", {"text": "月", "nonsense": 1}, ctx)
    assert not out.ok and out.error["code"] == "INVALID_REQUEST"


def test_verify_known_poem_is_a_quotation(ctx):
    out = call_tool("verify_poem", {"text": "白日依山尽，黄河入海流。欲穷千里目，更上一层楼。"}, ctx)
    assert out.ok and out.data["passed"] and out.data["form_guessed"]
    sources = out.data["known_poem"]["sources"]
    assert any(src["title"] == "登鸛雀樓" for src in sources)


def test_verify_reports_errors_with_suggestions(ctx):
    out = call_tool("verify_poem", {"text": "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。", "form": "五绝"}, ctx)
    assert out.ok and not out.data["passed"]
    errors = [i for i in out.data["issues"] if i["severity"] == "error"]
    assert errors and errors[0]["where"] == "第1句第2字" and errors[0]["suggestions"]


def test_corpus_tools(ctx):
    out = call_tool("get_poem", {"ref": "李白 静夜思"}, ctx)
    assert out.ok and out.data["status"] == "found" and out.data["author"] == "李白"
    out = call_tool("search_poems", {"query": "大漠孤烟"}, ctx)
    assert out.ok and out.data["results"]
    out = call_tool("find_exemplars", {"mood": "冲淡", "form": "五绝", "k": 3}, ctx)
    assert out.ok and len(out.data["exemplars"]) == 3
    assert all("〔" in e["citation"] for e in out.data["exemplars"])


def test_mood_tools(ctx):
    out = call_tool("describe_mood", {"mood": "雄浑"}, ctx)
    assert out.ok and out.data["components"][0]["id"] == "xionghun"
    out = call_tool("describe_mood", {"mood": "zzzz"}, ctx)
    assert not out.ok and out.error["code"] == "UNKNOWN_MOOD"
    out = call_tool("analyze_mood", {"text": "大漠孤烟直，长河落日圆"}, ctx)
    assert out.ok and out.data["analysis"]["moods"]


def test_prosody_tools(ctx):
    out = call_tool("tone_lookup", {"text": "风急天高"}, ctx)
    assert out.ok and out.data["lines"][0]["pattern"] == "平仄平平"
    out = call_tool("rhyme_lookup", {"query": "东"}, ctx)
    assert out.ok and out.data["rhyme"]["label"] == "上平一东"
    out = call_tool("form_info", {"form": "七绝", "qishi": "仄起入韵"}, ctx)
    assert out.ok and out.data["name"] == "七言绝句" and "七言绝句" in out.data["card"]
    out = call_tool("check_originality", {"text": "床前明月光"}, ctx)
    assert out.ok and not out.data["original"] and out.data["overlaps"]
    out = call_tool("suggest_characters", {"line": "春眠不觉晓", "position": 2, "tone": "平"}, ctx)
    assert out.ok and out.data["current"] == "眠" and out.data["candidates"]
    out = call_tool("poet_style", {"name": "李清照"}, ctx)
    assert out.ok and out.data["status"] == "found" and out.data["n_poems"] >= 1 and out.data["samples"]


def test_compose_tool_offline(ctx):
    out = call_tool("compose_poem", {"prompt": "五绝，山居晚步，冲淡"}, ctx)
    assert out.ok
    assert out.data["verification"]["passed"]
    assert len(out.data["poem"]["text"].splitlines()) >= 2
    assert out.data["declaration"].startswith("【创作声明】")


@pytest.mark.parametrize("text,form", [
    ("白日依山尽，黄河入海流。欲穷千里目，更上一层楼。", "五绝"),
    ("风急天高猿啸哀，渚清沙白鸟飞回。无边落木萧萧下，不尽长江滚滚来。", "七绝"),
])
def test_guess_form(text, form):
    assert guess_form(text) == form
