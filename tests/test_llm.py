"""LLM layer: request shape, response handling and the offline/scripted backends.

The Claude backend is tested against the real Anthropic SDK with a mocked HTTP
transport (see ``claude_mock``), so nothing here needs network or a key.
"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from claude_mock import HAVE_SDK, MockAPI, error, message

from tuiqiao.config import ROLES, Settings
from tuiqiao.errors import (
    BudgetExceeded,
    LLMError,
    LLMOutputError,
    LLMRateLimited,
    LLMRefusal,
    LLMUnavailable,
)
from tuiqiao.llm import (
    Budget,
    ClaudeLLM,
    LLMRequest,
    LLMSession,
    LocalLLM,
    OfflineAnswer,
    ScriptedLLM,
    SystemBlock,
    ToolSpec,
    api_schema,
    echo_safe,
    object_schema,
    validate,
)
from tuiqiao.llm import models as M


def settings(**overrides):
    s = Settings.from_env()
    for role in ROLES:
        s.roles.setdefault(role, s.role(role))
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


POEM_SCHEMA = object_schema({
    "title": {"type": "string", "maxLength": 12},
    "lines": {"type": "array", "items": {"type": "string"}, "minItems": 4, "maxItems": 4},
})
CHECK_TOOL = ToolSpec("check_poem", "Check a poem's prosody",
                      object_schema({"text": {"type": "string"},
                                     "form": {"type": "string", "enum": ["五绝", "七绝"]}}))


def user(text="写一首诗"):
    return [{"role": "user", "content": text}]


class SchemaTests(unittest.TestCase):
    def test_validate_reports_paths(self):
        problems = validate({"title": "x" * 20, "lines": ["a"], "extra": 1}, POEM_SCHEMA)
        self.assertTrue(any(p.startswith("/title") for p in problems))
        self.assertTrue(any(p.startswith("/lines") and "at least 4" in p for p in problems))
        self.assertTrue(any(p.startswith("/extra") for p in problems))
        self.assertEqual(validate({"title": "秋", "lines": list("abcd")}, POEM_SCHEMA), [])

    def test_types_refs_and_alternatives(self):
        schema = {"$defs": {"n": {"type": "integer", "minimum": 1}},
                  "type": "object", "properties": {"k": {"$ref": "#/$defs/n"},
                                                   "v": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
                  "additionalProperties": False}
        self.assertEqual(validate({"k": 3, "v": None}, schema), [])
        self.assertTrue(validate({"k": 0}, schema))
        self.assertTrue(validate({"k": True}, schema))        # bool is not an integer
        self.assertTrue(validate({"v": 1}, schema))

    @unittest.skipUnless(HAVE_SDK, "anthropic SDK not installed")
    def test_local_transform_matches_sdk(self):
        import anthropic
        for schema in (POEM_SCHEMA, CHECK_TOOL.input_schema,
                       {"type": "object", "properties": {"x": {"oneOf": [{"type": "string"},
                                                                       {"type": "integer"}]}}}):
            self.assertEqual(api_schema(schema), anthropic.transform_schema(schema))


class ModelTableTests(unittest.TestCase):
    def test_prices_and_capabilities(self):
        cost, exact = M.cost_usd("claude-opus-5-5", input_tokens=1_000_000, output_tokens=1_000_000)
        self.assertTrue(exact)
        self.assertAlmostEqual(cost, 24.0)
        self.assertFalse(M.price("some-future-model")[1])
        self.assertTrue(M.supports_server_fallbacks("claude-opus-5-5"))
        self.assertFalse(M.supports_server_fallbacks("claude-haiku-4-5"))
        self.assertTrue(M.supports_adaptive_thinking("claude-opus-4-8"))
        self.assertFalse(M.supports_adaptive_thinking("claude-haiku-4-5"))
        self.assertFalse(M.supports_effort("claude-haiku-4-5"))


@unittest.skipUnless(HAVE_SDK, "anthropic SDK not installed")
class ClaudeRequestTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_one(self, api, req, **kw):
        llm = ClaudeLLM(settings(**kw), client=api.client())
        events = []
        return llm.complete(req, on_event=events.append), events

    def test_structured_draft_request_shape(self):
        poem = {"title": "秋夜", "lines": ["寒江孤棹夜潮生", "乙", "丙", "丁"]}
        api = MockAPI(message([{"type": "thinking", "thinking": "", "signature": "s1"},
                               {"type": "text", "text": json.dumps(poem, ensure_ascii=False)}]))
        req = LLMRequest(role="draft", system=[SystemBlock("rules", cache=True), SystemBlock("task")],
                         messages=user(), schema=POEM_SCHEMA, label="draft#1")
        result, events = self.run_one(api, req)
        body, headers = api.requests[0], api.headers[0]
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertTrue(body["stream"])
        self.assertEqual(body["thinking"], {"type": "adaptive"})
        self.assertEqual(body["output_config"]["effort"], "high")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        lines = body["output_config"]["format"]["schema"]["properties"]["lines"]
        self.assertNotIn("maxItems", lines)                    # unsupported: moved to the description
        self.assertIn("maxItems: 4", lines["description"])
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", headers.get("anthropic-beta", ""))
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("cache_control", body["system"][1])
        for banned in ("temperature", "top_p", "top_k", "tool_choice", "cache_control"):
            self.assertNotIn(banned, body)
        self.assertEqual(result.data, poem)
        self.assertEqual(result.schema_errors, [])
        self.assertEqual(result.content[0], {"type": "thinking", "thinking": "", "signature": "s1"})
        self.assertIn("thinking", [e.kind for e in events])
        self.assertAlmostEqual(result.usage.cost_usd, (120 * 4 + 40 * 20) / 1e6)

    def test_locally_checked_constraints(self):
        poem = {"title": "秋夜", "lines": ["寒江孤棹夜潮生"]}
        api = MockAPI(message([{"type": "text", "text": json.dumps(poem, ensure_ascii=False)}]))
        result, _ = self.run_one(api, LLMRequest(role="draft", messages=user(), schema=POEM_SCHEMA))
        self.assertTrue(any("at least 4" in e for e in result.schema_errors))

    def test_tools_are_strict_eager_and_auto(self):
        api = MockAPI(message([{"type": "text", "text": "我来检查。"},
                               {"type": "tool_use", "id": "toolu_1", "name": "check_poem",
                                "input": {"text": "床前明月光", "form": "五律"}}], stop_reason="tool_use"))
        req = LLMRequest(role="agent", messages=user("check"), tools=[CHECK_TOOL],
                         cache_conversation=True)
        result, _ = self.run_one(api, req)
        body = api.requests[0]
        tool = body["tools"][0]
        self.assertTrue(tool["strict"])
        self.assertTrue(tool["eager_input_streaming"])
        self.assertFalse(tool["input_schema"]["additionalProperties"])
        self.assertEqual(body["tool_choice"], {"type": "auto"})
        self.assertEqual(body["cache_control"], {"type": "ephemeral"})
        self.assertEqual(body["output_config"], {"effort": "medium"})
        call = result.tool_calls[0]
        self.assertIn("/form", call.invalid_reason)          # 五律 is not an allowed value

    def test_no_eager_streaming_without_streaming(self):
        api = MockAPI(message([{"type": "tool_use", "id": "toolu_1", "name": "check_poem",
                                "input": {"text": "a", "form": "五绝"}}], stop_reason="tool_use"))
        result, _ = self.run_one(api, LLMRequest(role="agent", messages=user(), tools=[CHECK_TOOL],
                                                 stream=False))
        self.assertNotIn("eager_input_streaming", api.requests[0]["tools"][0])
        self.assertNotIn("stream", api.requests[0])
        self.assertEqual(result.tool_calls[0].invalid_reason, "")

    def test_large_max_tokens_forces_streaming(self):
        api = MockAPI(message([{"type": "text", "text": "好"}]))
        self.run_one(api, LLMRequest(role="draft", messages=user(), stream=False, max_tokens=32000))
        self.assertTrue(api.requests[0]["stream"])

    def test_custom_endpoint_disables_beta_features(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": "https://gateway.example.com"}):
            api = MockAPI(message([{"type": "text", "text": "好"}]))
            llm = ClaudeLLM(settings(), client=api.client())
            llm.complete(LLMRequest(role="agent", messages=user(), tools=[CHECK_TOOL]))
        body = api.requests[0]
        self.assertNotIn("fallbacks", body)
        self.assertNotIn("eager_input_streaming", body["tools"][0])

    def test_fallbacks_can_be_turned_off(self):
        api = MockAPI(message([{"type": "text", "text": "好"}]))
        self.run_one(api, LLMRequest(role="brief", messages=user()), fallbacks="off")
        self.assertNotIn("fallbacks", api.requests[0])
        self.assertNotIn("anthropic-beta", api.headers[0])

    def test_refusal_raises_and_is_metered(self):
        api = MockAPI(message([], stop_reason="refusal",
                              stop_details={"type": "refusal", "category": "cyber", "explanation": "x"}))
        session = LLMSession(ClaudeLLM(settings(), client=api.client()))
        with self.assertRaises(LLMRefusal) as ctx:
            session.complete(LLMRequest(role="draft", messages=user()))
        self.assertEqual(ctx.exception.details["category"], "cyber")
        self.assertEqual(session.meter.total.calls, 1)
        json.dumps(ctx.exception.to_dict())                   # details are plain data

    def test_mid_stream_fallback_echo_and_cost(self):
        usage = {"input_tokens": 300, "output_tokens": 50, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0, "iterations": [
                     {"type": "message", "model": "claude-opus-5-5", "input_tokens": 300,
                      "output_tokens": 20, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
                     {"type": "fallback_message", "model": "claude-opus-4-8", "input_tokens": 310,
                      "output_tokens": 50, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}]}
        content = [{"type": "thinking", "thinking": "", "signature": "sA"},
                   {"type": "text", "text": "寒江孤棹"},
                   {"type": "tool_use", "id": "toolu_A", "name": "check_poem", "input": {"text": "x"}},
                   {"type": "fallback", "from": {"model": "claude-opus-5-5"},
                    "to": {"model": "claude-opus-4-8"}, "trigger": {"type": "refusal", "category": "cyber"}},
                   {"type": "thinking", "thinking": "", "signature": "sB"},
                   {"type": "text", "text": "夜潮生"}]
        api = MockAPI(message(content, model="claude-opus-4-8", usage=usage))
        result, events = self.run_one(api, LLMRequest(role="draft", messages=user()))
        self.assertEqual(result.text, "寒江孤棹夜潮生")
        self.assertEqual(result.model, "claude-opus-4-8")
        self.assertEqual(result.requested_model, "claude-opus-5-5")
        self.assertTrue(result.served_by_fallback)
        self.assertEqual([(s.from_model, s.to_model) for s in result.switches],
                         [("claude-opus-5-5", "claude-opus-4-8")])
        self.assertEqual([b["type"] for b in result.content], ["text", "fallback", "thinking", "text"])
        self.assertEqual(result.tool_calls, [])               # the declined model's call is dropped
        expected = (300 * 4 + 20 * 20 + 310 * 5 + 50 * 25) / 1e6
        self.assertAlmostEqual(result.usage.cost_usd, expected)
        self.assertIn("fallback", [e.kind for e in events])

    def test_truncated_structured_answer_is_retried_with_more_room(self):
        schema = object_schema({"lines": {"type": "array", "items": {"type": "string"}}})
        api = MockAPI(message([{"type": "text", "text": '{"lines": ["寒江'}], stop_reason="max_tokens"),
                      message([{"type": "text", "text": '{"lines": ["寒江孤棹夜潮生"]}'}]))
        result, _ = self.run_one(api, LLMRequest(role="brief", messages=user(), schema=schema))
        self.assertEqual([b["max_tokens"] for b in api.requests], [4000, 8000])
        self.assertEqual(result.data, {"lines": ["寒江孤棹夜潮生"]})
        self.assertEqual(result.usage.calls, 2)

    def test_truncated_tool_input_never_runs(self):
        trunc = message([{"type": "tool_use", "id": "toolu_3", "name": "check_poem", "input": {},
                          "_raw_json": '{"text": "床前'}], stop_reason="max_tokens")
        api = MockAPI(trunc, trunc, trunc)
        result, _ = self.run_one(api, LLMRequest(role="agent", messages=user(), tools=[CHECK_TOOL],
                                                 max_tokens=1024))
        self.assertEqual([b["max_tokens"] for b in api.requests], [1024, 2048, 4096])
        self.assertIn("max_tokens", result.tool_calls[0].invalid_reason)

    def test_malformed_tool_json_is_caught_strictly(self):
        bad = message([{"type": "tool_use", "id": "toolu_1", "name": "check_poem", "input": {},
                        "_raw_json": '{"text": "a" "b", "form": "五绝"}'}], stop_reason="tool_use")
        result, _ = self.run_one(MockAPI(bad), LLMRequest(role="agent", messages=user(),
                                                          tools=[CHECK_TOOL]))
        call = result.tool_calls[0]
        self.assertEqual(call.invalid_reason, "tool input is not valid JSON")
        self.assertIn('"a" "b"', call.raw)

    def test_unparseable_tool_json_reissues_the_turn(self):
        worse = message([{"type": "tool_use", "id": "toolu_9", "name": "check_poem", "input": {},
                          "_raw_json": '{"text": nope}'}], stop_reason="tool_use")
        good = message([{"type": "tool_use", "id": "toolu_2", "name": "check_poem",
                         "input": {"text": "床前明月光", "form": "五绝"}}], stop_reason="tool_use")
        api = MockAPI(worse, good)
        result, events = self.run_one(api, LLMRequest(role="agent", messages=user(), tools=[CHECK_TOOL]))
        self.assertEqual(len(api.requests), 2)
        self.assertEqual(result.tool_calls[0].input, {"text": "床前明月光", "form": "五绝"})
        self.assertIn("retry", [e.kind for e in events])

    def test_error_mapping(self):
        cases = [(401, "authentication_error", LLMUnavailable), (403, "permission_error", LLMUnavailable),
                 (404, "not_found_error", LLMUnavailable), (429, "rate_limit_error", LLMRateLimited),
                 (529, "overloaded_error", LLMRateLimited), (400, "invalid_request_error", LLMError)]
        for status, kind, cls in cases:
            with self.subTest(status=status):
                api = MockAPI(error(status, kind, "boom"))
                with self.assertRaises(cls):
                    self.run_one(api, LLMRequest(role="brief", messages=user()))

    def test_budget_stops_further_calls(self):
        api = MockAPI(message([{"type": "text", "text": "好"}]), message([{"type": "text", "text": "好"}]))
        session = LLMSession(ClaudeLLM(settings(), client=api.client()), budget=Budget(max_usd=0.0001))
        session.complete(LLMRequest(role="brief", messages=user()))
        with self.assertRaises(BudgetExceeded):
            session.complete(LLMRequest(role="brief", messages=user()))
        self.assertEqual(len(api.requests), 1)


class EchoSafeTests(unittest.TestCase):
    def test_without_fallback_content_is_unchanged(self):
        content = [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "a"}]
        self.assertEqual(echo_safe(content), content)

    def test_paired_server_tools_survive(self):
        content = [{"type": "server_tool_use", "id": "srv_1"},
                   {"type": "web_search_tool_result", "tool_use_id": "srv_1"},
                   {"type": "server_tool_use", "id": "srv_2"},
                   {"type": "redacted_thinking", "data": "x"},
                   {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}},
                   {"type": "text", "text": "ok"}]
        self.assertEqual([b.get("id") or b.get("tool_use_id") or b["type"] for b in echo_safe(content)],
                         ["srv_1", "srv_1", "fallback", "text"])


class OfflineBackendTests(unittest.TestCase):
    def test_scripted_queue_roles_and_errors(self):
        llm = ScriptedLLM(["hello"], by_role={"critic": [OfflineAnswer(data={"score": 3})]})
        schema = object_schema({"score": {"type": "integer"}})
        r = llm.complete(LLMRequest(role="critic", schema=schema))
        self.assertEqual(r.data, {"score": 3})
        self.assertEqual(llm.complete(LLMRequest(role="draft")).text, "hello")
        llm.push(LLMRefusal("no"))
        with self.assertRaises(LLMRefusal):
            llm.complete(LLMRequest(role="draft"))
        with self.assertRaises(LLMError):
            llm.complete(LLMRequest(role="draft"))
        self.assertEqual(len(llm.requests), 4)

    def test_scripted_tool_calls_are_validated(self):
        llm = ScriptedLLM([OfflineAnswer(tool_calls=[("check_poem", {"text": "x"})])])
        r = llm.complete(LLMRequest(role="agent", tools=[CHECK_TOOL]))
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertIn("required", r.tool_calls[0].invalid_reason)
        self.assertEqual(r.content[0]["type"], "tool_use")

    def test_local_handlers_must_honour_their_schema(self):
        schema = object_schema({"score": {"type": "integer"}})
        ok = LocalLLM({"critic": lambda req: OfflineAnswer(data={"score": 4})})
        self.assertEqual(ok.complete(LLMRequest(role="critic", schema=schema)).data, {"score": 4})
        broken = LocalLLM({"critic": lambda req: OfflineAnswer(data={"score": "4"})})
        with self.assertRaises(LLMOutputError):
            broken.complete(LLMRequest(role="critic", schema=schema))
        with self.assertRaises(LLMError):
            LocalLLM().complete(LLMRequest(role="no-such-role"))


if __name__ == "__main__":
    unittest.main()
