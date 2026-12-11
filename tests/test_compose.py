"""The composition loop: offline end to end, and with a scripted model."""
from __future__ import annotations

import pytest

from tuiqiao.compose import Composer, CompositionRequest, version_key
from tuiqiao.errors import BudgetExceeded, InvalidRequest
from tuiqiao.llm import OfflineAnswer, ScriptedLLM
from tuiqiao.verify import Verifier

PING_CHARS = "山天风人秋云花中江烟"
ZE_CHARS = "月日水石雪竹树草叶夜"


@pytest.fixture(scope="module")
def offline(lib, local_llm):
    return Composer(lib, local_llm)


def _run(composer, **kw):
    events = []
    result = composer.compose(CompositionRequest(**kw), on_event=events.append)
    return result, events


# ── offline, end to end ──────────────────────────────────────────────
def test_offline_quatrain_is_verified_and_traced(offline, lib):
    result, events = _run(offline, prompt="写一首秋夜怀友的七绝，要空灵一些")
    poem = result.poem
    assert poem["form"] == "七言绝句" and len(poem["lines"]) == 4
    assert all(len(line) == 7 for line in poem["lines"])
    assert result.report["ok"], result.report["summary"]
    # an independent verification of the final text agrees
    again = Verifier(lib).verify("\n".join(poem["lines"]), "七绝", qishi=poem["qishi"])
    assert again.ok
    assert len(result.candidates) == 3 and result.chosen in {"A", "B", "C"}
    prov = result.provenance
    assert prov["backend"] == "local" and prov["corpus"]["poems"] > 20000
    assert prov["evidence"] and all("〔" in e for e in prov["evidence"])
    assert result.declaration.startswith("【创作声明】")
    types = [e["type"] for e in events]
    assert types[0] == "run" and types[-1] == "result"
    for t in ("brief", "plan", "conceptions", "version", "critique", "selected"):
        assert t in types
    stages = [(e["stage"], e["status"]) for e in events if e["type"] == "stage"]
    assert stages[0] == ("brief", "start") and ("critic", "done") in stages


def test_offline_is_deterministic_per_seed(offline):
    a, _ = _run(offline, prompt="山居秋暝 五绝", seed=7)
    b, _ = _run(offline, prompt="山居秋暝 五绝", seed=7)
    assert a.poem["lines"] == b.poem["lines"]


def test_offline_acrostic_and_explicit_fields(offline):
    result, _ = _run(offline, prompt="送别", form="七绝", acrostic="明月清风", candidates=2)
    lines = result.poem["lines"]
    assert [ln[0] for ln in lines] == list("明月清风")
    assert result.report["ok"], result.report["summary"]
    assert result.brief["form"] == "七绝" and result.brief["acrostic"] == "明月清风"


def test_offline_ci_follows_the_tune(offline):
    result, _ = _run(offline, prompt="填一首浣溪沙，写江南春雨，婉约", candidates=1)
    assert result.poem["family"] == "ci" and len(result.poem["lines"]) == 6
    assert result.report["ok"], result.report["summary"]
    assert "浣溪沙" in result.report["summary"]


@pytest.mark.parametrize("prompt,family", [("写一副春联，喜庆", "duilian"),
                                           ("写一首现代诗，关于城市的夜晚", "modern"),
                                           ("七古 边塞 雄浑", "gufeng")])
def test_offline_other_families(offline, prompt, family):
    result, _ = _run(offline, prompt=prompt, candidates=1)
    assert result.poem["family"] == family
    assert result.report["counts"]["error"] == 0, result.report["summary"]


def test_request_validation():
    with pytest.raises(InvalidRequest):
        CompositionRequest.from_dict({"prompt": "秋", "colour": "red"})
    with pytest.raises(InvalidRequest):
        CompositionRequest(prompt="", theme="").validate()
    with pytest.raises(InvalidRequest):
        CompositionRequest(prompt="秋", candidates=9).validate()
    req = CompositionRequest.from_dict({"prompt": "秋", "include": "明月，清风"})
    assert req.include == ["明月", "清风"]


