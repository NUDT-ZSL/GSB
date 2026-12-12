"""开发期工具：用环境中的 pypinyin 为种子语料汉字生成“单字默认读音”表。

生成结果 recitecore/data/base_pinyin.json 随包发布；核算内核与生成器运行时
只依赖标准库 + NumPy，不导入 pypinyin。
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from pypinyin import Style, pinyin  # type: ignore

from recitecore.corpus import SEEDS, CITATION_READINGS
from recitecore.rules_spec import RULES_DECLARATION
from recitecore.schema import han_chars


def main() -> None:
    chars: set[str] = set()
    for seed in SEEDS:
        for clause in seed["clauses"]:
            chars.update(han_chars(clause))
    neutral = RULES_DECLARATION["neutral_candidates"]["suffix_contexts"]
    for spec in neutral.values():
        for w in spec.get("neutral_words", []) + spec.get("exceptions", []):
            chars.update(han_chars(w))
    for ch in CITATION_READINGS:
        chars.add(ch)
    for ch in RULES_DECLARATION["entering_rhyme"]["char_readings"]:
        chars.add(ch)

    table: dict[str, list] = {}
    for ch in sorted(chars):
        if ch in CITATION_READINGS:
            table[ch] = CITATION_READINGS[ch]
            continue
        py = pinyin(ch, style=Style.TONE3, heteronym=False, errors="default")
        token = py[0][0] if py and py[0] else ch
        tone = 0
        if token and token[-1].isdigit():
            tone = int(token[-1])
            token = token[:-1]
        token = token.replace("ü", "v")
        table[ch] = [token, tone]

    out = pathlib.Path(__file__).resolve().parents[1] / "recitecore" / "data"
    out.mkdir(parents=True, exist_ok=True)
    (out / "base_pinyin.json").write_text(
        json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"wrote {len(table)} chars -> {out / 'base_pinyin.json'}")


if __name__ == "__main__":
    main()
