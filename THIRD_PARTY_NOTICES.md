# Third-party notices · 第三方数据与许可声明

Tuiqiao's code and its editorial data are released under the MIT licence
([LICENSE](LICENSE)). It relies on the material below, which keeps its own
terms. If you are a rights holder and object to how something is used here,
please open an issue and it will be adjusted or removed.

本项目代码与编者撰写的数据以 MIT 许可发布；以下第三方材料的版权与许可归各原始来源。
若来源方对使用方式有异议，请提 issue，我们会及时调整或移除。

## What ships where

| Where | Contents |
|---|---|
| The `cnpoetry-tuiqiao` package (wheel) | Tuiqiao's code; `tuiqiao/poetics/data/*.json` (mood atlas, axes, 人间词话 principles, 韵部声情); `tuiqiao/knowledge/data/*.json` (Unihan-derived glyph variants, readings supplement); the studio's static files |
| The `vendor/CNPoetry-Hermes` submodule (not in the wheel) | The poem corpus, the Guangyun tables, the ci-tune patterns and the OpenCC table, each under its own terms (section 1) |
| Your cache directory (`TUIQIAO_CACHE_DIR`, never distributed) | Indexes derived from the corpus at `tuiqiao bootstrap` time |

## 1. CNPoetry-Hermes (`vendor/CNPoetry-Hermes`)

- Source: <https://github.com/psknlr/CNPoetry-Hermes>, pinned as a git
  submodule (commit `7010cb3`).
- Licence: MIT for its code, as its `pyproject.toml` and README declare. The
  data it carries keeps the licences listed in its own
  [THIRD_PARTY_NOTICES.md](vendor/CNPoetry-Hermes/THIRD_PARTY_NOTICES.md).
  Tuiqiao reads these four sources from the checkout at run time:

| Source | Licence | Used for |
|---|---|---|
| [chinese-poetry](https://github.com/chinese-poetry/chinese-poetry) | MIT | the 26,720-poem corpus: retrieval, exemplars, verified quotations, the originality index, corpus usage statistics |
| 韵典网 ytenx 《广韵》 tables ([BYVoid/ytenx](https://github.com/BYVoid/ytenx)) | The *Guangyun* (1008) is in the public domain; use of the digitised table follows the ytenx repository's terms | 平仄, 平水韵 and 词林正韵 membership |
| 龙榆生《唐宋词格律》 digitisation (longyusheng.org open-source repository) | AGPL-3.0 for the digitisation | the 153 ci-tune patterns |
| [OpenCC](https://github.com/BYVoid/OpenCC) `TSCharacters.txt` | Apache-2.0 | traditional → simplified folding when matching text |

Tuiqiao does not copy the ci-tune data into its package. Anyone who
redistributes that data must meet AGPL-3.0.

## 2. 《二十四诗品》 — `tuiqiao/poetics/data/moods.json`

- Source: Wikisource, <https://zh.wikisource.org/wiki/二十四詩品>. Public
  domain ({{PD-old}}). Attribution to 司空图 is traditional and disputed.
- Each mood's `source_text` is copied verbatim from that edition (traditional
  characters). `source_text_simplified` is a machine fold kept for search
  only; it is not an edition.
- Everything else in the file is Tuiqiao's own interpretation, released under
  MIT, and is not quotation: gist, reading, axes, palette, diction, craft,
  avoid, stance, beauty, forms and blends. Exemplar lines are classical poems
  (public domain). They are verified against the corpus at run time and cited
  by `poem_id`; any line that cannot be verified is dropped.

## 3. 《人间词话》 — `tuiqiao/poetics/data/renjian.json`

- Source: Wikisource, <https://zh.wikisource.org/wiki/人間詞話>, including
  卷上, 卷下 and the 删稿. Public domain (王国维, 1877–1927).
- `text` is copied verbatim, with annotation marks removed. `principle`,
  `en` and `critic_question` are editorial summaries and operational
  questions (MIT), not quotation. Each 代字 entry cites the passage it comes
  from.

## 4. Unicode Han Database — `tuiqiao/knowledge/data/glyph_variants.json`

- Derived from `Unihan_Variants.txt` (Unihan 18.0.0) by
  `tools/build_glyph_variants.py`, using kTraditionalVariant,
  kSimplifiedVariant, kZVariant, kCompatibilityVariant,
  kJapaneseNewVariant and kJapaneseOldVariant (same character), plus
  kSemanticVariant and kSpecializedSemanticVariant (interchangeable
  characters, used only as weak evidence).
- © Unicode, Inc., distributed under the Unicode License v3 (full text at the
  end of this file).

## 5. Readings supplement — `tuiqiao/knowledge/data/readings_supplement.json`

- The *Guangyun* table above files some common characters only under
  Song-edition glyphs, for example 髙 for 高, 丗 for 世, 𥬇 for 笑 and 竒 for
  奇. The supplement maps 124 modern characters to the 反切 of their
  *Guangyun* 小韵, spelled exactly as the table spells it. The readings
  themselves are then taken from the table. Five further entries (探, 忘, 漫,
  間/间) restore standard readings the table lacks, each attested by its 反切.
- The mapping is editorial work (MIT). The readings are the table's.

## 6. 韵部声情 — `tuiqiao/poetics/data/yunbu_shengqing.json`

- A traditional characterisation of the 19 词林正韵 sections. Secondary
  sources usually trace it to 王易《词曲史·构律篇》, but it has not been
  checked against that book here. It is therefore never shown as a quotation
  (`source_verified: false`) and is used only as a weak prior when ranking
  rhyme choices. A rhyme the user names always takes precedence.

## 7. Optional Python dependency

- [`anthropic`](https://github.com/anthropics/anthropic-sdk-python), the
  official Anthropic Python SDK (MIT), installed with the `claude` extra.
  The core package has no runtime dependencies.

---

## Unicode License v3

```text
UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 1991-2026 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
```
