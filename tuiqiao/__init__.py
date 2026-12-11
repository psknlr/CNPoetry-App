"""推敲 Tuiqiao — an evidence-grounded, mood-aware classical Chinese poetry agent.

The name comes from the anecdote of the Tang poet Jia Dao (贾岛), who agonised
over whether a monk should 「推」(push) or 「敲」(knock) at a moonlit gate.
Tuiqiao turns that deliberation into an engineering loop:

    conceive → retrieve exemplars → draft → verify (deterministic) → revise
    (targeted) → critique → select → declare provenance

Design principles (inherited from CNPoetry-Hermes, the evidence substrate):

* **Evidence first** — every classical line the system quotes must exist
  verbatim in the corpus and carry its ``poem_id``.
* **Craft is verified, not hoped for** — tones (平仄), rhymes (平水韵 / 词林正韵),
  line structure and originality are checked by deterministic code, and the
  language model receives position-precise feedback.
* **Moods are theory-grounded** — atmospheres are anchored in Sikong Tu's
  《二十四诗品》 and Wang Guowei's 《人间词话》, operationalised as explainable
  lexical features.
* **Never forge** — generated poems are always declared as contemporary
  AI-assisted works (今人拟作), never attributed to historical poets.
"""

from ._version import __version__

__all__ = ["__version__"]
