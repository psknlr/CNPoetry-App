# Interfaces

Tuiqiao offers the same capabilities through five front-ends:
- a command line;
- a web studio;
- an HTTP API with server-sent events;
- a Model Context Protocol server;
- a Python API.

All of them share one tool registry and one configuration, set through
environment variables (see the [README](../README.md#configuration)).

## Command line

The commands are listed below; `tuiqiao <command> --help` gives every
option. Most commands take `--json` for machine-readable output. The ones
that call a model take `--backend auto|claude|local`.

| Command | What it does | Example |
|---|---|---|
| `compose` | the full 推敲 loop | `tuiqiao compose "写一首秋夜怀友的七绝，要空灵一些"` |
| `check` | verify a poem (argument, `-f FILE` or stdin) | `tuiqiao check --form 五绝 "春眠不觉晓，…"` |
| `moods` | list the 24 moods, or resolve and describe a mood | `tuiqiao moods 苍凉而空灵` |
| `analyze` | read a text's atmosphere on the 8 axes | `tuiqiao analyze "大漠孤烟直，长河落日圆" --target 雄浑` |
| `search` | corpus search | `tuiqiao search 明月 故乡 --author 李白 -k 3` |
| `poem` | a corpus poem by id or title | `tuiqiao poem CNP_TANG300_00305` |
| `exemplars` | exemplars for a mood, theme and form | `tuiqiao exemplars --mood 冲淡 --form 五绝 -k 3` |
| `tones` | 平仄 of characters or a line | `tuiqiao tones 看` |
| `rhyme` | a 平水韵 rhyme or a 词林正韵 section | `tuiqiao rhyme 阳`, `tuiqiao rhyme 第七部` |
| `form` | a form's rules; no name gives the catalogue | `tuiqiao form 七律 --qishi 平起入韵`, `tuiqiao form 如梦令` |
| `poet` | a poet's style fingerprint | `tuiqiao poet 王维` |
| `ask` | one question to the agent | `tuiqiao ask "「看」字在诗中读平还是仄？"` |
| `chat` | an interactive session with the agent | `tuiqiao chat` |
| `serve` | the studio and HTTP API | `tuiqiao serve --port 8765` |
| `mcp` | the MCP server on stdio | `tuiqiao mcp` |
| `bench` | the evaluation bench ([EVALUATION.md](EVALUATION.md)) | `tuiqiao bench --suite smoke --backend local` |
| `doctor` | check the installation, credentials and corpus | `tuiqiao doctor` |
| `bootstrap` | build the corpus and indexes on first run | `tuiqiao bootstrap` |

### `compose` options

| Option | Meaning |
|---|---|
| `--form` | 五绝 七绝 五律 七律 五古 七古 对联 现代诗, or any of the 153 ci tunes (`tuiqiao form` lists them) |
| `--mood` | a mood, blend, English word, weights or description: `空灵`, `苍凉而雄浑`, `melancholy`, `雄浑:0.7,悲慨:0.3` |
| `--theme`, `--rhyme`, `--qishi` | theme; a 平水韵 rhyme such as `阳`; 平起/仄起 and 入韵/不入韵 |
| `--acrostic`, `--include`, `--avoid` | 藏头 characters; comma-separated words that must or must not appear |
| `--style-of` | a poet to learn from, e.g. `王维`. The poem is still declared as a contemporary work |
| `-n/--candidates`, `--revisions`, `--no-polish` | conceptions to draft (1–8), revision rounds (0–5), skip the final polish |
| `--lang zh\|en` | language of the explanation and declaration. The verifier's messages, and the offline engine's notes, are always in Chinese |
| `--budget` | estimated cost ceiling in US dollars for this run |
| `--seed` | seed for the offline engine |
| `--trace`, `-v`, `--json --full` | stages on stderr; candidates, sources and usage; the full result as JSON |

Anything stated in the prompt counts as well:
`tuiqiao compose "写一首藏头「春江花月」的七绝，押阳韵，不要用「愁」字"` sets the
acrostic, the rhyme and a forbidden word. An explicit option overrides the
prompt.

Exit codes are 0 for success, 1 for a failed verification (`check`), 2 for
invalid input, 3 for a model error and 4 when the corpus is unavailable.

## Web studio

`tuiqiao serve` serves the studio at <http://127.0.0.1:8765/>. It has four
views:

- **创作 Compose**: a request plus optional form, mood, rhyme and
  constraints. The stages stream live: brief, plan with evidence and
  palette, conceptions, every draft and revision with its verification,
  critique and selection. The finished poem has a vertical-text toggle, a
  tone grid and a provenance card.
- **对话 Chat**: the agent, showing each tool it calls.
- **校验 Verify**: paste a poem to get a per-character tone grid, rhyme
  marks, issues with suggested replacements, and scores.
- **意境 Moods**: the atlas. Each mood shows its source text, reading, axes,
  palette, craft notes and verified lines, with a button to compose in that
  mood.

When the server needs a token, the studio asks for it once and keeps it for
the browser session only.

## HTTP API

```bash
tuiqiao serve                         # http://127.0.0.1:8765
TUIQIAO_SERVER_TOKEN=change-me tuiqiao serve --host 0.0.0.0 --port 8765
```

The server binds to 127.0.0.1 by default. Binding to any other address
requires `TUIQIAO_SERVER_TOKEN`. Once a token is set, every `/api/` call
except `/api/health` needs `Authorization: Bearer <token>`.

| Method and path | Body | Answer |
|---|---|---|
| `GET /api/health` | | status, version, backend and per-role models, corpus |
| `GET /api/moods` | | the atlas |
| `GET /api/forms` | | the form catalogue |
| `GET /api/tools` | | the tool list with input schemas |
| `POST /api/compose` | a composition request (below) | the result; with `?stream=1`, events |
| `POST /api/chat` | `{"message": "…", "history": [...]}` | the agent's reply; with `?stream=1`, events |
| `POST /api/verify` | `verify_poem` arguments | the verification report |
| `POST /api/tools/{name}` | that tool's arguments | the tool's result |

A **composition request** takes the fields `prompt`, `theme`, `form`, `mood`,
`qishi`, `rhyme`, `variant`, `style_of`, `acrostic`, `include` (list), `avoid`
(list), `candidates`, `max_revisions`, `polish`, `lang`, `budget_usd` and
`seed`. Only `prompt` or `theme` is required.

```bash
curl -s localhost:8765/api/verify -H 'Content-Type: application/json' \
  -d '{"text": "风急天高猿啸哀，渚清沙白鸟飞回。无边落木萧萧下，不尽长江滚滚来。", "form": "七绝"}'
# {"ok": true, "passed": true, "summary": "七言绝句·仄起入韵；平水韵上平十灰：合格，…", "grid": [...], "issues": [...], …}

curl -s localhost:8765/api/tools/tone_lookup -H 'Content-Type: application/json' -d '{"text": "看"}'
# {"lines": [{"text": "看", "pattern": "平"}], "chars": [{"char": "看", "dictionary": "两读", "effective": "平",
#   "confidence": "usage-strong", "dict_tones": ["平", "去"], "p_ping": 0.833, "votes": 220}], "ok": true}

curl -s localhost:8765/api/chat -H 'Content-Type: application/json' -d '{"message": "「看」字在诗中读平还是仄？"}'
# {"text": "…", "tools": [{"name": "tone_lookup", …}], "messages": [...], "usage": {…}, …}
```

To continue a chat, send the reply's `messages` back as `history` with the
next message.

**Errors** come back as `{"error": {"code", "message", "details"?, "recoverable"?}}`:

| Status | When |
|---|---|
| 400 | invalid input (e.g. `UNKNOWN_FORM`, `INVALID_INPUT`) |
| 401 | missing or wrong token |
| 402 | the budget was exhausted |
| 404 | unknown path or tool (`UNKNOWN_TOOL`) |
| 413 | body over 256 KiB |
| 422 | the model declined the request |
| 429 | rate limited, or too many long calls at once |
| 502, 503 | model error; model or corpus unavailable |

### Server-sent events

Add `?stream=1`, or send `Accept: text/event-stream`, to `/api/compose` or
`/api/chat`. Each event arrives as `event: <type>` plus `data: <json>`.
A comment line (`: keepalive`) is sent every 15 seconds of silence. The
stream ends with `done`, whose data is the same JSON as the non-streaming
answer, or with `failed`, whose data is `{"status", "error"}`.

| Event | Data |
|---|---|
| `run` | `id`, `backend`, `request` |
| `stage` | `stage` (`brief`, `research`, `conceive`, `draft`, `critic`, `polish`), `status` (`start` or `done`) |
| `brief` | `brief`: the parsed request |
| `plan` | `plan`, `evidence` (exemplars and verified lines with `poem_id`), `palette`, `principles` |
| `conceptions` | `conceptions`: the K 立意 |
| `version` | `candidate`, `version`: a draft or revision with its verification and whether it was accepted |
| `critique` | the critic's reviews and ranking |
| `selected` | `candidate`, `scores` |
| `warning` | `message` and, where relevant, `candidate` and `code` |
| `llm` | one model call's role, label, usage, cost and stop reason |
| `result` | `result`: the composition result |
| `agent_step`, `tool_call`, `tool_result`, `answer` | the agent loop (chat). `compose` wraps the composer's events while `compose_poem` runs |

```bash
curl -sN 'localhost:8765/api/compose?stream=1' -H 'Content-Type: application/json' \
  -d '{"prompt": "写一首秋夜怀友的七绝，要空灵一些"}'
```

## MCP server

`tuiqiao mcp` speaks JSON-RPC 2.0 over stdio, one message per line. It
supports protocol versions 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05.

**Claude Code**:

```bash
claude mcp add tuiqiao -- tuiqiao mcp
```

**Claude Desktop** (`claude_desktop_config.json`). Use the full path to the
`tuiqiao` executable if it lives in a virtual environment:

```json
{
  "mcpServers": {
    "tuiqiao": { "command": "tuiqiao", "args": ["mcp"] }
  }
}
```

The server exposes:

- **Tools.** The 13 tools ([ARCHITECTURE.md](ARCHITECTURE.md#the-tools)),
  each with a title, annotations and an input schema. Results come back as
  text and as `structuredContent`. `compose_poem` sends
  `notifications/progress` when the client passes a `progressToken`.
- **Resources.** `tuiqiao://forms` (the catalogue), and
  `tuiqiao://moods/{mood}` for each of the 24 moods. The templates
  `tuiqiao://moods/{mood}` and `tuiqiao://forms/{form}` accept any mood
  request or form name.
- **Prompts.** `compose` (argument `request`) and `critique` (argument
  `poem`).

`compose_poem` uses the configured backend, so to compose with Claude
inside an MCP client, make credentials available to the server process.
Every other tool is deterministic and needs no model.

## Python API

```python
from tuiqiao.agent import PoetAgent
from tuiqiao.compose import Composer, CompositionRequest, compose
from tuiqiao.llm import get_llm

llm = get_llm("local")          # or get_llm("claude"); get_llm() follows TUIQIAO_LLM_BACKEND

result = compose("七绝，秋夜怀友，冲淡", llm=llm)
print(result.poem["text"])       # the poem
print(result.report["summary"])  # 七言绝句·…：合格，0处提醒，综合0.95
print(result.declaration)        # 【创作声明】…

# Explicit fields and a progress callback:
composer = Composer(llm=llm)
request = CompositionRequest(theme="秋夜怀友", form="浣溪沙", mood="婉约", avoid=["愁"])
result = composer.compose(request, on_event=lambda ev: print(ev["type"]))

# The agent keeps its own history:
agent = PoetAgent(llm=llm)
reply = agent.ask("「看」字在诗中读平还是仄？")
follow_up = agent.ask("那「思」呢？", history=reply.messages)
print(follow_up.text, [t.name for t in follow_up.tools])
```

Each tool can also be called directly:

```python
from tuiqiao.agent import ToolContext, call_tool

out = call_tool("verify_poem", {"text": "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。", "form": "五绝"},
                ToolContext())
print(out.ok, out.data["passed"], out.data["summary"])
```
