"""Build ``tuiqiao/knowledge/data/glyph_variants.json`` from the Unicode Unihan database.

Usage::

    curl -O https://www.unicode.org/Public/UCD/latest/ucd/Unihan.zip
    python -I tools/build_glyph_variants.py Unihan.zip tuiqiao/knowledge/data/glyph_variants.json

The Guangyun table used for tones (via CNPoetry-Hermes) stores many characters
under historical glyph forms (髙 for 高, 乗 for 乘 …).  Two variant graphs
bridge modern input to those forms:

* ``same`` — the same character written differently (kTraditionalVariant,
  kSimplifiedVariant, kZVariant, kCompatibilityVariant, kJapaneseNewVariant,
  kJapaneseOldVariant): ~99.8 % tone-class agreement on pairs where both
  sides have readings;
* ``semantic`` — interchangeable characters (kSemanticVariant,
  kSpecializedSemanticVariant): ~95 % agreement, so only ever used as weak
  evidence.

kSpoofingVariant (visual confusables) is deliberately excluded.  The archive is
read in memory; nothing is extracted to disk.  Unihan is © Unicode, Inc.,
distributed under the Unicode License v3 (see THIRD_PARTY_NOTICES.md).
"""
from __future__ import annotations

import json
import re
import sys
import zipfile

SAME = {"kZVariant", "kCompatibilityVariant", "kTraditionalVariant", "kSimplifiedVariant",
        "kJapaneseNewVariant", "kJapaneseOldVariant"}
SEMANTIC = {"kSemanticVariant", "kSpecializedSemanticVariant"}
_CODE = re.compile(r"U\+([0-9A-F]{4,6})")
_MEMBER = re.compile(r"Unihan_[A-Za-z]+\.txt")


def build(src: str) -> dict:
    graphs = {"same": {}, "semantic": {}}
    version = ""
    with zipfile.ZipFile(src) as z:
        for name in z.namelist():
            if not _MEMBER.fullmatch(name):
                continue
            for raw in z.read(name).decode("utf-8").splitlines():
                if raw.startswith("# Unicode Version") and not version:
                    version = raw.split("Version", 1)[1].strip()
                if not raw.startswith("U+"):
                    continue
                parts = raw.split("\t")
                if len(parts) != 3:
                    continue
                field = parts[1]
                kind = "same" if field in SAME else ("semantic" if field in SEMANTIC else None)
                if kind is None:
                    continue
                a = chr(int(parts[0][2:], 16))
                for h in _CODE.findall(parts[2]):
                    b = chr(int(h, 16))
                    if a != b:
                        graphs[kind].setdefault(a, set()).add(b)
                        graphs[kind].setdefault(b, set()).add(a)
    return {
        "source": "Unicode Unihan database, Unihan_Variants.txt (" + (version or "unknown version") + ")",
        "url": "https://www.unicode.org/Public/UCD/latest/ucd/Unihan.zip",
        "license": "Unicode License v3 — see THIRD_PARTY_NOTICES.md",
        "fields": {"same": sorted(SAME), "semantic": sorted(SEMANTIC)},
        "same": {k: "".join(sorted(v)) for k, v in sorted(graphs["same"].items())},
        "semantic": {k: "".join(sorted(v)) for k, v in sorted(graphs["semantic"].items())},
    }


def main(argv: list) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    data = build(argv[1])
    with open(argv[2], "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        fh.write("\n")
    print(f"same: {len(data['same'])} chars, semantic: {len(data['semantic'])} chars → {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
