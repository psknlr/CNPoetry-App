<p align="center">
  <img src="tuiqiao/server/static/seal.svg" width="84" alt="推敲 seal">
</p>

<h1 align="center">推敲 Tuiqiao</h1>

<p align="center">
  A classical Chinese poetry agent that looks things up before it writes, checks every line it drafts,<br>
  and writes toward a named atmosphere.<br>
  <b>检索为骨、格律为绳、意境为魂的诗词创作智能体</b>
</p>

<p align="center">
  <a href="https://github.com/psknlr/CNPoetry-App/actions/workflows/ci.yml"><img src="https://github.com/psknlr/CNPoetry-App/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.10%E2%80%933.13-3776ab" alt="Python 3.10–3.13">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-a63a2b" alt="MIT licence"></a>
</p>

<p align="center">
  <a href="#中文说明">中文说明</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/MOODS.md">Mood atlas</a> ·
  <a href="docs/INTERFACES.md">Interfaces</a> ·
  <a href="docs/EVALUATION.md">Evaluation</a>
</p>

The name comes from a story about the Tang poet 贾岛. He was so absorbed in
deciding whether the monk in his line should *push* (推) or *knock on* (敲)
a moonlit gate that he rode straight into an official's procession. Tuiqiao
turns that deliberation into an engineering loop:
- **Retrieval** grounds each poem in a corpus of 26,720 classical poems.
- **A deterministic verifier** checks every tone, rhyme and borrowed phrase.
- **A language model** (Claude) conceives, drafts, revises and critiques,
  guided by 《二十四诗品》 for atmosphere and 《人间词话》 for craft.

## What it does

- **Writes in many forms and moods.**
  - Forms: 五绝 七绝 五律 七律, 五古 七古, couplets (对联), modern verse,
    and all 153 ci tunes of 龙榆生《唐宋词格律》.
  - Moods: any of the 24 moods of 《二十四诗品》, a blend such as
    「苍凉而空灵」, an English word such as *wistful*, explicit weights,
    or a free description.
- **Retrieves before it writes.** Each run builds a research dossier:
  - exemplar poems chosen by mood, theme and form;
  - classical lines verified word for word, with their `poem_id`;
  - a diction palette with tone marks, mined from the poems closest to the
    target atmosphere;
  - the 人间词话 principles that apply.
- **Verifies, then revises.** The deterministic verifier checks:
  - 平仄 position by position, accepting the standard 拗救;
  - rhyme, under 平水韵 or 词林正韵;
  - structure, 重字 and 代字;
  - acrostics, and required or forbidden words;
  - overlap with the corpus.

  Drafts go back to the model with feedback for each position and suggested
  replacement characters of the right tone. A revision is kept only if the
  report improves.
- **Critiques with 王国维's questions.** Before one candidate is chosen and
  polished, a critic ranks them using the questions of 隔与不隔, 一字而境界全出
  and 有我之境与无我之境.
- **Uses tools, and serves as one.** The same 13 tools are available to
  Claude in the agent loop, to MCP clients, and over HTTP. They cover
  composing, verifying, tones, rhymes, forms, moods, exemplars, corpus
  search, poet styles and originality.
- **Shows its sources.** Every poem carries a provenance card and a
  【创作声明】 declaring it a contemporary AI-assisted work. It is never
  attributed to a historical poet.
- **Runs offline.** Without a model, a deterministic engine runs the same
  loop. This supports tests, benchmarks and the lookup tools, but its poems
  are only form-correct, not literary.

## See it

<img src="docs/images/studio-verify.webp" alt="The Verify view: 杜甫《登高》 checked as a 七律, with a per-character tone grid" width="100%">

*校验 · Verify. 杜甫《登高》 is checked as a 七律. The grid marks every tone
position and rhyme foot. Because the poem is in the corpus, its lines are
noted as quotation rather than flagged as copying.*

<img src="docs/images/studio-moods.webp" alt="The Moods view: the 24 moods of 二十四诗品, with 雄浑 open on its eight axes" width="100%">

*意境 · Moods. This is the atlas. 雄浑 shows its source text, a reading, its
stance (无我 · 宏壮), suitable forms and its target on the eight axes.*

<img src="docs/images/studio-compose.webp" alt="The Compose view running on the offline engine" width="100%">

