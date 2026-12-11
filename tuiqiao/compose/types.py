"""Data carried through the 推敲 composition loop."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from ..errors import InvalidRequest

DECLARATION = ("【创作声明】本作品为今人借助人工智能（推敲 Tuiqiao）创作的拟作，"
               "格律经程序校验，意境参照《二十四诗品》与《人间词话》；不托名任何古代诗人，"
               "所列参照诗句仅为学习风格之用。")
DECLARATION_EN = ("Declaration: a modern composition written with AI assistance (Tuiqiao). "
                  "Prosody was machine-verified; no classical poet is claimed as author, and "
                  "cited classical lines served only as style references.")


@dataclass
class CompositionRequest:
    """What the user asked for.  Every field except ``prompt`` is optional.

    Explicit fields override whatever the brief stage reads from ``prompt``.
    """

    prompt: str = ""
    theme: str = ""
    form: str = ""
    mood: str = ""
    qishi: str = ""
    rhyme: str = ""
    variant: str = ""
    style_of: str = ""
    acrostic: str = ""
    include: List[str] = field(default_factory=list)
    avoid: List[str] = field(default_factory=list)
    candidates: Optional[int] = None
    max_revisions: Optional[int] = None
    polish: bool = True
    #: Language of notes and critiques (the poem itself is always Chinese).
    lang: str = "zh"
    budget_usd: Optional[float] = None
    #: Offline determinism: same seed and request give the same poem.
    seed: int = 0

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> CompositionRequest:
        known = {f for f in cls.__dataclass_fields__}
        unknown = sorted(set(d) - known)
        if unknown:
            raise InvalidRequest(f"unknown request field(s): {', '.join(unknown)}",
                                 details={"allowed": sorted(known)})
        data = dict(d)
        for key in ("include", "avoid"):
            v = data.get(key)
            if isinstance(v, str):
                data[key] = [x for x in v.replace("，", ",").replace("、", ",").split(",") if x.strip()]
        req = cls(**data)
        req.validate()
        return req

    def validate(self) -> None:
        if not (self.prompt.strip() or self.theme.strip()):
            raise InvalidRequest("give a prompt or a theme")
        if len(self.prompt) > 2000 or len(self.theme) > 400:
            raise InvalidRequest("the prompt is too long (2000 characters at most)")
        if self.candidates is not None and not 1 <= self.candidates <= 8:
            raise InvalidRequest("candidates must be between 1 and 8")
        if self.max_revisions is not None and not 0 <= self.max_revisions <= 5:
            raise InvalidRequest("max_revisions must be between 0 and 5")
        if self.lang not in ("zh", "en"):
            raise InvalidRequest("lang must be 'zh' or 'en'")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Brief:
    """The request, understood: what to write about and under which constraints."""

    theme: str
    scene: str = ""
    occasion: str = ""
    form: str = ""
    mood: str = ""
    style_of: str = ""
    rhyme: str = ""
    qishi: str = ""
    variant: str = ""
    acrostic: str = ""
    include: List[str] = field(default_factory=list)
    avoid: List[str] = field(default_factory=list)
    persona: str = ""
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Conception:
    """One 立意: an angle on the theme with an image plan."""

    id: str
    title: str
    angle: str
    images: List[str]
    structure: List[str]
    eye: str = ""
    turn: str = ""
    rhyme: str = ""
    qishi: str = ""
    avoid: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Version:
    """One state of a candidate poem, with its verification."""

    stage: str                      # draft | revise#1 | polish
    title: str
    lines: List[str]
    text: str
    report: Dict[str, Any]
    note: str = ""
    changes: List[Dict[str, Any]] = field(default_factory=list)
    accepted: bool = True

    @property
    def errors(self) -> int:
        return int(self.report.get("counts", {}).get("error", 0))

    @property
    def overall(self) -> float:
        return float(self.report.get("scores", {}).get("overall", 0.0))

    def to_dict(self) -> Dict[str, Any]:
        return {"stage": self.stage, "title": self.title, "lines": self.lines, "text": self.text,
                "note": self.note, "changes": self.changes, "accepted": self.accepted,
                "summary": self.report.get("summary", ""), "scores": self.report.get("scores", {}),
                "counts": self.report.get("counts", {})}


@dataclass
class Candidate:
    id: str
    conception: Conception
    versions: List[Version] = field(default_factory=list)
    critique: Optional[Dict[str, Any]] = None
    score: float = 0.0
    error: str = ""

    @property
    def best(self) -> Optional[Version]:
        accepted = [v for v in self.versions if v.accepted]
        return accepted[-1] if accepted else None

    def to_dict(self) -> Dict[str, Any]:
        best = self.best
        return {"id": self.id, "conception": self.conception.to_dict(),
                "versions": [v.to_dict() for v in self.versions],
                "final": best.to_dict() if best else None,
                "critique": self.critique, "score": round(self.score, 4), "error": self.error}


@dataclass
class CompositionResult:
    request: Dict[str, Any]
    brief: Dict[str, Any]
    plan: Dict[str, Any]
    evidence: List[Dict[str, Any]]
    candidates: List[Candidate]
    chosen: Optional[str]
    poem: Dict[str, Any]
    report: Dict[str, Any]
    provenance: Dict[str, Any]
    declaration: str = DECLARATION

    def to_dict(self, *, full: bool = True) -> Dict[str, Any]:
        out: Dict[str, Any] = {"poem": self.poem, "report": self.report, "chosen": self.chosen,
               "brief": self.brief, "plan": self.plan, "provenance": self.provenance,
               "declaration": self.declaration}
        if full:
            out["request"] = self.request
            out["evidence"] = self.evidence
            out["candidates"] = [c.to_dict() for c in self.candidates]
        return out
