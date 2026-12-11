"""Shared fixtures.

Tests run against the CNPoetry-Hermes corpus in ``vendor/CNPoetry-Hermes``
(check out submodules first).  Tests that need the corpus are skipped, with a
clear reason, when it is missing.
"""
from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def lib():
    from tuiqiao.retrieval.library import get_library

    try:
        library = get_library()
    except Exception as exc:  # pragma: no cover - only without the corpus
        pytest.skip(f"CNPoetry-Hermes corpus unavailable: {exc}")
    if not library.kb.ready:  # pragma: no cover
        pytest.skip("CNPoetry-Hermes assets are not built; run `tuiqiao bootstrap`")
    return library


@pytest.fixture(scope="session")
def local_llm():
    from tuiqiao.llm import LocalLLM

    return LocalLLM()