*创作 · Compose, running **on the offline engine**. The stages stream as
they run, and the poem passes every check. The lines themselves show the
limit of an engine without a model: 「谁家子有长安可」 is metrically sound
but means nothing. With Claude connected, the same loop drafts, critiques and
revises with the model.*

## How it works

```mermaid
flowchart LR
    A["Request<br/>请求"] --> B["Brief<br/>解题"]
    B --> C["Research<br/>检索：范例 · 验证诗句 · 词汇 · 词话"]
    C --> D["Conceive ×3<br/>立意"]
    D --> E["Draft<br/>起草"]
    E --> F{"Verify<br/>校验"}
    F -- "feedback per position<br/>逐字反馈 · 可换字" --> G["Revise<br/>推敲"]
    G --> F
    F -- "passes, or rounds used up" --> H["Critique<br/>人间词话评审"]
    H --> I["Select<br/>择优"]
    I --> J["Polish<br/>润色"]
    J --> K["Poem · provenance · declaration<br/>定稿 · 出处 · 创作声明"]
```

Deterministic code owns everything that can be checked: tones, rhyme,
structure, originality, constraints and quotations. The model owns what has
to be judged: the conception, the wording and the critique. Because the
verifier is deterministic, "this revision is better" is a fact the loop can
test rather than a hope. The details are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

```bash
git clone --recurse-submodules https://github.com/psknlr/CNPoetry-App.git
cd CNPoetry-App
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[claude]"
tuiqiao bootstrap        # first run only: builds the corpus and indexes (about a minute)
```

You can try it offline straight away:

```bash
tuiqiao compose "写一首秋夜怀友的七绝，要空灵一些" --backend local
tuiqiao check --form 五绝 "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。"
tuiqiao tones 看
```

To write with Claude, sign in through the Anthropic CLI (a browser sign-in
to a Claude Console account) or set an API key:

```bash
ant auth login           # or set ANTHROPIC_API_KEY
tuiqiao doctor           # should report: backend auto → claude
tuiqiao compose "写一首秋夜怀友的七绝，要空灵一些" --trace
```

The studio, and the tools inside Claude Code:

```bash
tuiqiao serve                           # the studio at http://127.0.0.1:8765
claude mcp add tuiqiao -- tuiqiao mcp   # Tuiqiao's tools in Claude Code
```

Python 3.10 or newer is required. The core has no dependencies; the
`claude` extra adds the official `anthropic` SDK.

## Moods and forms

The 24 moods of 《二十四诗品》, each turned into an axis target, an imagery
palette, diction, craft notes, things to avoid, a stance and lines verified
against the corpus:

| | | | |
|---|---|---|---|
| 雄浑 Vast and Potent | 冲淡 Limpid Calm | 纤秾 Delicate Profusion | 沉著 Steadfast Depth |
| 高古 Lofty Antiquity | 典雅 Refined Elegance | 洗炼 Washed and Refined | 劲健 Vigorous Strength |
| 绮丽 Ornate Splendour | 自然 Spontaneity | 含蓄 Reserve | 豪放 Heroic Abandon |
| 精神 Vital Spirit | 缜密 Close-woven | 疏野 Untrammelled Rusticity | 清奇 Pure Strangeness |
| 委曲 Winding Indirection | 实境 The Actual Scene | 悲慨 Tragic Lament | 形容 Capturing the Spirit |
| 超诣 Transcendent Reach | 飘逸 Drifting Freedom | 旷达 Broad-minded Detachment | 流动 Flowing Motion |

You can also ask for one of 34 named blends (沉郁 婉约 苍凉 空灵 禅意 萧瑟 …),
37 English words (*serene*, *desolate*, *wistful* …), explicit weights
(`雄浑:0.7,悲慨:0.3`) or a plain description. Atmosphere is measured on
eight axes: 冷暖, 晦明, 静动, 细阔, 柔刚, 淡浓, 悲欢 and 尘逸. See
[docs/MOODS.md](docs/MOODS.md).

| Family | Forms |
|---|---|
| 近体 | 五绝 七绝 五律 七律: the four 起式, 拗救, 孤平, 三平尾, 失对 and 失粘, under 平水韵 |
| 古风 | 五古 七古, with 换韵, under 词林正韵 |
| 词 | 153 tunes from 龙榆生《唐宋词格律》, variants included, under 词林正韵 (`tuiqiao form` lists them) |
| 对联 | matching clauses, 上仄下平, opposed rhythm points |
| 现代诗 | free verse; no prosody is enforced |

