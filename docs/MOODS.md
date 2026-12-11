# The mood atlas · 意境图谱

Classical criticism has a precise vocabulary for atmosphere. Tuiqiao takes
two works as the backbone for writing *toward* an atmosphere:
- 《二十四诗品》, attributed to 司空图 (an attribution that scholars dispute),
  names twenty-four kinds of poetic atmosphere, each evoked in twelve
  four-character lines.
- 王国维《人间词话》 supplies craft principles and the questions a critic
  should ask.

Tuiqiao turns both into data that a model can follow and a program can
check: `tuiqiao/poetics/data/moods.json`, `axes.json` and `renjian.json`.

## The twenty-four moods

| # | 品 | English | id | Gist | Suggested forms |
|---|---|---|---|---|---|
| 1 | 雄浑 | Vast and Potent | `xionghun` | 内蕴充实的大力外化为浑然一体、包举万物的气象。 | 五律 七律 七古 念奴娇 水调歌头 |
| 2 | 冲淡 | Limpid Calm | `chongdan` | 心境冲和恬淡，语言平易而余味悠长。 | 五绝 五律 五古 |
| 3 | 纤秾 | Delicate Profusion | `xiannong` | 纤细而秾丽：春意繁盛，笔致细腻，生机流动。 | 七绝 浣溪沙 菩萨蛮 如梦令 |
| 4 | 沉著 | Steadfast Depth | `chenzhuo` | 情深而沉稳，不浮不躁，感慨压在平实景语之下。 | 五律 七律 |
| 5 | 高古 | Lofty Antiquity | `gaogu` | 超越时世的古朴高远，人物如隐者仙人，语言简古。 | 五古 五律 五绝 |
| 6 | 典雅 | Refined Elegance | `dianya` | 文人雅集的清雅从容：名物精致而不俗，语言端庄有书卷气。 | 七律 五律 浣溪沙 临江仙 |
| 7 | 洗炼 | Washed and Refined | `xilian` | 千锤百炼后的纯净：删尽芜杂，只留精华。 | 五绝 七绝 |
| 8 | 劲健 | Vigorous Strength | `jingjian` | 刚健运行、不息的力量：笔力遒劲，节奏紧凑。 | 五律 七绝 满江红 |
| 9 | 绮丽 | Ornate Splendour | `qili` | 华美而有神采：富贵气在精神，不在堆金砌玉。 | 七律 七绝 菩萨蛮 浣溪沙 |
| 10 | 自然 | Spontaneity | `ziran` | 不假雕琢，信手拈来皆成妙境。 | 五绝 七绝 五古 |
| 11 | 含蓄 | Reserve | `hanxu` | 不直说而意蕴无穷：言有尽而意无穷。 | 五绝 七绝 菩萨蛮 卜算子 |
| 12 | 豪放 | Heroic Abandon | `haofang` | 胸襟开阔、意气纵横，吞吐天地而不受拘束。 | 七古 七律 念奴娇 水调歌头 满江红 沁园春 |
| 13 | 精神 | Vital Spirit | `jingshen` | 生机勃发、神采焕然，拒绝暮气。 | 七绝 五绝 浣溪沙 |
| 14 | 缜密 | Close-woven | `zhenmi` | 构思细密、针脚绵密而不留痕迹。 | 七律 声声慢 雨霖铃 |
| 15 | 疏野 | Untrammelled Rusticity | `shuye` | 率性天真、不拘礼法的山野情趣。 | 五古 七绝 五律 |
| 16 | 清奇 | Pure Strangeness | `qingqi` | 清峻奇崛：景物清冷澄澈，构思出人意表。 | 五绝 五律 七绝 |
| 17 | 委曲 | Winding Indirection | `weiqu` | 曲折回环，意脉婉转，似往还回。 | 七律 蝶恋花 青玉案 雨霖铃 |
| 18 | 实境 | The Actual Scene | `shijing` | 即目所见、直书其事，语言直截而真切。 | 五绝 五律 七绝 |
| 19 | 悲慨 | Tragic Lament | `beikai` | 悲凉慷慨：感时伤世，英雄失路的郁勃之气。 | 七律 五律 满江红 永遇乐 |
| 20 | 形容 | Capturing the Spirit | `xingrong` | 描摹物象而得其神理，离形得似。 | 七绝 卜算子 咏物词 |
| 21 | 超诣 | Transcendent Reach | `chaoyi` | 超然物外、高妙入微：意境空灵，与俗相违。 | 五绝 五律 |
| 22 | 飘逸 | Drifting Freedom | `piaoyi` | 潇洒出尘、矫矫不群，如仙鹤孤云御风而行。 | 七古 七绝 水调歌头 |
| 23 | 旷达 | Broad-minded Detachment | `kuangda` | 看透人生短促而不悲戚，以开阔胸怀超越忧患。 | 七律 定风波 临江仙 水调歌头 |
| 24 | 流动 | Flowing Motion | `liudong` | 如水车运转、圆珠滚动，诗意流转无滞。 | 七绝 七古 歌行 |

