"""The tool-use agent: offline routing, and the model loop driven by a script."""
from __future__ import annotations

import json

import pytest

from tuiqiao.agent import PoetAgent
from tuiqiao.agent.agent import WRAP_UP
from tuiqiao.llm import OfflineAnswer, ScriptedLLM


@pytest.fixture(scope="module")
def offline_agent(lib, local_llm):
    return PoetAgent(lib, local_llm)


@pytest.mark.parametrize("message,tool", [
    ("帮我检查这首诗：白日依山尽，黄河入海流。欲穷千里目，更上一层楼。", "verify_poem"),
    ("「东」是什么韵？", "rhyme_lookup"),
    ("浣溪沙的词谱是怎样的？", "form_info"),
    ("「看」字平仄如何", "tone_lookup"),
    ("什么是冲淡", "describe_mood"),
    ("找一些写边塞的诗", "search_poems"),
    ("李清照的风格有什么特点", "poet_style"),
    ("写一首秋夜的五绝", "compose_poem"),
    # regressions found in the studio: a tone question phrased without 「平仄」, and a request whose
    # two clauses look like verse to a punctuation-only test
    ("「看」字在诗中读平还是仄？", "tone_lookup"),
    ("写一首春雨的七绝，要含蓄", "compose_poem"),
])
def test_offline_routing(offline_agent, message, tool):
    reply = offline_agent.ask(message)
    assert [t.name for t in reply.tools] == [tool]
    assert reply.tools[0].ok, reply.tools[0].error
    assert reply.text and "离线模式" in reply.text
    assert reply.backend == "local"


def test_offline_follow_up_asks_the_previous_question_again(offline_agent):
    """「那「思」呢？」 after a tone question is a tone question, not a request for a poem."""
    first = offline_agent.ask("「看」字在诗中读平还是仄？")
    second = offline_agent.ask("那「思」呢？", history=first.messages)
    assert [(t.name, t.input) for t in second.tools] == [("tone_lookup", {"text": "思"})]
    assert "「思」" in second.text
    poet = offline_agent.ask("那杜甫呢？", history=offline_agent.ask("李清照的风格有什么特点").messages)
    assert [(t.name, t.input) for t in poet.tools] == [("poet_style", {"name": "杜甫"})]
    # a message with an intent of its own is routed as usual, whatever came before
    again = offline_agent.ask("写一首秋夜的五绝", history=second.messages)
    assert [t.name for t in again.tools] == ["compose_poem"]


def test_failed_verification_is_not_a_failed_call(offline_agent):
    reply = offline_agent.ask("检查：春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。")
    assert [t.name for t in reply.tools] == ["verify_poem"] and reply.tools[0].ok
    assert "未能完成" not in reply.text and "校验结论" in reply.text


def test_history_carries_over(offline_agent):
    first = offline_agent.ask("什么是雄浑")
    second = offline_agent.ask("「风」字平仄如何", history=first.messages)
    assert len(second.messages) > len(first.messages)
    assert second.messages[: len(first.messages)] == first.messages     # append-only


def _scripted_agent(lib, script, **kw):
    llm = ScriptedLLM(script)
    return PoetAgent(lib, llm, **kw), llm


def test_model_loop_runs_tools_and_answers(lib):
    agent, llm = _scripted_agent(lib, [
        OfflineAnswer(tool_calls=[("tone_lookup", {"text": "风急天高"})]),
        OfflineAnswer(text="「风急天高」读作平仄平平。"),
    ])
    events = []
    reply = agent.ask("风急天高的平仄？", on_event=events.append)
    assert reply.text.endswith("平仄平平。") and reply.steps == 2
    assert [t.name for t in reply.tools] == ["tone_lookup"] and reply.tools[0].ok
    # the second request carries the tool result back to the model
    second = llm.requests[1].messages
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    result = second[-1]["content"][0]
    assert result["type"] == "tool_result" and not result.get("is_error")
    assert json.loads(result["content"])["lines"][0]["pattern"] == "平仄平平"
    # the agent request is cached and offers every tool as a strict client tool
    first = llm.requests[0]
    assert first.role == "agent" and first.cache_conversation
    assert len(first.tools) == 13 and all(t.strict for t in first.tools)
    kinds = {e["type"] for e in events}
    assert {"agent_step", "tool_call", "tool_result", "answer"} <= kinds


def test_invalid_tool_input_is_reported_not_run(lib):
    agent, llm = _scripted_agent(lib, [
        OfflineAnswer(tool_calls=[("tone_lookup", {"characters": "风"})]),
        OfflineAnswer(text="好的。"),
    ])
    reply = agent.ask("风")
    assert not reply.tools[0].ok
    block = llm.requests[1].messages[-1]["content"][0]
    assert block["is_error"] and json.loads(block["content"])["error"] == "INVALID_INPUT"


def test_tool_error_is_returned_as_error_result(lib):
    agent, llm = _scripted_agent(lib, [
        OfflineAnswer(tool_calls=[("describe_mood", {"mood": "zzzz"})]),
        OfflineAnswer(text="没有这种意境。"),
    ])
    reply = agent.ask("zzzz 意境")
    block = llm.requests[1].messages[-1]["content"][0]
    assert block["is_error"] and json.loads(block["content"])["error"]["code"] == "UNKNOWN_MOOD"
    assert reply.text == "没有这种意境。"


def test_step_limit_wraps_up(lib):
    loop = [OfflineAnswer(tool_calls=[("tone_lookup", {"text": "月"})]) for _ in range(3)]
    agent, llm = _scripted_agent(lib, [*loop, OfflineAnswer(text="总结。")], max_steps=2)
    reply = agent.ask("月")
    assert reply.truncated or reply.stop_reason
    wrap = [m for r in llm.requests for m in r.messages
            if m["role"] == "user" and WRAP_UP in json.dumps(m["content"], ensure_ascii=False)]
    assert wrap, "the model is asked to wrap up at the step limit"
    # every tool_use in the transcript has a matching tool_result
    uses = {b["id"] for m in reply.messages if m["role"] == "assistant" and isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "tool_use"}
    results = {b["tool_use_id"] for m in reply.messages if m["role"] == "user" and isinstance(m["content"], list)
               for b in m["content"] if b.get("type") == "tool_result"}
    assert uses <= results


def test_empty_message_rejected(offline_agent):
    with pytest.raises(ValueError):
        offline_agent.ask("   ")
