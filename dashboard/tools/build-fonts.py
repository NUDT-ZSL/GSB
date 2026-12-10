#!/usr/bin/env python3
"""按语种与字重生成 4 个字体分片（woff2）。

分片命名：{zh|en}-{regular|bold}.woff2
首屏只声明并加载界面实际使用的分片；无关语种/字重不会在首屏发起请求。
"""
import json
import os
import sys

from fontTools import subset
from fontTools.ttLib import TTCollection

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "generated", "fonts", "font-config.json")
OUT_DIR = os.path.join(ROOT, "generated", "fonts")


def load_font(path: str):
    if path.lower().endswith(".ttc"):
        return TTCollection(path, lazy=False).fonts[0]
    return subset.load_font(path, subset.Options())


def main() -> int:
    with open(CONFIG, encoding="utf-8") as fh:
        config = json.load(fh)

    os.makedirs(OUT_DIR, exist_ok=True)
    for name, spec in config["subsets"].items():
        source = config["sources"][spec["source"]]
        # 子集化会原地裁剪字形，每个分片独立加载，避免字符集互相污染。
        font = load_font(source)

        options = subset.Options()
        options.flavor = "woff2"
        options.with_zopfli = False
        options.desubroutinize = True
        options.name_IDs = ["*"]
        options.notdef_outline = True
        options.recalc_bounds = True
        options.drop_tables += ["GSUB", "GPOS", "kern"]

        subsetter = subset.Subsetter(options=options)
        subsetter.populate(text=spec["text"])
        subsetter.subset(font)

        out_path = os.path.join(OUT_DIR, f"{name}.woff2")
        subset.save_font(font, out_path, options)
        size = os.path.getsize(out_path)
        print(f"[font] {name}.woff2 {size} bytes")

    return 0


if __name__ == "__main__":
    sys.exit(main())