## What a mood carries

Here is 冲淡 as an example. Only `source_text` is quotation; everything else
is Tuiqiao's interpretation, written to be actionable.

| Field | Example (冲淡) | Used by |
|---|---|---|
| `source_text` | 素處以默，妙機其微。飲之太和，獨鶴與飛。… (verbatim from Wikisource) | prompts, studio, `describe_mood` |
| `gist` / `reading` | 心境冲和恬淡… / 美在若有若无之间… | prompts, studio |
| `axes` | an 8-value target, e.g. 静 −0.7, 柔 −0.7, 淡 −0.9, 逸 +0.6 | analyzer, retrieval, adherence |
| `palette` | 白云 青山 闲云 孤鹤 修竹 清风 溪水 柴门 松风 … | drafting, palette, mood index |
| `diction` | 闲 淡 静 自 偶 坐 看 悠然 默 | drafting, mood index |
| `craft` | 语言平白如话，不用僻典；以寻常景物收束，意在言外 … | prompts, critic |
| `avoid` | 浓艳设色；强烈动词；直白的悲喜呼喊；密集用典 | prompts, critic |
| `stance` / `beauty` | 无我 / 优美 (人间词话 §3–4) | prompts |
| `forms` | 五绝 五律 五古 | choosing a form when none is given |
| `exemplars` | 行到水穷处，坐看云起时 (王维) … | verified against the corpus at run time, then cited by `poem_id` |

## The eight axes

`axes.json` defines eight bipolar axes, each with hand-built lists of words
for its two poles.

| Axis | Poles | Pole words (− / +) |
|---|---|---|
| temperature | 冷 ↔ 暖 | 30 / 23 |
| luminosity | 晦 ↔ 明 | 24 / 27 |
| motion | 静 ↔ 动 | 23 / 39 |
| scale | 细 ↔ 阔 | 36 / 46 |
| force | 柔 ↔ 刚 | 26 / 41 |
| ornament | 淡 ↔ 浓 | 20 / 36 |
| valence | 悲 ↔ 欢 | 42 / 29 |
| transcendence | 尘 ↔ 逸 | 28 / 36 |

A text is segmented by longest match, and each axis scores
`(pos − neg) / (pos + neg + 2)`, a value in (−1, 1). The `+2` damps short
texts. Every reading lists the words that produced it, which is what lets
the composition loop give feedback such as
「冷暖应偏冷，当前偏暖：春、暖」. Neutral words, such as place names and time
words, are recognised but never scored.

## Asking for a mood

`describe_mood`, `--mood`, the studio and the request parser all go through
`MoodAtlas.resolve`. It accepts:

- **A mood name**, in simplified or traditional characters (冲淡, 沖淡), its
  pinyin id (`chongdan`) or its English name.
- **A Chinese blend** (34): 沉郁 婉约 苍凉 空灵 禅意 萧瑟 清新 闲适 凄婉 恬淡
  壮阔 浪漫 清丽 奇崛 悠远 雅致 豪迈 孤寂 缠绵 雄奇 古朴 明快 苍茫 幽静 哀婉
  繁华 洒脱 悲壮 清冷 淡远 绮艳 质朴 飘渺 惆怅. For example, 空灵 = 超诣 0.6
  + 冲淡 0.4.
- **An English word** (37): serene, tranquil, calm, melancholy, melancholic,
  sad, grand, majestic, sublime, ethereal, zen, heroic, lush, desolate,
  bleak, nostalgic, romantic, elegant, rustic, carefree, lively, vibrant,
  austere, mysterious, bittersweet, tender, solemn, wistful, lonely, joyful,
  vigorous, flowing, natural, ornate, transcendent, free-spirited, tragic.
- **Explicit weights**: `雄浑:0.7, 悲慨:0.3`.
- **Anything else** is read by the analyzer as a description, and the two
  nearest moods are used.

Weights from every name and blend found in the request are summed. The
three strongest components are kept and renormalised. For example:

```console
$ tuiqiao moods 苍凉而空灵
意境：超诣37%＋雄浑31%＋悲慨31%
```

Here 苍凉 contributes 雄浑 and 悲慨 (0.5 each) and 空灵 contributes 超诣 0.6 and
冲淡 0.4. 冲淡 is the weakest and drops out. "melancholy, ethereal" resolves
to 超诣 37% + 含蓄 31% + 悲慨 31%.

## The analyzer and its limits

`tuiqiao/poetics/analyzer.py` reads a text on the eight axes, detects
imagery and emotion words (from the Hermes lexicon), and ranks the 24 moods.
It is deliberately a transparent heuristic: every number can be traced to
words. That makes it good at telling a model *what* to change. It also
limits it: an atmosphere carried by syntax, allusion or understatement,
rather than by vocabulary, escapes it.

