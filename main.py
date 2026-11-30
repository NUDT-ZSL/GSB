#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from realestate_kg.pipeline import run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(
        description="二手房文本实体、关系、知识图谱、冲突与评估流水线"
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="仓库根目录，默认取 main.py 所在目录",
    )
    parser.add_argument(
        "--texts",
        type=Path,
        default=None,
        help="输入文本 JSONL/JSON；默认读取 data/texts.jsonl",
    )
    parser.add_argument(
        "--annotations",
        type=Path,
        default=None,
        help="人工标注 JSON；默认读取 data/annotations.json",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="输出目录，默认 <base-dir>/output",
    )
    parser.add_argument(
        "--order",
        choices=("sorted", "input", "reverse", "shuffle"),
        default="sorted",
        help="读取时模拟的输入次序；流水线最终仍按 text_id 稳定排序",
    )
    parser.add_argument("--seed", type=int, default=0, help="shuffle 模式的随机种子")
    args = parser.parse_args()

    base_dir = args.base_dir.resolve()
    output_dir = (args.output_dir or (base_dir / "output")).resolve()

    def resolve_optional(path: Path | None) -> Path | None:
        if path is None:
            return None
        return path if path.is_absolute() else (base_dir / path).resolve()

    result = run_pipeline(
        base_dir,
        output_dir,
        texts_path=resolve_optional(args.texts),
        annotations_path=resolve_optional(args.annotations),
        order=args.order,
        seed=args.seed,
    )
    evaluation = result["evaluation"]
    print(
        "完成："
        f"{len(result['entities'])} 个实体，"
        f"{len(result['triples'])} 条聚合三元组，"
        f"{len(result['conflicts'])} 项冲突，"
        f"{len(result['warnings'])} 条告警"
    )
    print(
        "评估：实体 "
        f"P={evaluation['overall']['entity_recognition']['precision']:.4f} "
        f"R={evaluation['overall']['entity_recognition']['recall']:.4f} "
        f"F1={evaluation['overall']['entity_recognition']['f1']:.4f}；"
        "关系 "
        f"P={evaluation['overall']['relation_extraction']['precision']:.4f} "
        f"R={evaluation['overall']['relation_extraction']['recall']:.4f} "
        f"F1={evaluation['overall']['relation_extraction']['f1']:.4f}"
    )
    print(f"输出目录：{output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
