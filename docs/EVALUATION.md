# Evaluation

`tuiqiao bench` scores the *final poem itself*, never what the pipeline
claims about it. Every number below can be reproduced with one command, and
the offline numbers are deterministic.

## Suites

| Suite | Kind | What it covers |
|---|---|---|
| `core` | composition | 28 cases: each of the 24 moods once, across 五绝 七绝 五律 七律, nine ci tunes (浣溪沙 满江红 菩萨蛮 念奴娇 声声慢 蝶恋花 卜算子 水调歌头 定风波), 五古 七古, a couplet, a modern poem, an English request and a request given as explicit fields. Together they exercise every constraint: acrostic, include, avoid and rhyme |
| `smoke` | composition | four `core` cases (冲淡 五绝, 纤秾 浣溪沙, 精神 七绝 with an acrostic, a 春联); run in CI |
| `analyzer` | component | does the mood analyzer recognise the atmosphere of the atlas's 91 verified exemplar lines? |
| `retrieval` | component | what mood-only exemplar retrieval returns for each of the 24 moods |
| *path/to/suite.json* | composition | your own cases: `{"name": …, "cases": [{"id", "prompt" or "fields", "expect": {…}}]}` |

A case's `expect` may name a `form`, a target `mood` (atlas id), an
`acrostic`, words to `include` or `avoid`, and a `rhyme` (any character of
the required rhyme group).

## Metrics

Each metric is scored on the final text, as the bench run produces it.

| Metric | Definition |
|---|---|
| valid | the verifier reports no errors |
| constraints | form, mood, acrostic, include, avoid and rhyme each hold on the final text |
| overall | the verifier's weighted score (structure, prosody, rhyme, originality, mood, constraints) |
| adherence, rank | the analyzer's agreement with the target mood, and the target's rank among the 24 moods |
| originality | the verifier's score for verbatim overlap with the corpus (1.0 = nothing shared) |
| distinct-2 | distinct character bigrams ÷ all bigrams, across the suite's poems |
| shared lines | share of lines that appear in more than one poem of the run (template collapse) |
| judge (optional) | a separate model call sees only the poem and must pick its atmosphere from four options (chance 25%) |
| latency, calls, cost | wall time, model calls and estimated US dollars per case |

> **Read the atmosphere metrics as a consistency check.** The loop steers
> toward the analyzer that then scores the poem, so adherence and rank are
> partly circular. The blind judge (`--judge`) is the independent measure.
> It needs a model backend.

## Results: offline backend

These results come from this commit, run with `tuiqiao bench --suite core --backend local` on a
4-vCPU Linux container. No model is called.

```text
case                         form         ok  overall adher rank cons   ms      $
xionghun-qilv                七律           ✓   0.981   0.89    1 ok      1783  0.000
chongdan-wujue               五绝           ✓   0.960   0.82    1 ok       456  0.000
xiannong-huanxisha           词·浣溪沙        ✓   0.981   0.87    1 ok      1022  0.000
chenzhuo-wulv                五律           ✓   0.948   0.69    4 ok       755  0.000
gaogu-wugu                   五古           ✓   0.969   0.87    1 ok       767  0.000
dianya-qilv-rhyme            七律           ✓   0.981   0.89    1 ok      1423  0.000
xilian-qijue                 七绝           ✓   0.966   0.79    2 ok       757  0.000
jingjian-manjianghong        词·满江红        ✓   0.936   0.67    5 ok      1721  0.000
qili-pusaman                 词·菩萨蛮        ✓   0.983   0.96    1 ok      1125  0.000
ziran-wujue                  五绝           ✓   0.983   0.96    2 ok       439  0.000
hanxu-qijue-avoid            七绝           ✓   0.979   0.86    1 ok       727  0.000
haofang-niannujiao           词·念奴娇        ✓   0.978   0.90    1 ok      1542  0.000
jingshen-qijue-acrostic      七绝           ✓   0.967   0.78    2 ok       576  0.000
zhenmi-shengshengman         词·声声慢        ✓   0.964   0.79    2 ok      1693  0.000
shuye-wugu                   五古           ✓   0.969   0.86    2 ok       784  0.000
qingqi-wulv                  五律           ✓   0.981   0.92    1 ok       785  0.000
weiqu-dielianhua             词·蝶恋花        ✓   0.987   0.95    1 ok      1205  0.000
shijing-wujue                五绝           ✓   0.968   0.81    2 ok       419  0.000
beikai-qilv                  七律           ✓   0.959   0.81    1 ok      1229  0.000
xingrong-busuanzi            词·卜算子        ✓   0.982   0.89    1 ok       832  0.000
chaoyi-wulv                  五律           ✓   0.951   0.80    2 ok       721  0.000
piaoyi-shuidiaogetou         词·水调歌头       ✓   0.985   0.94    1 ok      1471  0.000
kuangda-dingfengbo           词·定风波        ✓   0.983   0.90    2 ok      1271  0.000
liudong-qigu                 七古           ✓   0.965   0.91    1 ok      1126  0.000
duilian-chunlian             对联           ✓   0.958   0.75    1 ok       424  0.000
modern-city-night            现代诗          ✓   0.956   0.87    1 ok       235  0.000
english-quatrain             七绝           ✓   0.954   0.60    7 ok       690  0.000
fields-wulv-xian             五律           ✓   0.947   0.68    2 ok       811  0.000
```

