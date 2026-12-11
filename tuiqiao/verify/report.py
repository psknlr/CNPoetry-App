"""Verification report: issues, a per-character grid, component scores and
LLM-ready feedback.

Positions are stored 0-based; every human-facing message is 1-based
(「第3句第4字」).  Messages are in Chinese because they are shown to poets and
fed back to the model that revises the poem; codes are stable identifiers for
programs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

SEVERITIES = ("error", "warning", "info")
_RANK = {"error": 0, "warning": 1, "info": 2}

#: Weight of an issue in the component scores.
WEIGHT = {"error": 1.0, "warning": 0.5, "info": 0.0}


def where(line: Optional[int], pos: Optional[int] = None) -> str:
    if line is None:
        return ""
    if pos is None:
        return f"第{line + 1}句"
    return f"第{line + 1}句第{pos + 1}字"


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    line: Optional[int] = None
    pos: Optional[int] = None
    span: int = 1
    char: str = ""
    expected: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)
    suggestions: List[str] = field(default_factory=list)
    ref: str = ""

    def __post_init__(self) -> None:
        if self.severity not in _RANK:
            raise ValueError(f"bad severity {self.severity!r}")

    @property
    def category(self) -> str:
        return self.code.split(".", 1)[0]

    @property
    def where(self) -> str:
        return where(self.line, self.pos)

    def render(self, with_suggestions: bool = True) -> str:
        text = self.message
        if with_suggestions and self.suggestions:
            text += f"。可换：{'、'.join(self.suggestions[:8])}"
        words = self.evidence.get("words") if with_suggestions else None
        if words:
            text += f"{'；' if self.suggestions else '。'}或换词：{'、'.join(words[:6])}"
        if self.ref:
            text += f"（参{self.ref}）"
        return text

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.line is not None:
            d["line"] = self.line
        if self.pos is not None:
            d["pos"] = self.pos
            d["span"] = self.span
        for k in ("char", "expected", "ref"):
            v = getattr(self, k)
            if v:
                d[k] = v
        if self.evidence:
            d["evidence"] = self.evidence
        if self.suggestions:
            d["suggestions"] = self.suggestions
        return d


@dataclass
class Cell:
    """One character of the poem as the verifier sees it."""

    char: str
    mark: str = ""              # tone of the character: ○ ● ◌ ◍ ◐ ？
    required: str = ""          # 平 | 仄 | 中 | "" (unconstrained)
    strict: bool = False        # position fixed by the form (二四六 / 谱)
    rhyme: bool = False         # rhyme foot
    status: str = "free"        # ok | free | ambiguous | accepted | info | warning | error
    codes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"char": self.char, "mark": self.mark, "required": self.required,
                             "strict": self.strict, "status": self.status}
        if self.rhyme:
            d["rhyme"] = True
        if self.codes:
            d["codes"] = self.codes
        return d


_STATUS_RANK = {"error": 0, "warning": 1, "accepted": 2, "info": 3, "ambiguous": 4, "ok": 5, "free": 6}


def mark_grid(grid: List[List[Cell]], issues: Iterable[Issue]) -> None:
    """Propagate positioned issues to the cells they concern."""
    for it in issues:
        if it.line is None or it.pos is None or it.line >= len(grid):
            continue
        row = grid[it.line]
        status = "accepted" if it.code in ACCEPTED_CODES else it.severity
        for p in range(it.pos, min(len(row), it.pos + max(1, it.span))):
            cell = row[p]
            if it.code not in cell.codes:
                cell.codes.append(it.code)
            if _STATUS_RANK[status] < _STATUS_RANK.get(cell.status, 6):
                cell.status = status


#: Codes that document a *sanctioned* deviation (拗救, 特拗 …) rather than a fault.
ACCEPTED_CODES = frozenset({"tone.aojiu", "tone.teao", "tone.guping_rescued", "rhyme.neighbor_first"})


@dataclass
class VerificationReport:
    form: Dict[str, Any]
    lines: List[str]
    grid: List[List[Cell]]
    issues: List[Issue]
    meta: Dict[str, Any] = field(default_factory=dict)
    scores: Dict[str, float] = field(default_factory=dict)
    originality: Optional[Dict[str, Any]] = None
    mood: Optional[Dict[str, Any]] = None
    title: str = ""

    def __post_init__(self) -> None:
        self.issues.sort(key=lambda i: (_RANK[i.severity],
                                        i.line if i.line is not None else 10 ** 6,
                                        i.pos if i.pos is not None else -1))

    # ── views ─────────────────────────────────────────────────────────
    def by_severity(self, severity: str) -> List[Issue]:
        return [i for i in self.issues if i.severity == severity]

    @property
    def errors(self) -> List[Issue]:
        return self.by_severity("error")

    @property
    def warnings(self) -> List[Issue]:
        return self.by_severity("warning")

    @property
    def ok(self) -> bool:
        """No error-level issue (warnings and notes do not block)."""
        return not self.errors

    @property
    def overall(self) -> float:
        return self.scores.get("overall", 0.0)

    def summary(self) -> str:
        e, w = len(self.errors), len(self.warnings)
        head = f"{self.form.get('name', '')}"
        if self.meta.get("qishi"):
            head += f"·{self.meta['qishi']}"
        if self.meta.get("variant"):
            head += f"·{self.meta['variant']}"
        rh = self.meta.get("rhyme") or {}
        if rh.get("label"):
            head += f"；{rh.get('standard', '')}{rh['label']}"
        verdict = "合格" if self.ok else f"{e}处错误"
        return f"{head}：{verdict}，{w}处提醒，综合{self.overall:.2f}"

    def feedback(self, max_items: int = 14, include_info: bool = False) -> str:
        """Position-precise revision notes for a language model or a poet."""
        lines = [f"【检查】{self.summary()}"]
        tags = {"error": "✗", "warning": "△", "info": "·"}
        shown = 0
        for it in self.issues:
            if it.severity == "info" and not include_info:
                continue
            if it.code in ACCEPTED_CODES:
                continue
            lines.append(f"{tags[it.severity]} {it.render()}")
            shown += 1
            if shown >= max_items:
                rest = sum(1 for i in self.issues if i.severity != "info") - shown
                if rest > 0:
                    lines.append(f"……另有{rest}处")
                break
        if shown == 0:
            lines.append("✓ 格律、用韵、原创性均无问题。")
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "summary": self.summary(), "form": self.form, "title": self.title,
                "lines": self.lines, "meta": self.meta,
                "scores": {k: round(v, 3) for k, v in self.scores.items()},
                "counts": {s: len(self.by_severity(s)) for s in SEVERITIES},
                "issues": [i.to_dict() for i in self.issues],
                "grid": [[c.to_dict() for c in row] for row in self.grid],
                "originality": self.originality, "mood": self.mood}