## Interfaces

| | Start with | Reference |
|---|---|---|
| Command line | `tuiqiao compose`, `check`, `moods`, `tones`, `rhyme`, `form`, `search`, `ask`, `chat`, … | [docs/INTERFACES.md](docs/INTERFACES.md#command-line) |
| Web studio | `tuiqiao serve` → Compose · Chat · Verify · Moods | [docs/INTERFACES.md](docs/INTERFACES.md#web-studio) |
| HTTP API | `POST /api/compose?stream=1` (server-sent events), `/api/chat`, `/api/verify`, `/api/tools/{name}` | [docs/INTERFACES.md](docs/INTERFACES.md#http-api) |
| MCP server | `tuiqiao mcp`: 13 tools, mood and form resources, prompts | [docs/INTERFACES.md](docs/INTERFACES.md#mcp-server) |
| Python | `compose(...)`, `Composer`, `PoetAgent`, `call_tool(...)` | [docs/INTERFACES.md](docs/INTERFACES.md#python-api) |

```python
from tuiqiao.agent import PoetAgent
from tuiqiao.compose import compose
from tuiqiao.llm import get_llm

llm = get_llm()                      # Claude when signed in, otherwise the offline engine
result = compose("七绝，秋夜怀友，冲淡", llm=llm)
print(result.poem["text"], result.report["summary"], result.declaration, sep="\n")

agent = PoetAgent(llm=llm)
reply = agent.ask("「看」字在诗中读平还是仄？")
print(agent.ask("那「思」呢？", history=reply.messages).text)
```

## Configuration

Every setting is an environment variable, shared by the CLI, the servers and
the Python API.

| Variable | Default | Meaning |
|---|---|---|
| `TUIQIAO_LLM_BACKEND` | `auto` | `claude`, `local`, or `auto` (Claude when the SDK and credentials are present) |
| `TUIQIAO_MODEL` | `claude-opus-5-5` | the Claude model for every role |
| `TUIQIAO_MODEL_<ROLE>` | — | per-role model; ROLE is BRIEF, CONCEIVE, DRAFT, REVISE, CRITIC, AGENT or JUDGE |
| `TUIQIAO_EFFORT_<ROLE>` | per role | `low` … `max`; defaults: brief low; conceive, critic, agent and judge medium; draft and revise high |
| `TUIQIAO_MAX_TOKENS_<ROLE>` | per role | `max_tokens` per role (4,000 to 16,000 by default) |
| `TUIQIAO_FALLBACKS` | `default` | server-side refusal fallbacks; `off` disables them |
| `TUIQIAO_BUDGET_USD` | `0` (none) | estimated-cost ceiling per composition |
| `TUIQIAO_CANDIDATES` | `3` | conceptions drafted per poem (1–8) |
| `TUIQIAO_MAX_REVISIONS` | `2` | revision rounds per candidate (0–5) |
| `TUIQIAO_LLM_MAX_RETRIES` | `4` | SDK retries on 429, 5xx and connection errors |
| `TUIQIAO_LLM_TIMEOUT` | `600` | per-request timeout in seconds |
| `TUIQIAO_HERMES_ROOT` | auto | a CNPoetry-Hermes checkout (default: `vendor/CNPoetry-Hermes`) |
| `TUIQIAO_CACHE_DIR` | `~/.cache/tuiqiao` | derived indexes (about 20 MB) |
| `TUIQIAO_RUN_LOG_DIR` | — | if set, each composition run is appended there as JSONL |
| `TUIQIAO_SERVER_TOKEN` | — | bearer token for the HTTP API; required to bind beyond localhost |

Claude credentials are found the way the Anthropic SDK finds them:
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, a profile from `ant auth login`,
or workload-identity federation.

## Evaluation

`tuiqiao bench` scores the final poem itself, never what the pipeline says
about it. Here is the 28-case `core` suite on the **offline** engine, at this
commit:

| | |
|---|---|
| completed · valid · constraints met | 28/28 · 100% · 100% |
| mean verifier score · originality | 0.969 · 0.976 |
| target mood in the analyzer's top 3 | 89.3% (top 1: 57.1%) |
| lines shared between poems · distinct bigrams | 0.0% · 0.664 |
| latency p50 / p95 | 0.8 s / 1.7 s |

These numbers show that the machinery works: every form, constraint and
check holds end to end. They do **not** show that the poems are good. The
offline engine is a constrained bigram search, and the atmosphere metrics are
partly circular, because the loop steers toward the analyzer that scores it.
Claude-backend results are not published yet: the environment this was built
in had no API credentials. Measure them on your own account with
`tuiqiao bench --suite core --yes --budget 1.00 --judge`. The `--judge` flag
adds a blind model judge of atmosphere. See
[docs/EVALUATION.md](docs/EVALUATION.md).

## Design decisions

- **Code checks, the model judges.** Prosody, rhyme, originality and
  constraints are verified deterministically, so the same poem always gets
  the same report. The model's revisions are accepted only when that report
  improves.
- **A hand-written tool loop on the Messages API.** The loop needs four
  things a generic runner or a hosted agent does not give it:
  - malformed or truncated tool input is answered with an error and never
    executed;
  - the budget is checked before every model call;
  - the composer's own stage events stream through to the UI;
  - the same loop runs offline.

  The tools are in-process lookups against local indexes, so a hosted
  sandbox would add little. Claude Managed Agents remains an option for a
  hosted deployment, through the MCP server.
- **One request, two views.** Every model call is an `LLMRequest` that
  carries both the prompt and the same task as structured data. Claude reads
  the prompt; the offline engine acts on the data. Tests, benchmarks and
  offline use therefore run the production code path.
- **Current Claude API practice.**
  - The default model is `claude-opus-5-5`, with adaptive thinking and
    `effort` set per role; no sampling parameters, no prefill.
  - Structured outputs, re-validated locally.
  - Strict tools with eager input streaming; inputs are validated before
    they run.
  - Prompt caching on the run's research dossier.
  - Every request streams.
  - The refusal stop reason is checked before any content is read.
  - Server-side refusal fallbacks are **on by default**;
    `TUIQIAO_FALLBACKS=off` turns them off.
- **Evidence first.** Lines are quoted only when they exist in the corpus,
  and they carry their `poem_id`. Exemplars stored in the atlas are verified
  against the corpus at run time.
- **Uncertainty is shown, never hidden.** A character with two readings is
  never reported as an error. The verifier gives its evidence instead, for
  example 「看」: two readings; 平 in 83% of 220 corpus uses.
- **Secure by default.**
  - The server binds to localhost unless a token is set.
  - Every studio asset has a strict Content-Security-Policy, and the studio
    never uses `innerHTML`.
  - The cache contains no pickle.
  - Every boundary validates its input against a schema.
  - The core needs only the standard library.

## Limitations

- **Offline poems are not literature.** The deterministic engine produces
  form-correct but often meaningless lines, such as 「谁家子有长安可」 or
  「长江上帝」. Literary quality needs Claude.
- **The mood analyzer is coarse.** It is a transparent lexical heuristic:
  - top-3 accuracy is 54.9% on the atlas's own exemplar lines, and that test
    is in-sample;
  - it never places 典雅, 精神 or 超诣 in its top 3;
  - it cannot see atmosphere carried by syntax or allusion.
- **Tone evidence has a long tail.** Readings through a semantic variant are
  weak and are never used to report an error. A few rare characters remain
  无考.
- **Rhyme follows the classical systems only:** 平水韵 for 近体, 词林正韵 for
  词 and 古风. 中华新韵 (modern rhyme) is not supported.
- **Quotation is limited to the corpus.** Its 26,720 poems are a
  substantial but partial sample of the canon. A famous line missing from the
  corpus cannot be cited, and so it is not quoted.
- **The 韵部声情 table is an unverified traditional characterisation.** It
  serves only as a weak prior.
- **The HTTP server is built for local or small-team use** (standard-library
  `ThreadingHTTPServer`, at most 4 long calls at once). It is not meant to
  face the internet directly.

## Project layout

```text
tuiqiao/
  agent/        PoetAgent (tool-use loop), tool registry, offline intent router
  compose/      the 推敲 loop, prompts, JSON schemas, research, LocalPoet
  verify/       verifier, prosody per form family, substitution hints, reports
  knowledge/    Hermes adapter, tones, rhymes, originality index, bigrams, corpus stats, cache
  poetics/      forms and ci-tune parser, mood atlas, analyzer; data/ (moods, axes, 人间词话)
  retrieval/    library hub, exemplars, corpus mood index, diction palette, poet fingerprints
  llm/          Claude (Anthropic SDK), offline and scripted backends, schema validator, prices
  server/       HTTP API and studio (static/), MCP server
  eval/         bench and suites
  cli.py        the `tuiqiao` command
vendor/CNPoetry-Hermes/   corpus, Guangyun, ci patterns, lexicon (git submodule)
tests/          tests (no network; Claude is mocked at the transport)
tools/          data build scripts (Unihan glyph variants)
docs/           architecture, moods, interfaces, evaluation, screenshots
```

## Development

```bash
make install     # pip install -e ".[claude,dev]"
make bootstrap   # submodule + corpus + indexes
make check       # ruff, mypy, pytest
make smoke       # four offline compositions, as in CI
make bench       # the offline core, analyzer and retrieval suites → runs/
```

CI runs lint, type checks, the full test suite and the smoke bench on Python
3.10 and 3.13. The Claude provider is tested against a mock transport, so no
credentials are needed.

## Data and licences

Tuiqiao's code and editorial data are MIT-licensed ([LICENSE](LICENSE)). The
corpus and reference tables come from
[CNPoetry-Hermes](https://github.com/psknlr/CNPoetry-Hermes) and keep their
own licences:
- chinese-poetry: MIT;
- the ytenx *Guangyun* tables;
- 龙榆生《唐宋词格律》 digitisation: AGPL-3.0;
- OpenCC: Apache-2.0.

The 《二十四诗品》 and 《人间词话》 texts are public domain, from Wikisource.
The glyph-variant table derives from Unicode's Unihan database (Unicode
License v3). Details are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## 中文说明

**推敲**得名于贾岛「推」「敲」之辨。本项目把这种斟酌变成一条可检验的工程回路：
- 以 26,720 首古典诗词为检索依据；
- 以确定性程序校验每一个平仄、韵脚与字句出处；
- 由语言模型（Claude）立意、起草、修改、评审；
- 意境依《二十四诗品》，法度依《人间词话》。

### 能做什么

- **多体裁、多意境。**
  - 体裁：五绝、七绝、五律、七律，五古、七古，对联，现代诗，以及龙榆生《唐宋词格律》全部 153 个词牌。
  - 意境：可指定二十四诗品之一；也可写「苍凉而空灵」一类复合说法、英文词（wistful）、显式权重（`雄浑:0.7,悲慨:0.3`），或直接描述氛围。
- **先检索，后创作（RAG）。** 每次创作先生成一份研究档案：
  - 按意境、题材、体裁挑选的范例；
  - 逐字核验过、附 `poem_id` 的名句；
  - 从最接近目标意境的诗作中挖掘、并标注平仄的意象词汇；
  - 适用的《人间词话》条目。
- **先校验，再推敲。** 确定性校验器逐项检查：
  - 逐字平仄，并承认常见拗救；
  - 平水韵或词林正韵的用韵；
  - 结构、重字、代字；
  - 藏头，以及必用字和禁用字；
  - 与语料的字句重合。

  问题连同「第几句第几字」的定位和合乎平仄的可换字反馈给模型；只有校验结果确实变好的修改才被采纳。
- **以王国维的眼光评审。** 评审环节用「隔与不隔」「着一字而境界全出」「有我之境与无我之境」等问题为候选稿排序，择优后再润色。
- **会用工具，也是工具。** 13 个工具（创作、校验、平仄、韵部、词谱、意境、范例、检索、诗人风格、原创性检查）同时供 Claude 的智能体回路、MCP 客户端和 HTTP 接口使用。
- **出处可查。** 每首作品附出处卡和【创作声明】，声明其为今人借助人工智能创作的拟作，绝不托名古人。
- **可离线运行。** 没有模型时，确定性引擎跑同一条回路，供测试、评测和查询工具使用。它写出的诗合律，但谈不上文学性。

### 工作流程

见上方流程图：解题 → 检索 → 立意（默认 3 个）→ 起草 → 校验 ⇄ 推敲修改 → 词话评审 → 择优 → 润色 → 定稿、出处、创作声明。凡能检验的（平仄、韵、结构、原创性、约束、引文）都交给确定性程序；需要判断的（立意、措辞、评审）交给模型。详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

### 快速开始

```bash
git clone --recurse-submodules https://github.com/psknlr/CNPoetry-App.git
cd CNPoetry-App
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[claude]"
tuiqiao bootstrap        # 首次运行：构建语料与索引，约一分钟
tuiqiao compose "写一首秋夜怀友的七绝，要空灵一些" --backend local   # 离线试用
```

使用 Claude 写作：先用 Anthropic 命令行工具登录（在浏览器中登录 Claude Console 账号），或设置 API 密钥。

```bash
ant auth login           # 或设置 ANTHROPIC_API_KEY
tuiqiao doctor           # 应显示 backend auto → claude
tuiqiao compose "填一阕浣溪沙，写春日庭院，纤秾" --trace
tuiqiao serve            # 创作台：http://127.0.0.1:8765
claude mcp add tuiqiao -- tuiqiao mcp   # 在 Claude Code 中使用这些工具
```

### 意境图谱

二十四诗品见上表。每一品都落实为以下几项：
- 八轴取向：冷暖、晦明、静动、细阔、柔刚、淡浓、悲欢、尘逸；
- 意象色板、炼字、技法、所忌；
- 有我或无我；
- 经语料核验的名句。

此外收录 34 个复合意境（沉郁、婉约、苍凉、空灵、禅意……）和 37 个英文词。司空图原文逐字取自维基文库，其余诠释为本项目编者所作，不作引文。意境分析器是可解释的词汇启发式：在图谱自带的名句上，前三命中率为 54.9%（随机为 12.5%），对典雅、精神、超诣三品基本识别不出。详见 [docs/MOODS.md](docs/MOODS.md)。

### 接口与配置

接口有命令行、网页创作台（创作、对话、校验、意境）、HTTP 接口（支持 SSE 流式）、MCP 服务和 Python API，见 [docs/INTERFACES.md](docs/INTERFACES.md)。所有配置都是环境变量，见上方 [Configuration](#configuration) 表。默认模型为 `claude-opus-5-5`，各环节的 effort 分别设置：解题 low，立意、评审 medium，起草、修改 high。服务端拒答回退默认开启，设 `TUIQIAO_FALLBACKS=off` 可关闭。

### 评测

离线引擎跑 28 例核心测试集的结果：
- 全部完成，合律率 100%，约束满足率 100%；
- 平均综合分 0.969，原创性 0.976；
- 目标意境进入分析器前三的比例为 89.3%。

这些数字说明整套机制可靠，但**不说明诗写得好**：离线引擎只是受约束的二元组搜索；而且回路朝分析器优化、又由同一分析器打分，意境指标有循环之嫌。Claude 后端的成绩尚未公布，因为开发环境没有 API 凭据。可用 `tuiqiao bench --suite core --yes --budget 1.00 --judge` 自行测量，其中 `--judge` 加入盲评。详见 [docs/EVALUATION.md](docs/EVALUATION.md)。

### 局限

- 离线作品不是文学，例如「谁家子有长安可」「长江上帝」。
- 意境分析器较粗，并且是在样本内测得的成绩。
- 经语义异体字推得的读音只作弱证据；少数僻字仍为「无考」。
- 仅支持平水韵与词林正韵，不支持中华新韵。
- 引文以语料为限：语料没有收录的名句不会被引用。
- 韵部声情之说未经原书核验，仅作择韵时的弱参考。
- HTTP 服务面向本机或小团队，不宜直接暴露在公网上。

### 数据与许可

代码与编者数据以 MIT 许可发布。语料与韵书数据来自 [CNPoetry-Hermes](https://github.com/psknlr/CNPoetry-Hermes)，各自保留原有许可：
- chinese-poetry：MIT；
- 韵典网《广韵》整理数据；
- 龙榆生《唐宋词格律》数字化：AGPL-3.0；
- OpenCC：Apache-2.0。

《二十四诗品》《人间词话》取自维基文库，属公有领域。异体字表取自 Unicode Unihan，适用 Unicode License v3。详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