Measured on the atlas's own 91 verified exemplar lines (`tuiqiao bench --suite analyzer`):

| Metric | Value | Chance |
|---|---|---|
| top-1 | 39.6% | 4.2% |
| top-3 | 54.9% | 12.5% |
| mean reciprocal rank | 0.510 | |

- **Weakest moods (top-3):** 典雅, 精神 and 超诣 at 0%, 含蓄 and 实境 at 25%.
- **Most frequent confusions:** 冲淡 read as 高古, and 沉著, 缜密 and 实境 read
  as 悲慨.
- **The result is optimistic.** The test is in-sample: the palettes were
  written with these canonical lines in mind, so the real figure is likely
  lower.

The analyzer is used in four places:
- for feedback during revision;
- for the corpus mood index;
- for the mood-adherence score, which is advisory and never blocks a poem;
- for the bench's atmosphere metrics. The loop optimises against the same
  analyzer, so read those metrics as a consistency check. The independent
  measure is the bench's blind model judge (`--judge`); see
  [EVALUATION.md](EVALUATION.md).

## Retrieval by mood

The corpus mood index stores, for every poem, the analyzer's 8-axis reading
and a lexical profile for each mood. Exemplar retrieval fuses three channels:
- that index;
- BM25 relevance to the theme;
- the verified seed lines.

The results are diversified with maximal marginal relevance. Here is what
mood-only retrieval returns at k = 6 (`tuiqiao bench --suite retrieval`):

| Measure | Value |
|---|---|
| moods whose results include one of their verified seed poems | 87.5% |
| share from curated anthologies (唐诗三百首, 宋词三百首, 千家诗, 水墨唐诗) | 54.9% |
| author variety (distinct authors / results) | 1.00 |
| share of 元曲 (left out unless 曲 is asked for) | 0% |

## 人间词话 principles

`renjian.json` holds 19 passages. Each has its verbatim text (from
Wikisource), an editorial summary and an operational `critic_question`. The
`uses` column says where each passage enters: the drafting prompt, the
critic, or the verifier.

| § | Heading | In short | Used by |
|---|---|---|---|
| 卷上 一 | 詞以「境界」爲最上 | Jingjie (a realised world) is the highest criterion | critic, prompt |
| 卷上 二 | 「造境」與「寫境」 | Imagined and observed worlds | prompt |
| 卷上 三 | 「有我之境」與「無我之境」 | Whether the poet's feeling colours the scene | prompt, critic |
| 卷上 四 | 「無我之境」優美，「有我之境」宏壯 | Stillness is beautiful; movement is sublime | prompt |
| 卷上 六 | 「喜怒哀樂」亦境界 | True scenes and true feelings both make a world | critic, prompt |
| 卷上 七 | 著一字而境界全出 | One right word brings the whole world out (闹, 弄) | critic, prompt |
| 卷上 八 | 「境界」大小不關優劣 | The scale of a world does not decide its quality | prompt |
| 卷上 三四 | 詞忌用替代字 | Avoid substitute words (桂华 for the moon) | critic, verifier |
| 卷上 四〇 | 「隔」與「不隔」之別 | Every line should be immediately present | critic, prompt |
| 卷上 四一 | 寫情、寫景之不「隔」 | Feeling and scene must both be unveiled | critic |
| 卷上 五六 | 大家之作，其所見者眞，所知者深 | Great poems move, open the eyes, sound unforced | critic, prompt |
| 卷上 五七 | 詩詞之道 | No flattery, no allusion-stacking, no ornament for its own sake | prompt |
| 卷上 六〇 | 「出入説」 | Enter life to write it; step out of it to see it | prompt |
| 卷下 一三 | 歡愉之辭難工，愁苦之言易巧 | Joy is hard to write well; take extra care | prompt |
| 卷下 一五 | 詩之景闊，詞之言長 | Shi favours broad scenes; ci, lingering feeling | prompt |
| 卷下 一七 | 借古人之境界爲我之境界 | Borrowing a predecessor's world needs one's own | prompt, verifier |
| 卷下 一八 | 一切景語皆情語 | All scene-language is feeling-language | prompt, critic |
| 卷下 二〇 | 詞家多以景寓情 | Lodge feeling in scenery | prompt |
| 卷下 五三 | 詞人之忠實 | Fidelity even to a blade of grass | critic |

The file also lists 14 代字 (substitute words) with their meanings and the
passage each comes from, for example 桂华 → 月 and 红雨 → 桃花. The verifier
flags them in a poem.

## 韵部声情

`yunbu_shengqing.json` gives a traditional characterisation of the 19
词林正韵 sections; 第一部 (东冬) is said to be 宽洪, broad and resonant, for example. The
claim is usually traced to 王易《词曲史》, but it has not been checked
against that book here (`source_verified: false`). It is never shown as a
quotation and serves only as a weak prior when ranking rhymes. A rhyme the
user names always wins.
