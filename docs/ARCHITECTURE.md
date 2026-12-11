# Architecture

Tuiqiao is a layered system. Deterministic code owns everything that can be
checked: tones, rhyme, structure, originality, constraints and the
provenance of quotations. A language model owns what has to be judged:
conception, wording, critique. The two meet in the composition loop, which
sends a draft back to the model with position-precise feedback until the
draft verifiably improves or the rounds run out.

```text
front-ends   CLI · web studio · HTTP API (JSON / SSE) · MCP server (stdio) · Python API
agent        PoetAgent: manual tool-use loop, 13 tools from one registry
composition  Composer: brief → research → conceive → draft ⇄ verify/revise → critic → select → polish
model layer  claude (Anthropic SDK) │ local (deterministic) │ scripted (tests)
checking     Verifier: prosody · style · constraints · originality · mood adherence
retrieval    Library: exemplars · corpus mood index · diction palette · poet fingerprints
poetics      forms (近体 · 古风 · 对联 · 现代诗 · 153 ci tunes) · mood atlas · analyzer · 人间词话
knowledge    HermesKB adapter · tones · rhymes · originality index · bigrams · corpus stats · cache
substrate    CNPoetry-Hermes (git submodule): 26,720 poems · 广韵 · 龙榆生 ci patterns · lexicon
```

## Principles

1. **Evidence first.** A classical line is quoted only when it exists verbatim
   in the corpus, and it carries its `poem_id`. The atlas's exemplar lines
   are checked against the corpus at run time; any that cannot be verified
   are dropped.
2. **Craft is verified, not hoped for.** The verifier is deterministic, so
   the same poem always gets the same report. A revision is accepted only
   when that report improves.
3. **One loop, any backend.** Every stage that needs judgement builds one
   `LLMRequest` with two views of the same task: a prompt for Claude and a
   structured `task` for the offline backend. The loop, the agent, the tests
   and the benchmarks all run a single code path.
4. **Honest uncertainty.** A character with two readings is never reported
   as an error. Evidence levels (dictionary, usage prior, variant) travel
   with every tone judgement.
5. **Never forge.** Every poem ends with a 【创作声明】 that declares it a
   contemporary AI-assisted work. "In the manner of 王维" means learning a
   manner; the poem is never attributed to the poet.

## The composition loop

`tuiqiao/compose/pipeline.py`, entry point `Composer.compose(request, on_event=…)`.

| Stage | What happens | Model role (default effort) | Offline |
|---|---|---|---|
| brief | Parse the request into a `Brief`: form, mood, theme, rhyme, 起式, acrostic, words to include or avoid, poet to learn from | `brief` (low) | rule-based parser |
| research | Build the `Plan`: the form card, a rhyme ranked by corpus usage (the 韵部声情 table is only a weak prior; a rhyme the user names wins) and the tone template. Gather the dossier: exemplar poems, verified lines, a tone-marked diction palette and the relevant 人间词话 principles. The dossier is rendered once into a cached system block | none (deterministic retrieval) | same |
| conceive | K distinct conceptions (立意), 3 by default | `conceive` (medium) | handler |
| draft | Each conception is drafted in parallel and verified. Up to N rounds of revision follow (2 by default), each given the verifier's feedback and substitution hints. A revision is kept only if `version_key` improves: fewer errors, then fewer warnings, then a higher overall score | `draft`, `revise` (high) | LocalPoet |
| critic | A listwise critique of the best versions, asking each principle's `critic_question` from 人间词话 | `critic` (medium) | handler |
| select | Score = 0.4 × verifier overall + 0.6 × critic mean / 10 − 0.25 × min(errors, 4); ties go to the critic's rank | none | same |
| polish | One last pass on the chosen poem, kept only if it changes something, adds no errors or warnings, and lowers the overall score by at most 0.05 | `revise` (high) | skipped |
| provenance | Provenance card: exemplars and quotations with `poem_id`, principles used, model usage and cost, plus the 【创作声明】 | none | same |

