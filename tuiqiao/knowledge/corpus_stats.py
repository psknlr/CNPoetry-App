"""One-pass corpus statistics that calibrate the prosody layer.

Guangyun lists many characters with readings in more than one tone class
(e.g. 看 kān/kàn, 思 sī/sì, 醒).  A dictionary alone therefore leaves ~15 % of
characters "两读" (ambiguous) and a verifier would have to wave them through.

We recover the *usage* tone of such characters from regulated verse itself:
in a strongly regulated poem (≤ 1 strict-position deviation from the best of
the four standard templates, with ambiguous characters treated as wildcards),
the template fixes the tone required at every strict position.  Each time an
ambiguous character sits at a strict position it casts one vote for the tone
the template demands there.  Aggregated over ~6.5k poems this yields an
empirical prior P(平 | char) with an observation count, which is reported as
evidence — never silently promoted to dictionary certainty.

The same pass records which 平水韵 rhyme each rhyme foot was used in, giving
corpus-attested rhyme-candidate rankings, and overall character frequencies.

Characters the dictionary does not resolve at all (no Guangyun entry even
after glyph-variant bridging) are treated like ambiguous ones: they collect
tone votes at strict positions, and — when they serve as rhyme feet of a poem
whose rhyme is established by its other feet — rhyme votes (``gap_rhymes``).

Calibration: for characters with a single dictionary tone, the template-implied
tone is compared against the dictionary; the agreement rate is stored so the
method's noise floor is documented, not assumed.  Votes are kept for *every*
character (the tone resolver consults them only where the dictionary leaves the
tone open), so any dictionary entry can be audited against usage — the test
suite does this for the documented readings supplement.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from .hermes import HermesKB

REGULATED_GENRES = ("五绝", "七绝", "五律", "七律")
MAX_DEVIATIONS = 1
STATS_VERSION = 5


def _pz(kb: HermesKB, ch: str) -> str:
    tones = {r["tone"] for r in kb.readings(ch)}
    if not tones:
        return "无考"
    ping, ze = "平" in tones, bool(tones - {"平"})
    return "两读" if (ping and ze) else ("平" if ping else "仄")


def _poem_rhyme(kb: HermesKB, feet: List[str]) -> Optional[str]:
    """Majority 平声 平水韵 rhyme among the rhyme feet (None if no majority)."""
    votes: Counter = Counter()
    for ch in feet:
        rhymes = {kb.pingshui_of(r["yun"]) for r in kb.readings(ch) if r["tone"] == "平"}
        for rh in rhymes - {""}:
            votes[rh] += 1
    if not votes:
        return None
    (best, n), *rest = [*votes.most_common(2), (None, 0)]
    if n < max(2, (len(feet) + 1) // 2):
        return None
    if rest and rest[0][1] == n:
        return None
    return best


def match_template(kb: HermesKB, patterns: List[List[str]]) -> Dict[str, Any]:
    """Best-fitting 起式 for a regulated poem's tone patterns (strict positions only).

    Same contract as Hermes's ``Phonology.match_template`` (``best_fit``,
    ``deviations``) but built on :meth:`HermesKB.qishi_template`, whose
    eight-line 首句入韵 templates are correct.  两读/无考 characters are
    wildcards; 拗救 is not judged here.
    """
    n = len(patterns)
    if n not in (4, 8) or len({len(p) for p in patterns}) != 1 or len(patterns[0]) not in (5, 7):
        return {}
    m = len(patterns[0])
    strict = [1, 3] + ([5] if m == 7 else []) + [m - 1]
    best: Dict[str, Any] = {}
    for q in kb.qishi_names:
        tpl = kb.qishi_template(q, m, n)
        dev = sum(1 for p, t in zip(patterns, tpl) for j in strict if p[j] in ("平", "仄") and p[j] != t[j])
        if not best or dev < best["deviations"]:
            best = {"best_fit": q, "deviations": dev}
    return best


def compute(kb: HermesKB) -> Dict:
    """Scan the corpus once; returns a JSON-serialisable statistics bundle."""
    tone_votes: Dict[str, List[int]] = defaultdict(lambda: [0, 0])   # char → [平, 仄]
    calib_ok = calib_total = 0
    rhyme_usage: Dict[str, Counter] = defaultdict(Counter)          # 平水 rhyme → char counts
    gap_rhymes: Dict[str, Counter] = defaultdict(Counter)           # 平水 rhyme → unresolved feet
    char_freq: Counter = Counter()
    used_poems = 0
    regulated_seen = 0

    for p in kb.poems:
        folded_lines = [kb.t2s("".join(kb.cjk_chars(ln))) for ln in p.lines]
        for ln in folded_lines:
            char_freq.update(ln)
        if p.genre not in REGULATED_GENRES:
            continue
        lines = [ln for ln in folded_lines if ln]
        if len(lines) not in (4, 8) or len({len(x) for x in lines}) != 1 or len(lines[0]) not in (5, 7):
            continue
        regulated_seen += 1
        patterns = [[_pz(kb, c) for c in ln] for ln in lines]
        feet = [ln[-1] for ln in lines[1::2]]
        fit = match_template(kb, patterns)
        if not fit or fit.get("deviations", 99) > MAX_DEVIATIONS:
            continue
        rhyme = _poem_rhyme(kb, feet)
        # Template fixes tones only for 平-rhymed poems in the standard frame.
        if rhyme is None:
            continue
        used_poems += 1
        n = len(lines[0])
        strict = [1, 3] + ([5] if n == 7 else []) + [n - 1]
        template = kb.qishi_template(fit["best_fit"], n, len(lines))
        for i, ln in enumerate(lines):
            for j in strict:
                want = template[i][j]
                ch = ln[j]
                pz = patterns[i][j]
                tone_votes[ch][0 if want == "平" else 1] += 1
                if pz in ("平", "仄"):
                    calib_total += 1
                    calib_ok += int(pz == want)
        first_foot = lines[0][-1]
        first_rhymes = {kb.pingshui_of(r["yun"]) for r in kb.readings(first_foot) if r["tone"] == "平"}
        for ch in feet + ([first_foot] if rhyme in first_rhymes else []):
            if rhyme in {kb.pingshui_of(r["yun"]) for r in kb.readings(ch) if r["tone"] == "平"}:
                rhyme_usage[rhyme][ch] += 1
        for ch in feet:
            if not kb.readings(ch):
                gap_rhymes[rhyme][ch] += 1

    return {
        "version": STATS_VERSION,
        "regulated_poems_seen": regulated_seen,
        "regulated_poems_used": used_poems,
        "max_deviations": MAX_DEVIATIONS,
        "calibration": {"agree": calib_ok, "total": calib_total,
                        "rate": round(calib_ok / calib_total, 4) if calib_total else None},
        "tone_votes": {c: v for c, v in tone_votes.items()},
        "rhyme_usage": {r: dict(cnt.most_common()) for r, cnt in rhyme_usage.items()},
        "gap_rhymes": {r: dict(cnt.most_common()) for r, cnt in gap_rhymes.items()},
        "char_freq": dict(char_freq.most_common()),
    }


_STATS: Dict[str, Dict] = {}


def get_stats(kb: HermesKB) -> Dict:
    """Cached statistics for this corpus fingerprint (≈10 s to build once)."""
    key = kb.fingerprint
    if key in _STATS:
        return _STATS[key]
    data = kb.cache.load_json("corpus_stats")
    if not isinstance(data, dict) or data.get("version") != STATS_VERSION:
        data = compute(kb)
        kb.cache.save_json("corpus_stats", data)
    _STATS[key] = data
    return data


def tone_prior(stats: Dict, ch: str) -> Tuple[Optional[float], int]:
    """Laplace-smoothed P(平 | ch) from usage votes, and the vote count."""
    v = stats.get("tone_votes", {}).get(ch)
    if not v:
        return None, 0
    n = v[0] + v[1]
    return (v[0] + 1) / (n + 2), n