| Summary | Offline |
|---|---|
| cases completed | 28 / 28 |
| valid (no verifier errors) | 100% |
| constraints met | 100% (acrostic, avoid, form, include, mood and rhyme are each 100%) |
| mean overall | 0.969 |
| mean adherence / target in analyzer top-3 / top-1 | 0.837 / 89.3% / 57.1% |
| mean originality | 0.976 |
| distinct-2 / shared lines | 0.664 / 0.0% |
| latency p50 / p95 | 785 ms / 1,721 ms (depends on the machine and its load) |
| model calls / cost | 178 offline handler calls / $0 |

| Component suite | Result |
|---|---|
| analyzer (91 lines, in-sample) | top-1 39.6%, top-3 54.9%, MRR 0.510 (chance 4.2% / 12.5%). Weakest: 典雅, 精神, 超诣 0% top-3; 含蓄, 实境 25% |
| retrieval (24 moods, k = 6) | verified seed found for 87.5% of moods; 54.9% from curated anthologies; author variety 1.00; 元曲 0% |

### What these numbers do and do not show

- **They show the machinery works.** On the offline backend, every case runs
  end to end, every poem passes the verifier, every constraint holds, no
  line is copied from the corpus, and no line repeats across poems.
- **They do not show the poems are good.** The offline poet is a
  constrained bigram search. Its lines are form-correct, but often
  unidiomatic or nonsensical; 「长江上帝」 and 「谁家子有长安可」 are real
  examples. Literary quality comes from the Claude backend.
- **Claude results are not published yet.** The environment these docs
  were written in had no API credentials, so the numbers above do not cover
  Claude. Run the commands below to measure it on your own account.

## Running the bench with Claude

```bash
ant auth login        # or set ANTHROPIC_API_KEY
tuiqiao doctor        # backend should read: auto → claude
tuiqiao bench --suite smoke --yes --budget 1.00
tuiqiao bench --suite core --yes --budget 1.00 --judge --out runs/core-claude.json
```

- `--yes` is required for any composition suite on a paid backend. Without
  it the bench stops and prints roughly how many model calls the suite
  would make. With the defaults (three conceptions, up to two revision
  rounds each), a composition makes 7 to 13 calls: brief, conceive, three
  drafts, critic and polish, plus one per revision of a draft that still
  has errors or warnings.
- `--budget` caps the *estimated* cost of each composition, in US dollars.
  When the cap is reached, revision stops early and the case is flagged
  `budget_reached`.
- `--judge` adds the blind atmosphere judge: one extra call per poem.
- `--limit N` runs only the first N cases. `--seed` fixes the offline
  engine and the judge's option order.
- Every role's model and effort can be changed for an experiment, for
  example `TUIQIAO_EFFORT_DRAFT=xhigh` or `TUIQIAO_MODEL_CRITIC=…`. The
  report records the backend and configuration it ran with.

## The report

`--out` writes the full report as JSON: `suite`, `kind`, `tuiqiao` version,
`corpus` fingerprint, `seed`, `created`, `backend`, `summary`, `cases` and
`wall_s`. The summary holds the rates above, plus `by_form` breakdowns,
`errors_per_poem` and `warnings_per_poem`. Each case row includes the final
`text`, the per-check results, the analyzer's `read_as`, the number of model
calls and the cost.

Add `--json` to print the report to stdout instead of the table.
