"""Command-line entry points for preparation, training, comparison, and inspection."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from .comparison import run_comparison_matrix
from .config import (
    DEFAULT_SEED,
    DEFAULT_VAL_FRACTION,
    PAIR_KEYS,
    dataset_manifest_path,
    results_dir,
    split_path,
)
from .generator import generate_dataset, load_records
from .inspection import write_inspection
from .persistence import ConfigStore
from .split import make_splits
from .tokenizer import build_tokenizer
from .training import config_id_for


def _parse_int_list(value: str) -> list[int]:
    values = [int(part.strip()) for part in value.split(",") if part.strip()]
    if not values:
        raise argparse.ArgumentTypeError("expected at least one integer")
    return values


def prepare(seed: int, workspace: Path | None, regions: int) -> dict[str, Any]:
    dataset = generate_dataset(seed=seed, workspace=workspace, regions=regions)
    records = load_records(seed, workspace)
    tokenizer = build_tokenizer(records, seed, workspace)
    split = make_splits(
        seed=seed,
        workspace=workspace,
        val_fraction=DEFAULT_VAL_FRACTION,
    )
    return {
        "dataset": dataset,
        "tokenizer_fingerprint": tokenizer.fingerprint,
        "vocab_size": tokenizer.vocab_size,
        "split": split,
    }


def _ensure_prepared(seed: int, workspace: Path | None, regions: int) -> None:
    if (
        not dataset_manifest_path(seed, workspace).exists()
        or not split_path(seed, workspace).exists()
    ):
        prepare(seed, workspace, regions)


def _print_comparison(
    table: dict[str, Any],
    recommendation: dict[str, Any],
    reused: list[dict[str, Any]],
) -> None:
    print("配置ID | 前缀长度 | 训练步数 | 分歧准确率 | 一致准确率 | 总体准确率")
    print("---|---|---:|---:|---:|---:")
    for row in table["rows"]:
        print(
            f"{row['config_id']} | {row['prefix_length']} | "
            f"{row['training_steps']} | {row['disagreement_accuracy']:.6f} | "
            f"{row['consistent_accuracy']:.6f} | {row['overall_accuracy']:.6f}"
        )
    print("")
    for pair in PAIR_KEYS:
        left, right = pair.split("__")
        values = " | ".join(
            f"{row[f'pair_{pair}_accuracy']:.6f}"
            for row in table["rows"]
        )
        print(f"易混类别对 {left} / {right}: {values}")
    print("")
    print(f"推荐状态: {recommendation['status']}")
    print(f"推荐配置: {recommendation['recommended_config_id']}")
    print(
        "分歧样本准确率变化: "
        f"{recommendation['recommended_vs_baseline']['disagreement_accuracy_delta']:+.6f}"
    )
    print(
        "一致样本准确率变化: "
        f"{recommendation['recommended_vs_baseline']['consistent_accuracy_delta']:+.6f}"
    )
    uncertain = recommendation["uncertain_pairs"]
    if uncertain:
        print("方向不确定的易混类别对: " + "、".join(item["display"] for item in uncertain))
    print(
        "配置复用: "
        + ", ".join(
            f"{item['config_id']}={item['reused_existing_record']}"
            for item in reused
        )
    )


def _resolve_config_id(args: argparse.Namespace) -> tuple[str, int, int, int]:
    if args.config_id is not None:
        match = re.fullmatch(
            r"seed-(\d+)-p(\d+)-s(\d+)",
            args.config_id,
        )
        if not match:
            raise ValueError(
                "config id must look like seed-20261208-p8-s60"
            )
        seed, prefix_length, steps = (
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
        )
        return args.config_id, seed, prefix_length, steps
    seed = args.seed
    config_id = config_id_for(seed, args.prefix_length, args.steps)
    return config_id, seed, args.prefix_length, args.steps


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="astroprefix",
        description="Reproducible metadata-prefix training for sky observation labels",
    )
    parser.add_argument("--workspace", type=Path, default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser(
        "prepare", help="generate deterministic samples, vocabulary, and split manifest"
    )
    prepare_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    prepare_parser.add_argument("--regions", type=int, default=60)

    train_parser = subparsers.add_parser(
        "train", help="train one or more prefix-length / step configurations"
    )
    train_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    train_parser.add_argument("--regions", type=int, default=60)
    train_parser.add_argument("--prefix-lengths", type=_parse_int_list, default=[4, 8, 16])
    train_parser.add_argument("--steps", type=_parse_int_list, default=[5, 10, 20])
    train_parser.add_argument("--batch-size", type=int, default=32)
    train_parser.add_argument("--learning-rate", type=float, default=0.008)
    train_parser.add_argument("--force", action="store_true")

    run_parser = subparsers.add_parser(
        "run", help="prepare data and execute the full comparison matrix"
    )
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--regions", type=int, default=60)
    run_parser.add_argument("--prefix-lengths", type=_parse_int_list, default=[4, 8, 16])
    run_parser.add_argument("--steps", type=_parse_int_list, default=[5, 10, 20])
    run_parser.add_argument("--batch-size", type=int, default=32)
    run_parser.add_argument("--learning-rate", type=float, default=0.008)
    run_parser.add_argument("--force", action="store_true")

    inspect_parser = subparsers.add_parser(
        "inspect", help="view misclassified held-out samples and training influences"
    )
    inspect_parser.add_argument("--config-id", type=str, default=None)
    inspect_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    inspect_parser.add_argument("--prefix-length", type=int, default=4)
    inspect_parser.add_argument("--steps", type=int, default=5)
    inspect_parser.add_argument(
        "--pool",
        choices=("disagreement", "consistent", "all"),
        default="disagreement",
    )
    inspect_parser.add_argument("--limit", type=int, default=20)
    inspect_parser.add_argument("--json", action="store_true")

    status_parser = subparsers.add_parser(
        "status", help="show persisted configuration versions"
    )
    status_parser.add_argument("--seed", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "prepare":
        summary = prepare(args.seed, args.workspace, args.regions)
        print(
            json.dumps(
                {
                    "seed": args.seed,
                    "dataset_sha256": summary["dataset"]["dataset_sha256"],
                    "record_count": summary["dataset"]["record_count"],
                    "vocab_size": summary["vocab_size"],
                    "tokenizer_fingerprint": summary["tokenizer_fingerprint"],
                    "split_id": summary["split"]["split_id"],
                    "train_count": summary["split"]["train"]["counts"]["total"],
                    "validation_count": summary["split"]["validation"]["counts"]["total"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command in ("train", "run"):
        if args.command == "run":
            prepare(args.seed, args.workspace, args.regions)
        else:
            _ensure_prepared(args.seed, args.workspace, args.regions)
        table, recommendation, reused = run_comparison_matrix(
            seed=args.seed,
            prefix_lengths=args.prefix_lengths,
            training_steps=args.steps,
            workspace=args.workspace,
            batch_size=args.batch_size,
            learning_rate=args.learning_rate,
            force=args.force,
        )
        _print_comparison(table, recommendation, reused)
        print("")
        print(f"对比表: {results_dir(args.workspace) / 'comparison.md'}")
        print(f"推荐结论: {results_dir(args.workspace) / 'recommendation.json'}")
        return 0

    if args.command == "inspect":
        config_id, seed, prefix_length, steps = _resolve_config_id(args)
        view, path = write_inspection(
            seed=seed,
            prefix_length=prefix_length,
            training_steps=steps,
            workspace=args.workspace,
            limit=args.limit,
            pool=args.pool,
        )
        if args.json:
            print(json.dumps(view, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(
                f"config={config_id} pool={args.pool} "
                f"misclassified={view['available_misclassification_count']}"
            )
            print("照片 | 天区 | 实际 -> 预测 | 置信度 | 前缀范数 | 最近影响样本")
            print("---|---|---|---:|---:|---")
            for item in view["misclassifications"]:
                influence_ids = ", ".join(
                    candidate["photo_id"]
                    for candidate in item["training_influences"][:3]
                )
                print(
                    f"{item['photo_id']} | {item['sky_region']} | "
                    f"{item['actual_display']} -> {item['predicted_display']} | "
                    f"{item['confidence']:.6f} | "
                    f"{item['prefix_encoding']['l2_norm']:.6f} | {influence_ids}"
                )
        print("")
        print(f"完整视图: {path}")
        return 0

    if args.command == "status":
        root = results_dir(args.workspace) / "configs"
        records = []
        if root.exists():
            for directory in sorted(root.iterdir()):
                if not directory.is_dir():
                    continue
                store = ConfigStore(directory.name, args.workspace)
                record = store.load_record()
                if record is None:
                    continue
                if args.seed is not None and record["config"]["seed"] != args.seed:
                    continue
                history_count = 0
                if store.history_path.exists():
                    history_count = sum(
                        1
                        for line in store.history_path.read_text(encoding="utf-8").splitlines()
                        if '"event": "superseded"' in line
                    )
                records.append(
                    {
                        "config_id": record["config_id"],
                        "version": record["record_version"],
                        "input_signature": record["input_signature"][:16],
                        "anomalies": record["training_audit"]["anomaly_count"],
                        "base_unchanged": record["base_model"]["unchanged"],
                        "prior_versions": history_count,
                    }
                )
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0

    parser.error(f"unsupported command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

