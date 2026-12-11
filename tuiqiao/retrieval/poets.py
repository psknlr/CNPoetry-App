"""Poet style fingerprints: learn a manner, never borrow a name.

A fingerprint summarises a poet's corpus — forms, favourite imagery,
statistically distinctive characters (log-odds against the whole corpus),
mean atmosphere on the eight axes and the nearest moods — so that a request
such as 「学王维」 can be grounded in evidence.  Generated poems are still
declared as contemporary works (今人拟作) and never attributed to the poet.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Dict, Optional

from ..knowledge.corpus_stats import get_stats
from ..knowledge.hermes import HermesKB
from ..knowledge.ngrams import FUNCTION_CHARS
from ..poetics.analyzer import MoodAnalyzer
from ..poetics.moods import AXIS_NAMES, MoodAtlas
from .mood_index import DIM, CorpusMoodIndex


class PoetStyles:
    def __init__(self, kb: HermesKB, atlas: MoodAtlas, analyzer: MoodAnalyzer, mood_index: CorpusMoodIndex):
        self.kb = kb
        self.atlas = atlas
        self.analyzer = analyzer
        self.mood_index = mood_index
        self._cache: Dict[str, Optional[Dict]] = {}

    def profile(self, name: str) -> Optional[Dict]:
        key = self.kb.t2s((name or "").strip())
        if key in self._cache:
            return self._cache[key]
        prof = self._compute(key)
        self._cache[key] = prof
        return prof

    def _compute(self, name: str) -> Optional[Dict]:
        r = self.kb.resolve_author(name)
        if r.get("status") != "unique":
            return None
        canon = r["author"]
        poems = self.kb.poems_by_author(canon)
        if not poems:
            return None
        hermes = self.kb.author_profile(canon) or {}
        genres = Counter(p.genre for p in poems)
        chars: Counter = Counter()
        for p in poems:
            chars.update(c for c in self.kb.t2s("".join(p.lines)) if self.kb.cjk_chars(c))
        freq = get_stats(self.kb).get("char_freq", {})
        common = set(sorted(freq, key=lambda c: -freq[c])[:2200])   # excludes rare variant graphs
        n_a = sum(chars.values()) or 1
        n_g = sum(freq.values()) or 1
        distinct = []
        for c, n in chars.items():
            # rare variant graphs (暎, 髪 …) are transcription noise, not style
            if n < 6 or c in FUNCTION_CHARS or c not in common:
                continue
            lo = math.log((n + 0.5) / n_a) - math.log((freq.get(c, 0) + 0.5) / n_g)
            distinct.append((lo * math.sqrt(n), c))
        distinct.sort(reverse=True)
        # atmosphere: how often each mood ranks in a poem's top three
        votes: Counter = Counter()
        sample = poems[:400]
        for p in sample:
            for m, _, _ in self.analyzer.rank_moods("，".join(p.lines), top_k=3):
                votes[m.id] += 1
        # mean axis reading over the poet's poems
        sums = [0.0] * DIM
        hits = [0] * DIM
        counted = 0
        for p in poems:
            v = self.mood_index.vector(p.poem_id)
            if not v:
                continue
            counted += 1
            for i in range(DIM):
                sums[i] += v[0][i] * v[1][i]
                hits[i] += v[1][i]
        mean = [(sums[i] / hits[i]) if hits[i] else 0.0 for i in range(DIM)]
        moods = [(votes[mid] / max(1, len(sample)), self.atlas.moods[mid]) for mid, _ in votes.most_common(3)]
        rep = [x["poem_id"] for x in hermes.get("representative_poems", [])][:3] or [p.poem_id for p in poems[:3]]
        samples = []
        for pid in rep:
            p = self.kb.poem(pid)
            if p and p.lines:
                samples.append({"poem_id": pid, "title": p.title, "lines": p.lines[:2]})
        bio = (hermes.get("bio") or "")
        return {
            "author": canon, "display": poems[0].author, "dynasty": poems[0].dynasty, "n_poems": len(poems),
            "forms": genres.most_common(6),
            "imagery": [x["imagery"] for x in hermes.get("top_imagery", [])][:10],
            "distinctive_chars": [c for _, c in distinct[:20]],
            "axes": {n: round(v, 3) for n, v in zip(AXIS_NAMES, mean)},
            "moods": [{"id": m.id, "name": m.name, "top3_rate": round(s, 3)} for s, m in moods],
            "samples": samples,
            "bio": bio[:160] + ("…" if len(bio) > 160 else ""),
            "bio_source": hermes.get("bio_source", ""),
            "note": "风格指纹来自语料统计；仅用于学习风格，生成作品声明为今人拟作，不托名古人。",
        }

    @staticmethod
    def prompt_block(prof: Dict) -> str:
        forms = "、".join(f"{g}({n})" for g, n in prof["forms"][:4])
        moods = "、".join(m["name"] for m in prof["moods"])
        lines = [f"【风格参照】{prof['dynasty']}·{prof['display']}（语料 {prof['n_poems']} 首）",
                 f"  常用体裁：{forms}",
                 f"  常见意象：{'、'.join(prof['imagery'][:8])}",
                 f"  特征用字：{''.join(prof['distinctive_chars'][:16])}",
                 f"  意境倾向：{moods}",
                 "  （学其笔法与气质，不得袭用原句，不得托名。）"]
        for s in prof["samples"][:2]:
            lines.append(f"  例：《{s['title']}》「{'，'.join(s['lines'])}」〔{s['poem_id']}〕")
        return "\n".join(lines)
