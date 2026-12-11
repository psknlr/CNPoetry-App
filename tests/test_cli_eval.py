"""Command line and evaluation bench."""
from __future__ import annotations

import json

import pytest

from tuiqiao.cli import EXIT_FAILED, EXIT_INVALID, EXIT_KB, main
from tuiqiao.errors import InvalidRequest
from tuiqiao.eval.bench import aggregate, check_constraints, diversity
from tuiqiao.eval.suites import CORE, SUITES, load_suite


# ── CLI ──────────────────────────────────────────────────────────────
def test_cli_check_exit_codes(lib, capsys):
    assert main(["check", "--form", "七绝", "风急天高猿啸哀，渚清沙白鸟飞回。无边落木萧萧下，不尽长江滚滚来。"]) == 0
    assert main(["check", "--form", "五绝", "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。"]) == EXIT_FAILED
    out = capsys.readouterr().out
    assert "＾" in out and "可换" in out


def test_cli_json_and_lookups(lib, capsys):
    assert main(["tones", "--json", "风急天高"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["lines"][0]["pattern"] == "平仄平平"
    assert main(["form", "如梦令"]) == 0
    assert "如梦令" in capsys.readouterr().out
    assert main(["compose", "秋", "--form", "宋词大全", "--backend", "local"]) == EXIT_INVALID


def test_cli_bootstrap_builds_a_fresh_checkout_first(monkeypatch, capsys):
    """A fresh clone has no Hermes assets: bootstrap must build them, not only complain."""
    import tuiqiao.retrieval.library as library

    calls = []

    class KB:
        ready = False
        exit_code = 0

        def build(self, echo):
            calls.append("build")
            KB.ready = self.exit_code == 0
            return self.exit_code

        def require_ready(self):
            assert KB.ready

    class Lib:
        kb = KB()

        def warm(self, echo):
            calls.append("warm")
            return {"corpus": 0.1}

    monkeypatch.setattr(library, "get_library", lambda: Lib())
    assert main(["bootstrap"]) == 0
    assert calls == ["build", "warm"]
    assert main(["bootstrap"]) == 0          # already built: indexes only
    assert calls == ["build", "warm", "warm"]

    calls.clear()
    KB.ready, KB.exit_code = False, 2        # the pipeline fails: stop, say so
    assert main(["bootstrap"]) == EXIT_KB
    assert calls == ["build"]
    assert "pipeline failed" in capsys.readouterr().err


def test_cli_bench_guards_paid_runs(lib, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    assert main(["bench", "--suite", "smoke", "--backend", "claude"]) == EXIT_INVALID
    assert "--yes" in capsys.readouterr().err


def test_cli_bench_offline(lib, tmp_path, capsys):
    out = tmp_path / "report.json"
    assert main(["bench", "--suite", "smoke", "--limit", "2", "--backend", "local", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    s = report["summary"]
    assert s["cases"] == 2 and s["completed"] == 2 and s["valid_rate"] == 1.0
    assert s["constraint_rate"] == 1.0 and s["cost_usd"] == 0
    assert report["cases"][0]["text"] and "rank" in report["cases"][0]


def test_cli_bench_component_suites(lib, capsys):
    assert main(["bench", "--suite", "analyzer", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["exemplars"] > 80
    assert data["summary"]["top3"] > data["summary"]["chance_top3"] * 3


# ── suites and metrics ───────────────────────────────────────────────
def test_core_suite_covers_every_mood(lib):
    moods = {c["expect"].get("mood") for c in CORE} - {None}
    assert moods == {m.id for m in lib.atlas.all()}
    assert len({c["id"] for c in CORE}) == len(CORE)
    for c in CORE:
        if c["expect"].get("form"):
            lib.forms.get(c["expect"]["form"])           # every expected form resolves
    assert len(SUITES["smoke"]) == 4


def test_load_suite_from_file(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"name": "mine", "cases": [{"prompt": "七绝，春"}]}), encoding="utf-8")
    suite = load_suite(str(path))
    assert suite["name"] == "mine" and suite["cases"][0]["id"] == "case-1"
    path.write_text(json.dumps({"cases": [{"expect": {}}]}), encoding="utf-8")
    with pytest.raises(InvalidRequest):
        load_suite(str(path))
    with pytest.raises(InvalidRequest):
        load_suite("no-such-suite")


def test_check_constraints(lib):
    poem = {"form_id": "七绝", "mood_ids": ["jingshen"], "rhyme": "下平八庚",
            "lines": ["春色如今日月明", "风流水国有人生", "得他是好花飞絮", "意气多情取一声"],
            "body": "春色如今日月明，风流水国有人生。\n得他是好花飞絮，意气多情取一声。"}
    checks = check_constraints(lib, {"form": "七绝", "mood": "jingshen", "acrostic": "春风得意",
                                     "include": ["飞絮"], "avoid": ["愁"], "rhyme": "庚"}, poem)
    assert checks == {"form": True, "mood": True, "acrostic": True, "include": True, "avoid": True,
                      "rhyme": True}
    checks = check_constraints(lib, {"acrostic": "秋风", "avoid": ["春"], "form": "五绝"}, poem)
    assert checks == {"form": False, "acrostic": False, "avoid": False}


def test_diversity_and_aggregate():
    d = diversity([["明月照高楼", "流光正徘徊"], ["明月照高楼", "清风吹我衣"]])
    assert d["shared_lines"] == 0.5 and 0 < d["distinct_2"] < 1
    rows = [{"id": "a", "ok": True, "constraints_ok": True, "checks": {"form": True}, "overall": 0.9,
             "originality": 1.0, "errors": 0, "warnings": 1, "wall_ms": 100.0, "calls": 3, "cost_usd": 0.01,
             "budget_reached": False, "lines": ["明月照高楼"], "form": "七绝", "adherence": 0.8, "rank": 2},
            {"id": "b", "error": "[X] failed"}]
    s = aggregate(rows)
    assert s["cases"] == 2 and s["completed"] == 1 and s["failed"] == 1
    assert s["mood_top3"] == 1.0 and s["mood_top1"] == 0.0 and s["cost_usd"] == 0.01