Each stage emits events (`run`, `stage`, `brief`, `plan`, `conceptions`,
`version`, `warning`, `critique`, `selected`, `llm`, `result`). The CLI's
`--trace`, the studio and SSE clients follow them as they happen; see
[INTERFACES.md](INTERFACES.md#server-sent-events).

### LocalPoet: the offline poet

`tuiqiao/compose/localpoet.py` writes form-correct drafts without a model.

- Each line is a beam search over the corpus character-bigram model, about
  1.4 M bigrams. 元曲 is excluded because its colloquial stage language
  would pull classical verse toward the vernacular.
- The tone template is a hard constraint at the positions that
  「一三五不论，二四六分明」 fixes, and at the 孤平-critical position of 平收
  lines. Rhyme feet come from the chosen rhyme.
- The mood palette, the theme and the conception's image plan steer the
  search.
- No character repeats within a poem, and no five-character run may already
  occur in the corpus.

The result reads as classical diction but is not literature. It exists so
the whole system runs, and can be tested reproducibly, without a network.

## The verifier

`tuiqiao/verify/verifier.py`, entry point
`Verifier.verify(text, form, qishi=…, rhyme=…, mood=…, acrostic=…, include=…, avoid=…)`.
It runs these checks in order:

1. **Prosody**, by form family (`tuiqiao/verify/prosody.py`):
   - 近体: the four tone templates, with 起式 detected automatically unless
     given; 「二四六分明」; the accepted 拗救 patterns (孤平自救, 出句拗对句救,
     特拗); 孤平 and 三平尾; 失对 and 失粘; 平水韵 rhyme, with 邻韵 handling.
   - 词: character-by-character alignment to the tune's slots, trying the
     tune's variants automatically; 去声 notes; rhyme groups checked against
     词林正韵 sections; 叠句.
   - 古风: even-line rhyme in 词林正韵 sections, with 换韵 segmentation.
   - 对联: matching clause structure, 上仄下平, opposed rhythm points, 重字.
2. **Style**: 重字 (a warning in 近体, a note in 词) and 代字, following
   人间词话 §34.
3. **Constraints**: 藏头 (acrostic), required words, forbidden words.
4. **Originality** (`tuiqiao/knowledge/originality.py`): runs of five or
   more characters shared with a corpus clause are reported as **copied**
   (an error) when few poems contain them, or as **stock** diction (a
   warning) when many do. Four-character runs that few poems share are
   reported as an **echo** (化用), for information only. Sorted 64-bit hash
   arrays of every corpus 4-gram and 5-gram (about 20 MB) answer membership
   in microseconds. Every reported run is then confirmed against the folded
   corpus text and attributed to `poem_id`s, so a hash collision can never
   surface as a false accusation.
5. **Mood adherence** to the target `MoodSpec`. This is advisory and never
   blocks a poem.

The report holds a per-character grid, issues, component scores and
feedback written for the model.
- **Grid cell statuses:** `ok`, `free`, `ambiguous`, `accepted` (a sanctioned
  拗救), `info`, `warning`, `error`, plus a rhyme flag.
- **Issues:** each has a stable code, a severity and a 1-based position
  (「第3句第4字」), and where a change is needed, *substitution hints*
  (`tuiqiao/verify/hints.py`). A hint is a character of the required tone,
  attested next to its neighbours in the corpus, lightly boosted by the mood
  palette, and never one already used elsewhere in the poem.
- **Overall score:** a weighted mean, renormalised over the components
  present: structure 0.15, prosody 0.25, rhyme 0.20, originality 0.15,
  mood 0.15, constraints 0.10.

### Tones with confidence

`tuiqiao/knowledge/tones.py` resolves each character from three layers of
evidence.

1. **Dictionary.** *Guangyun* readings via Hermes, bridged through
   same-character glyph variants from Unihan (乘 → 乗), plus a curated 反切
   supplement for characters the table files only under Song-edition glyphs
   (髙 for 高, 丗 for 世, 𥬇 for 笑, 竒 for 奇).
2. **Usage.** A prior learned from the corpus: in strongly regulated poems
   (at most one deviation from the best-fitting template), every character
   at a strict position casts a vote for the tone the template demands
   there. This settles most 两读 characters by how poets used them, for
   example 看 at 83% 平 over 220 cases.
3. **Semantic variant.** The tone of an interchangeable character. This is
   weak evidence: it is shown, but never used to declare an error.

The verifier's outcome at each position is one of three.
- `ok`
- `violation`: a determinate mismatch, which is an error.
- `risky`: a probable mismatch backed by usage counts, which is a warning.

As a calibration check, dictionary-determinate characters agree with the
tone the template requires at 98.9% of 83,072 strict positions in the
corpus's strongly regulated poems.

## Retrieval: the R of RAG

`tuiqiao/retrieval/` is reached through one `Library` hub, so construction
order and caching live in one place.

- **Exemplars** (`exemplars.py`): candidates come from three channels: BM25
  relevance to the theme (Hermes), nearest neighbours in the corpus mood
  index, and the atlas's verified seed lines for the target moods. They are
  fused, filtered by form and diversified with maximal marginal relevance,
  so the model sees several *different* ways of reaching the atmosphere.
  Excerpts are verbatim, with their `poem_id`.
- **Corpus mood index** (`mood_index.py`): computed once per corpus. For
  every poem it stores the analyzer's 8-axis reading, and for each of the
  24 moods, the specificity-weighted use of that mood's palette and diction.
- **Diction palette** (`palette.py`): words from the mood's palette, from the
  theme's imagery and from corpus bigrams mined by log-odds in the poems
  nearest the target. Each word is tone-marked (○ 平, ● 仄, ◐ 两读, ？ unknown)
  so a drafter can pick 平平 or 仄仄 words directly.
- **Poet fingerprints** (`poets.py`): forms, favourite imagery, distinctive
  characters, mean atmosphere and nearest moods. These are used for
  「学王维」-style requests.

## The model layer

Every request is an `LLMRequest` (`tuiqiao/llm/types.py`). There are three
backends:

| Backend | Use |
|---|---|
| `claude` | the official Anthropic Python SDK (`pip install -e ".[claude]"`) |
| `local` | deterministic handlers registered per role; reproducible; the default when no credentials are found |
| `scripted` | queued answers; records every request so tests can assert on prompts, schemas and tools |

`auto`, the default, picks `claude` when the SDK is installed and
credentials are found. The credentials may be `ANTHROPIC_API_KEY`,
`ANTHROPIC_AUTH_TOKEN`, a profile from `ant auth login`, or workload-identity
variables. Otherwise it picks `local`.

### How Tuiqiao calls Claude

`tuiqiao/llm/claude.py` builds each request as follows:

- **Model and effort per role.** The default model is `claude-opus-5-5`.
  `effort` is set in `output_config` per role (table below), with adaptive
  thinking. No sampling parameters are sent and assistant prefill is never
  used.
- **Structured outputs.** Every judgement stage answers in JSON through
  `output_config.format` (`json_schema`). The schema is normalised with the
  SDK's `transform_schema`, and the constraints that the grammar does not
  enforce are re-checked by a local validator (`tuiqiao/llm/schema.py`).
- **Tools.**
  - The agent's tools are `strict`, with `tool_choice: auto`. Current models
    reject a forced tool choice.
  - When streaming, each tool sets `eager_input_streaming`, and every parsed
    input is validated against its schema before it may run.
  - A truncated or malformed input is answered with an `INVALID_INPUT` or
    `INVALID_JSON` tool result and is never executed.
- **Prompt caching.**
  - The composition system prompt has two blocks: standing instructions, and
    the run's research dossier. The breakpoint sits on the dossier, so every
    stage of a run reuses it.
  - The agent's multi-turn loop adds top-level automatic caching for the
    growing conversation.
- **Streaming.** Every request streams by default and is read with
  `get_final_message()`.
- **Refusals.** `stop_reason == "refusal"` is checked before any content is
  read. Server-side refusal fallbacks are requested by default
  (`fallbacks: "default"` with the `server-side-fallback-2026-07-01` beta).
  `TUIQIAO_FALLBACKS=off` turns them off.
- **Resilience and cost.**
  - SDK retries (4 by default) cover 429, 5xx and connection errors, and each
    request has a timeout (600 s by default).
  - Usage is metered per call, including cache reads and writes, and priced
    from a per-model table.
  - With a budget set (`TUIQIAO_BUDGET_USD` or `--budget`), the estimate is
    checked *before* every call.
  - Revision stops cleanly when the budget runs out. A run that cannot start
    raises `BudgetExceeded`, which the HTTP API returns as status 402.

| Role | Effort | `max_tokens` |
|---|---|---|
| brief | low | 4,000 |
| conceive | medium | 8,000 |
| draft | high | 16,000 |
| revise (and polish) | high | 16,000 |
| critic | medium | 8,000 |
| agent | medium | 16,000 |
| judge (bench only) | medium | 4,000 |

Each role's model, effort and `max_tokens` can be overridden with
`TUIQIAO_MODEL_<ROLE>`, `TUIQIAO_EFFORT_<ROLE>` and `TUIQIAO_MAX_TOKENS_<ROLE>`.

## The agent

`PoetAgent` (`tuiqiao/agent/agent.py`) is a hand-written tool-use loop over
the Messages API. Each user message runs model turns until the model
answers.
- When a turn stops for `tool_use`, every call is validated and run locally,
  and the results go back as `tool_result` blocks.
- A message gets at most 8 steps. On the last step the model is asked to
  answer without more tools, and any call left unanswered is closed with an
  error result so the history stays valid for the next message.
- `pause_turn` is resumed.

**Why a hand-written loop?** A generic tool runner does not give four things
this loop needs:
1. Malformed or truncated tool input must be answered with an error result
   rather than run.
2. The budget must be checked before every model call.
3. The composer's progress events must stream through to the UI.
4. The same loop must run offline, against a deterministic intent router
   (`tuiqiao/agent/offline.py`).

**Why not Managed Agents?** A hosted agent with its own sandbox would suit a
deployment that wants Anthropic to run the loop. Here, though:
- The tools are in-process lookups against local indexes of tens of
  megabytes.
- The product must work fully offline.
- The studio needs custom streaming events.

Managed Agents remains a reasonable alternative for a hosted deployment, by
exposing these tools through the MCP server.

### The tools

One registry (`tuiqiao/agent/tools.py`) serves the agent, MCP clients and
`POST /api/tools/{name}`. Each tool validates its own input, whoever calls
it.

| Tool | Purpose |
|---|---|
| `compose_poem` | the full 推敲 loop for a request; returns the poem, its verification and provenance |
| `verify_poem` | form, 平仄 (with 拗救), rhyme, structure, constraints, originality, mood |
| `suggest_characters` | characters of a required tone that fit a position, attested in context |
| `search_poems` | corpus search by words, imagery or theme; filter by author, dynasty, genre |
| `get_poem` | one corpus poem by `poem_id` or by title |
| `find_exemplars` | exemplars for a mood, theme and form, plus verified lines |
| `describe_mood` | resolve a mood, blend or description; the 二十四诗品 source, axes, palette, craft |
| `analyze_mood` | read a text's atmosphere on the 8 axes, with the words that carry it |
| `tone_lookup` | 平仄 per character, with 广韵 readings and corpus usage of 两读 characters |
| `rhyme_lookup` | 平水韵 rhyme members and neighbours, or a 词林正韵 section |
| `form_info` | a form's rules and templates, or a ci tune's clause-by-clause pattern |
| `poet_style` | a poet's fingerprint in the corpus |
| `check_originality` | runs of five or more characters shared with the corpus, with sources |

A result is `{"ok": true, …data}`. A failed call is
`{"ok": false, "error": {"code", "message"}}`. Verdicts carry their own
names so they cannot be confused with the call's success: `passed` for
`verify_poem`, `original` for `check_originality`.

## Front-ends

- **HTTP API and studio** (`tuiqiao/server/http.py`). Standard library only.
  - It binds to 127.0.0.1 by default, and refuses to bind to any other
    address without `TUIQIAO_SERVER_TOKEN`. The bearer token is compared in
    constant time.
  - Request bodies are limited to 256 KiB, and at most 4 long calls run at
    once.
  - Every static asset is sent with a strict Content-Security-Policy:
    `script-src 'self'`, no inline code, `frame-ancestors 'none'`. Path
    traversal is refused.
  - The studio is plain HTML, CSS and JavaScript, with no build step. It
    builds the DOM with `textContent` only and never uses `innerHTML`.
- **MCP server** (`tuiqiao/server/mcp.py`). JSON-RPC 2.0 over stdio,
  protocol versions 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05.
  - It offers the 13 tools; resources for the form catalogue, each mood and
    each form; and two prompts, `compose` and `critique`.
  - `compose_poem` reports progress when the client sends a progress token.
- **CLI** (`tuiqiao/cli.py`). Exit codes: 0 success, 1 verification failed,
  2 invalid input, 3 model error, 4 corpus unavailable.

## Caching and reproducibility

- **Derived-index cache.** Indexes derived from the corpus live in
  `TUIQIAO_CACHE_DIR` (default `~/.cache/tuiqiao`), about 20 MB. They include
  tone priors, rhyme usage, the originality index, the mood index and
  bigrams.
  - Each entry is keyed by the corpus fingerprint, so an index is rebuilt
    whenever the corpus changes.
  - Writes are atomic (a temporary file, then `os.replace`).
  - Only JSON and raw `array` bytes are stored, never pickle, so loading the
    cache cannot execute code.
- **First run.** `tuiqiao bootstrap` runs the Hermes pipeline (about 30–40 s)
  and builds the indexes (about 10 s).
- **Determinism.** The offline backend is deterministic for a given request
  and `--seed`.
- **Run logs.** With `TUIQIAO_RUN_LOG_DIR` set, every composition run is
  appended to a JSONL log.

## Errors

Every error is a `TuiqiaoError` with a stable `code`. The HTTP API maps them
to statuses:

| Error | HTTP |
|---|---|
| `InvalidRequest` (and bad input) | 400 |
| `BudgetExceeded` | 402 |
| `LLMRefusal` | 422 |
| `LLMRateLimited` | 429 |
| `LLMUnavailable`, `KnowledgeBaseUnavailable` | 503 |
| any other `LLMError` | 502 |
| anything else | 500 (no details leaked) |
