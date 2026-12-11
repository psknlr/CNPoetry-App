"""Turning line lists into punctuated poems, and back."""
from __future__ import annotations

import re
from typing import List, Sequence

from ..poetics.forms import FormSpec

_CJK = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134F]")
_PUNCT = "，。、；：！？,.;:!?·…—「」『』《》〈〉（）()\"' \t"


def clean_line(line: str) -> str:
    """Strip punctuation and spaces from one line (keeps CJK and □ lacunae)."""
    return "".join(ch for ch in str(line) if _CJK.match(ch) or ch == "□")


def format_poem(spec: FormSpec, lines: Sequence[str], title: str = "") -> str:
    """Render lines in the conventional layout of the form.

    * 近体 / 古风: one couplet per line, ``出句，对句。``
    * 词: clauses joined with the tune's own punctuation, a blank line between 片
    * 对联: 上联 and 下联 on separate lines
    * 现代诗: one line per line, unchanged
    """
    if spec.family == "modern":
        body = "\n".join(str(x).strip() for x in lines if str(x).strip())
    else:
        clean = [clean_line(x) for x in lines]
        clean = [c for c in clean if c]
        if spec.family == "ci" and spec.tune is not None:
            body = _format_ci(spec, clean)
        elif spec.family == "duilian":
            body = "\n".join(clean[:2])
        else:
            rows = []
            for i in range(0, len(clean), 2):
                pair = clean[i:i + 2]
                rows.append("，".join(pair) + "。")
            body = "\n".join(rows)
    return f"《{title}》\n{body}" if title else body


def _format_ci(spec: FormSpec, clauses: List[str]) -> str:
    tune = spec.tune
    assert tune is not None
    if len(clauses) != len(tune.clauses):
        return "，".join(clauses) + "。"
    out: List[str] = []
    stanza = 0
    buf = ""
    for text, clause in zip(clauses, tune.clauses):
        if clause.stanza != stanza:
            out.append(buf)
            buf, stanza = "", clause.stanza
        buf += text + clause.end
    out.append(buf)
    return "\n".join(out)


def body_lines(text: str) -> List[str]:
    """Clauses of a poem's body (title line removed), punctuation stripped."""
    out = []
    for raw in re.split(r"[，。、；：！？,.;:!?\n]+", text):
        c = clean_line(raw)
        if c:
            out.append(c)
    return out
