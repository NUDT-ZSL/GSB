"""命令行入口：运行单组预设、矩阵三轮复算或规模资源压测。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .ledger import load_summary, readback_page
from .presets import (
    ALL_PRESETS, MATRIX_PRESETS, MAX_SCALE_PRESET,
    MIN_SCALE_PRESET, get_preset,
)
from .runner import execute
from .rng import stable_fingerprint


def _print_verdict(artifacts) -> None:
    v = artifacts.verdict
    print(f"[{v.config_name}] 可交付={v.deliverable} 边界={v.edge_flags}")
    for check in v.checks:
        flag = "PASS" if check.passed else "FAIL"
        print(f"  {flag} {check.name}: {check.detail}")
    print(f"  耗时={artifacts.resource.elapsed_seconds:.3f}s "
          f"峰值RSS={artifacts.resource.peak_rss_bytes / 1024**2:.1f}MB")


def cmd_run(args) -> None:
    cfg = get_preset(args.preset)
    artifacts = execute(cfg, Path(args.out) / cfg.name)
    _print_verdict(artifacts)


def cmd_matrix(args) -> None:
    presets = MATRIX_PRESETS if args.scope == "matrix" else ALL_PRESETS
    base = Path(args.out)
    fingerprints: dict[str, list[int]] = {}
    failures = 0
    for round_index in range(args.rounds):
        for cfg in presets:
            artifacts = execute(cfg, base / f"round{round_index}" / cfg.name)
            summary = load_summary(artifacts.run_dir)
            digest = stable_fingerprint(json.dumps(
                summary, sort_keys=True, ensure_ascii=False
            ))
            fingerprints.setdefault(cfg.name, []).append(digest)
            if not artifacts.verdict.deliverable:
                failures += 1
            _print_verdict(artifacts)
    print("\n三轮逐字段一致性：")
    all_stable = True
    for name, digests in fingerprints.items():
        stable = len(set(digests)) == 1
        all_stable &= stable
        print(f"  {'SAME' if stable else 'DIFF'} {name} {[hex(d) for d in digests]}")
    print(f"\n裁决失败数={failures} 三轮完全一致={all_stable}")


def cmd_scale(args) -> None:
    from .runner import evaluate_resources
    from .metrics import measure
    from .corpus import build_corpus
    from .audit import audit_run
    from .ledger import save_run
    from .reference import run_reference
    from .trainer import run_microbatch_training

    base = Path(args.out)
    print("构建最小档语料并测量峰值 ...")
    with measure() as mini_resource:
        mini_corpus = build_corpus(MIN_SCALE_PRESET)
        mini_run = run_microbatch_training(mini_corpus)
        mini_ref = run_reference(mini_corpus)
        mini_verdict = audit_run(
            MIN_SCALE_PRESET, mini_corpus, mini_run, mini_ref
        )
        save_run(
            base / MIN_SCALE_PRESET.name, MIN_SCALE_PRESET, mini_corpus,
            mini_run, mini_ref, mini_verdict,
        )

    print("构建最大档（20 万页）语料（公共开销，不计入训练耗时比）...")
    with measure() as corpus_resource:
        max_corpus = build_corpus(MAX_SCALE_PRESET)

    print("参考与微批次训练分别计时（同一语料）...")
    with measure() as ref_resource:
        ref_run = run_reference(max_corpus)
    with measure() as micro_resource:
        micro_run = run_microbatch_training(max_corpus)

    max_verdict = audit_run(
        MAX_SCALE_PRESET, max_corpus, micro_run, ref_run
    )
    time_ratio = (
        micro_resource.elapsed_seconds / ref_resource.elapsed_seconds
    )
    evaluate_resources(
        time_ratio,
        micro_resource.peak_rss_bytes,
        mini_resource.peak_rss_bytes,
        max_verdict,
    )
    max_verdict.deliverable = all(c.passed for c in max_verdict.checks)
    save_run(
        base / MAX_SCALE_PRESET.name, MAX_SCALE_PRESET, max_corpus,
        micro_run, ref_run, max_verdict,
    )
    print(f"[{MAX_SCALE_PRESET.name}] 可交付={max_verdict.deliverable}")
    for check in max_verdict.checks:
        flag = "PASS" if check.passed else "FAIL"
        print(f"  {flag} {check.name}: {check.detail}")
    print(
        f"参考训练耗时={ref_resource.elapsed_seconds:.3f}s "
        f"微批次训练耗时={micro_resource.elapsed_seconds:.3f}s "
        f"训练耗时比={time_ratio:.3f}"
    )
    print(f"语料构建(公共)={corpus_resource.elapsed_seconds:.3f}s")
    print(
        f"最小档峰值RSS={mini_resource.peak_rss_bytes / 1024**2:.1f}MB "
        f"最大档峰值RSS={micro_resource.peak_rss_bytes / 1024**2:.1f}MB"
    )


def cmd_readback(args) -> None:
    print(json.dumps(readback_page(args.run_dir, int(args.page_id)),
                     ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="纸质老化训练复核")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="运行单个预设")
    p_run.add_argument("preset")
    p_run.add_argument("--out", default="artifacts/runs")
    p_run.set_defaults(func=cmd_run)

    p_matrix = sub.add_parser("matrix", help="多预设多轮确定性复算")
    p_matrix.add_argument("--rounds", type=int, default=3)
    p_matrix.add_argument("--scope", choices=["matrix", "all"], default="matrix")
    p_matrix.add_argument("--out", default="artifacts/runs")
    p_matrix.set_defaults(func=cmd_matrix)

    p_scale = sub.add_parser("scale", help="20 万页规模资源压测")
    p_scale.add_argument("--out", default="artifacts/runs")
    p_scale.set_defaults(func=cmd_scale)

    p_read = sub.add_parser("readback", help="按页回读账目")
    p_read.add_argument("run_dir")
    p_read.add_argument("page_id", type=int)
    p_read.set_defaults(func=cmd_readback)
    return parser


def main(argv=None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
