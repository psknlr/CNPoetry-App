"""Parser for Long Yusheng's ci-tune notation (《唐宋词格律》, via Hermes).

A tune form is turned into a sequence of character *slots* grouped into
clauses (句), stanzas (片) and rhyme groups, so that a poem can be aligned
character by character and every deviation reported with its position.

Notation (as transcribed by Hermes, verified against the stated character
counts of the tunes):

=========  ===========================================================
symbol     meaning
=========  ===========================================================
○ ● ⊙      slot: 平 / 仄 / either
去         slot: 仄, 去声 preferred
！ ～      slot that is a 领字 (leading word): 仄 / 平
△ ▲        suffix of the preceding slot: 平韵 / 仄韵 (main rhyme groups)
☆ ＆ ★     suffix: further rhyme groups in 换韵 / 错叶 tunes; their tone
           class is the tone of the slot they follow
＃         suffix: optional rhyme (可韵可不韵)
ˇ          annotation (衬字) on the following slot; not a slot itself
、         豆: a pause inside a clause
，。       clause boundaries
｛ … ｝    clauses meant to be parallel (对偶)
［ … ］    a repeated clause (叠句): repeats the previous clause
（ … ）    optional content (slots inside may be omitted)
blank line stanza (片) boundary
=========  ===========================================================
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

SLOT_SYMBOLS = {"○": "平", "●": "仄", "⊙": "中", "去": "仄", "！": "仄", "～": "平"}
RHYME_MARKS = {"△": "平", "▲": "仄", "☆": None, "＆": None, "★": None}
_DEFAULT_GROUP_TONE = {"☆": "仄", "＆": "平", "★": "仄"}


@dataclass
class Slot:
    tone: str                         # 平 | 仄 | 中
    rhyme: Optional[str] = None       # rhyme-group mark (△ ▲ ☆ ＆ ★)
    optional_rhyme: bool = False      # ＃
    qusheng: bool = False             # 去: 去声 preferred
    lingzi: bool = False              # 领字 slot
    chenzi: bool = False              # ˇ annotation
    optional: bool = False            # inside （）
    dou_after: bool = False           # a 豆 (、) follows this slot

    @property
    def mark(self) -> str:
        base = {"平": "○", "仄": "●", "中": "⊙"}[self.tone]
        if self.qusheng:
            base = "去"
        return base + (self.rhyme or "") + ("＃" if self.optional_rhyme else "")


@dataclass
class Clause:
    slots: List[Slot]
    stanza: int
    end: str = "，"                   # ， or 。
    parallel_group: Optional[int] = None   # clauses sharing a ｛｝ group
    repeats_previous: bool = False    # ［］ 叠句

    @property
    def length(self) -> int:
        return len(self.slots)

    @property
    def pattern(self) -> str:
        out = []
        for s in self.slots:
            out.append(s.mark)
            if s.dou_after:
                out.append("、")
        return "".join(out)


@dataclass
class TuneForm:
    tune: str
    label: str
    category: str
    clauses: List[Clause]
    groups: Dict[str, str] = field(default_factory=dict)   # rhyme mark → 平 | 仄
    intro: str = ""
    source: str = ""

    @property
    def slots(self) -> List[Slot]:
        return [s for c in self.clauses for s in c.slots]

    @property
    def n_chars(self) -> int:
        return len(self.slots)

    @property
    def n_required(self) -> int:
        return sum(1 for s in self.slots if not s.optional)

    @property
    def stanzas(self) -> int:
        return 1 + max((c.stanza for c in self.clauses), default=0)

    @property
    def tongye(self) -> bool:
        """平仄通叶: 平 and 仄 feet must share one 词林正韵 section."""
        return "通叶" in self.category

    def rhyme_slots(self) -> List[int]:
        return [i for i, s in enumerate(self.slots) if s.rhyme]

    def layout(self) -> str:
        """Human-readable pattern, one clause per entry, stanzas separated."""
        parts: List[str] = []
        stanza = 0
        for c in self.clauses:
            if c.stanza != stanza:
                parts.append("‖")
                stanza = c.stanza
            parts.append(c.pattern + c.end)
        return "".join(parts)

    def to_dict(self) -> Dict:
        return {"tune": self.tune, "label": self.label, "category": self.category,
                "n_chars": self.n_chars, "stanzas": self.stanzas, "groups": self.groups,
                "tongye": self.tongye,
                "clauses": [{"pattern": c.pattern, "end": c.end, "stanza": c.stanza,
                             "length": c.length, "parallel_group": c.parallel_group,
                             "repeats_previous": c.repeats_previous} for c in self.clauses],
                "layout": self.layout()}


class PatternError(ValueError):
    pass


def parse_pattern(pattern: str, *, tune: str = "", label: str = "", category: str = "",
                  intro: str = "", source: str = "") -> TuneForm:
    """Parse one notated form into a :class:`TuneForm`."""
    clauses: List[Clause] = []
    groups: Dict[str, str] = {}
    stanza = 0
    current: List[Slot] = []
    optional = False
    chenzi_next = False
    parallel_group: Optional[int] = None    # open ｛｝ block, if any
    clause_group: Optional[int] = None      # group of the clause being built
    clause_repeat = False                   # clause being built is a ［］ 叠句
    group_counter = 0

    def close(end: str) -> None:
        nonlocal current, clause_group, clause_repeat
        if not current:
            return
        clauses.append(Clause(current, stanza, end, clause_group, clause_repeat))
        current = []
        clause_group = parallel_group
        clause_repeat = False

    blank_seen = False
    for raw in pattern.replace("\r", "").split("\n"):
        if not raw.strip():
            blank_seen = True
            continue
        if blank_seen and (clauses or current):
            close("。")
            stanza += 1
        blank_seen = False
        for ch in raw.strip():
            if ch in SLOT_SYMBOLS:
                current.append(Slot(tone=SLOT_SYMBOLS[ch], qusheng=(ch == "去"),
                                    lingzi=ch in "！～", chenzi=chenzi_next, optional=optional))
                chenzi_next = False
            elif ch in RHYME_MARKS:
                if not current:
                    raise PatternError(f"{tune}: rhyme mark {ch} without a preceding slot")
                current[-1].rhyme = ch
                tone = RHYME_MARKS[ch]
                if tone is None:
                    prev = current[-1].tone
                    tone = prev if prev in ("平", "仄") else _DEFAULT_GROUP_TONE[ch]
                groups.setdefault(ch, tone)
            elif ch == "＃":
                if current:
                    current[-1].optional_rhyme = True
            elif ch == "ˇ":
                chenzi_next = True
            elif ch == "、":
                if current and not optional:
                    current[-1].dou_after = True
            elif ch in "，。；？":
                close("。" if ch in "。？" else "，")
            elif ch == "｛":
                group_counter += 1
                parallel_group = clause_group = group_counter
            elif ch == "｝":
                parallel_group = None
            elif ch == "［":
                clause_repeat = True
            elif ch == "］":
                pass
            elif ch == "（":
                optional = True
            elif ch == "）":
                optional = False
            else:
                raise PatternError(f"{tune}: unexpected symbol {ch!r}")
    close("。")
    if not clauses:
        raise PatternError(f"{tune}: empty pattern")
    return TuneForm(tune=tune, label=label, category=category, clauses=clauses,
                    groups=groups, intro=intro, source=source)


def tune_forms(record: Dict) -> List[TuneForm]:
    """All forms (定格 and variants) of a Hermes cipu record."""
    out = []
    for f in record.get("forms", []):
        out.append(parse_pattern(f["pattern"], tune=record["cipai"], label=f.get("label", "定格"),
                                 category=record.get("category", ""), intro=record.get("intro", ""),
                                 source=record.get("source", "")))
    return out
