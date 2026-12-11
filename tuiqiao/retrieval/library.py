"""The Library: one lazily-initialised hub for every knowledge component.

Verifier, composer, tools, servers and the CLI all take a :class:`Library`
instead of wiring tones, rhymes, indices and the atlas themselves, which keeps
construction order and caching in one place and makes test doubles easy.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from ..knowledge.hermes import HermesKB, get_kb
from ..knowledge.ngrams import BigramTable, get_bigrams
from ..knowledge.originality import OriginalityIndex, get_originality
from ..knowledge.rhymes import RhymeBook, get_rhyme_book
from ..knowledge.tones import ToneResolver, get_tone_resolver
from ..poetics.analyzer import MoodAnalyzer, get_analyzer
from ..poetics.forms import FormRegistry, get_forms
from ..poetics.moods import MoodAtlas, get_atlas
from .exemplars import ExemplarRetriever
from .mood_index import CorpusMoodIndex, get_mood_index
from .palette import DictionPalette
from .poets import PoetStyles


class Library:
    def __init__(self, kb: Optional[HermesKB] = None):
        self.kb = kb or get_kb()
        self._lock = threading.RLock()
        self._objs: Dict[str, Any] = {}

    def _get(self, name: str, factory: Callable[[], Any]) -> Any:
        with self._lock:
            if name not in self._objs:
                self._objs[name] = factory()
            return self._objs[name]

    @property
    def tones(self) -> ToneResolver:
        return self._get("tones", lambda: get_tone_resolver(self.kb))

    @property
    def rhymes(self) -> RhymeBook:
        return self._get("rhymes", lambda: get_rhyme_book(self.kb))

    @property
    def originality(self) -> OriginalityIndex:
        return self._get("originality", lambda: get_originality(self.kb))

    @property
    def bigrams(self) -> BigramTable:
        return self._get("bigrams", lambda: get_bigrams(self.kb))

    @property
    def atlas(self) -> MoodAtlas:
        return self._get("atlas", lambda: get_atlas(self.kb))

    @property
    def analyzer(self) -> MoodAnalyzer:
        return self._get("analyzer", lambda: get_analyzer(self.atlas))

    @property
    def forms(self) -> FormRegistry:
        return self._get("forms", lambda: get_forms(self.kb))

    @property
    def mood_index(self) -> CorpusMoodIndex:
        return self._get("mood_index", lambda: get_mood_index(self.kb, self.analyzer))

    @property
    def retriever(self) -> ExemplarRetriever:
        return self._get("retriever", lambda: ExemplarRetriever(self.kb, self.atlas, self.analyzer, self.mood_index))

    @property
    def palette(self) -> DictionPalette:
        return self._get("palette", lambda: DictionPalette(self.kb, self.tones, self.bigrams, self.mood_index))

    @property
    def poets(self) -> PoetStyles:
        return self._get("poets", lambda: PoetStyles(self.kb, self.atlas, self.analyzer, self.mood_index))

    def warm(self, echo: Optional[Callable[[str], None]] = None) -> Dict[str, float]:
        """Build/load every index now; returns seconds per component."""
        timings: Dict[str, float] = {}
        steps = [("corpus", lambda: self.kb.poems), ("tones", lambda: self.tones.stats),
                 ("rhymes", lambda: self.rhymes), ("originality", lambda: self.originality),
                 ("bigrams", lambda: self.bigrams), ("atlas", lambda: self.atlas.exemplars()),
                 ("mood_index", lambda: self.mood_index)]
        for name, fn in steps:
            t = time.perf_counter()
            fn()
            timings[name] = round(time.perf_counter() - t, 3)
            if echo:
                echo(f"  {name:<12} {timings[name]:6.2f}s")
        return timings


_library: Optional[Library] = None
_lib_lock = threading.Lock()


def get_library() -> Library:
    global _library
    with _lib_lock:
        if _library is None:
            _library = Library()
        return _library


def set_library(lib: Optional[Library]) -> None:
    global _library
    with _lib_lock:
        _library = lib
