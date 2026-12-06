from __future__ import annotations

import argparse
import json
from dataclasses import fields

from .config import GeneratorConfig
from .ledger import query_ledger
from .pipeline import run_pipeline


def _build_config(args: argparse.Namespace) -> GeneratorConfig:
    values = vars(args)
    allowed = {field.name for field in fields(GeneratorConfig)}
    overrides = {key: value for key, value in values.items() if key in allowed and value is not None}
    return GeneratorConfig(**overrides)


def _print_headline(title: str) -> None:
    print(f"\n=== {title} ===")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline embedding-gradient chunked reduction workbench")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="generate samples, reduce gradients and export the ledger")
    for field in fields(GeneratorConfig):
        field_type = float if field.type == "float" else int
        run_p.add_argument(f"--{field.name}", type=field_type, default=None)
    run_p.add_argument("--out", default="output/workbench")

    query_p = sub.add_parser("query", help="look up ledger entries by embedding row and/or chunk")
    query_p.add_argument("--ledger", default="output/workbench")
    query_p.add_argument("--row", type=int)
    query_p.add_argument("--chunk")

    args = parser.parse_args(argv)
    if args.command == "query":
        print(json.dumps(query_ledger(args.ledger, args.row, args.chunk), indent=2, ensure_ascii=False))
        return 0

    cfg = _build_config(args)
    result = run_pipeline(cfg, args.out)
    bundle = result["bundle"]

    _print_headline("SAMPLE SUMMARY")
    summary = bundle["sample_summary"]
    print(
        f"samples={summary['num_samples']} tokens={summary['total_tokens']} "
        f"lengths[{summary['length_min']},{summary['length_max']}] "
        f"empty={summary['empty_samples']} singleton={summary['singleton_samples']}"
    )
    print(
        f"chunks={summary['total_chunks']} distinct_indices={summary['distinct_indices_used']} "
        f"wide_elements={summary['wide_token_elements']} ({summary['wide_element_ratio']:.4%})"
    )

    _print_headline("CHUNK INVENTORY")
    inventory = bundle["chunk_inventory"]
    print(f"total_chunks={inventory['total_chunks']} empty={inventory['empty_chunks']} singleton={inventory['singleton_chunks']}")

    _print_headline("REDUCTION TREE")
    shape = bundle["tree_shape"]
    print(f"leaf_count={shape['leaf_count']} levels={shape['levels']} nodes_per_level={shape['nodes_per_level']}")

    _print_headline("FP32 ELEMENTWISE CHECK VS NAIVE GATHER/SCATTER-ADD")
    check = bundle["gradient_comparison"]
    print(
        f"identical={check['elementwise_identical']} components={check['total_components']} "
        f"mismatches={check['mismatch_components']} max_abs_diff={check['max_absolute_difference']}"
    )
    merge_check = bundle["merge_comparison"]
    print(f"merge_counts_identical={merge_check['counts_identical']} cross_chunk_isolated={bundle['isolation']['isolated']}")

    _print_headline("FP16 (FP32 ACCUMULATION) ERROR PARTITION")
    low = bundle["low_precision"]
    print(f"band_totals={low['band_totals']}")
    print(f"saturation_events={len(low['saturation_events'])}")

    _print_headline("ORDER INVARIANCE")
    shuffle = bundle["shuffle"]
    print(f"{shuffle['conclusion']} shuffles={shuffle['num_shuffles']}")
    print(f"within_chunk_shuffle_stable={bundle['shuffle_merge']['within_chunk_shuffle_stable']}")

    _print_headline("LEDGER FILES")
    for name, path in result["paths"].items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