# ── a scripted model in the loop ─────────────────────────────────────
def _break_tone(lib, lines):
    """Swap the second character of line 2 for one of the opposite tone (a strict position)."""
    line = lines[1]
    tone = lib.tones.info(line[1]).effective
    pool = ZE_CHARS if tone == "平" else PING_CHARS
    used = set("".join(lines))
    ch = next(c for c in pool if c not in used)
    return [lines[0], line[0] + ch + line[2:], *lines[2:]]


class Delegate:
    """Answers like the offline engine, with per-label overrides."""

    def __init__(self, local, overrides=None):
        self.local = local
        self.overrides = overrides or {}

    def __call__(self, req):
        result = self.local.complete(req)
        fn = self.overrides.get(req.label) or self.overrides.get(req.role)
        data = fn(req, result.data) if fn else result.data
        return data if isinstance(data, BaseException) else OfflineAnswer(data=data)


def test_revision_is_accepted_only_when_it_improves(lib, local_llm):
    llm = ScriptedLLM(default=Delegate(local_llm, {
        "draft·A": lambda req, d: {**d, "lines": _break_tone(lib, d["lines"])},
    }))
    result = Composer(lib, llm).compose(CompositionRequest(prompt="秋夜怀友 七绝", candidates=2, polish=False))
    a = next(c for c in result.candidates if c.id == "A")
    assert a.versions[0].errors >= 1
    revised = [v for v in a.versions if v.stage.startswith("revise")]
    assert revised and revised[0].accepted
    assert version_key(a.best) < version_key(a.versions[0])
    # the revise request carried the verifier's position-precise feedback
    req = next(r for r in llm.requests if r.label == "revise·A#1")
    assert "✗" in req.messages[0]["content"] and "第2句第2字" in req.messages[0]["content"]


def test_critic_drives_selection_and_bad_polish_is_rejected(lib, local_llm):
    def critic(req, data):
        reviews = []
        for e in req.task["entries"]:
            s = 10 if e["id"] == "C" else 3
            reviews.append({"id": e["id"], "scores": {k: s for k in ("yijing", "jingjie", "liyi", "lianzi",
                                                                     "zhangfa", "shengyun")},
                            "gejie": "不隔", "best_line": e["lines"][0], "weak_line": e["lines"][2],
                            "comment": "评语", "suggestion": "第三句可再锤炼" if e["id"] == "C" else ""})
        return {"reviews": reviews, "ranking": ["C", "B", "A"]}

    def polish(req, data):
        return {**data, "lines": _break_tone(lib, req.task["lines"]), "note": "精修"}

    llm = ScriptedLLM(default=Delegate(local_llm, {"critic": critic, "polish·C": polish}))
    result = Composer(lib, llm).compose(CompositionRequest(prompt="秋夜怀友 七绝"))
    chosen = next(c for c in result.candidates if c.id == result.chosen)
    assert result.chosen == "C" and chosen.critique["mean"] == 10
    polish_versions = [v for v in chosen.versions if v.stage == "polish"]
    assert polish_versions and not polish_versions[0].accepted
    assert result.poem["stage"] != "polish" and result.report["ok"]


def test_budget_exhaustion_degrades_gracefully(lib, local_llm):
    llm = ScriptedLLM(default=Delegate(local_llm, {
        "draft·A": lambda req, d: {**d, "lines": _break_tone(lib, d["lines"])},
        "revise": lambda req, d: BudgetExceeded("budget reached"),
    }))
    result = Composer(lib, llm).compose(CompositionRequest(prompt="秋夜怀友 七绝", candidates=1, polish=False))
    assert result.provenance["budget_reached"]
    assert any("预算" in w for w in result.provenance["warnings"])
    assert result.poem["stage"] == "draft"


def test_unusable_inferred_form_is_dropped_with_a_warning(lib, local_llm):
    llm = ScriptedLLM(default=Delegate(local_llm, {
        "brief": lambda req, d: {**d, "form": "宋词大全"},
    }))
    result = Composer(lib, llm).compose(CompositionRequest(prompt="秋夜", candidates=1, polish=False))
    assert result.poem["family"] == "jinti"
    assert any("宋词大全" in w for w in result.provenance["warnings"])


def test_explicit_unknown_form_is_an_error(lib, local_llm):
    with pytest.raises(InvalidRequest):
        Composer(lib, local_llm).compose(CompositionRequest(prompt="秋夜", form="宋词大全"))
