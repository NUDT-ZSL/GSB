from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import evaluation, generator, inspect_cli, pipeline, repro, training, validation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skillrag",
        description="Offline retrieval-augmented skill sample construction and causal LM training.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="generate synthetic corpus and ground truth")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", type=Path, default=Path("data"))

    build = sub.add_parser("build", help="extract, retrieve, weight and dedupe samples")
    build.add_argument("--data", type=Path, default=Path("data"))
    build.add_argument("--out", type=Path, default=Path("runs/seed42"))
    build.add_argument("--seed", type=int, default=42)
    build.add_argument("--top-k", type=int, default=6)
    build.add_argument("--max-evidence", type=int, default=2)
    build.add_argument("--coverage-threshold", type=float, default=0.5)
    build.add_argument("--similarity-weight", type=float, default=0.65)
    build.add_argument("--coverage-weight", type=float, default=0.35)

    train = sub.add_parser("train", help="train the NumPy causal LM")
    train.add_argument("--run", type=Path, default=Path("runs/seed42"))
    train.add_argument("--seed", type=int, default=42)
    train.add_argument("--steps", type=int, default=160)
    train.add_argument("--batch-size", type=int, default=8)
    train.add_argument("--accum-steps", type=int, default=2)
    train.add_argument("--lr", type=float, default=0.004)
    train.add_argument("--warmup-steps", type=int, default=12)
    train.add_argument("--max-len", type=int, default=208)
    train.add_argument("--d-model", type=int, default=32)
    train.add_argument("--d-hidden", type=int, default=64)
    train.add_argument("--checkpoint-every", type=int, default=20)

    ev = sub.add_parser("eval", help="held-out perplexity by skill category")
    ev.add_argument("--run", type=Path, default=Path("runs/seed42"))
    ev.add_argument("--checkpoint", type=Path, default=None)
    ev.add_argument("--max-len", type=int, default=208)

    val = sub.add_parser("validate", help="validate embedded truth, weights and provenance")
    val.add_argument("--data", type=Path, default=Path("data"))
    val.add_argument("--run", type=Path, default=Path("runs/seed42"))
    val.add_argument("--tolerance", type=float, default=1e-8)

    rep = sub.add_parser("repro", help="rebuild twice and compare artifacts")
    rep.add_argument("--data", type=Path, default=Path("data"))
    rep.add_argument("--seed", type=int, default=42)
    rep.add_argument("--top-k", type=int, default=6)
    rep.add_argument("--max-evidence", type=int, default=2)
    rep.add_argument("--coverage-threshold", type=float, default=0.5)
    rep.add_argument("--similarity-weight", type=float, default=0.65)
    rep.add_argument("--coverage-weight", type=float, default=0.35)
    rep.add_argument("--keep-dir", type=Path, default=None)

    ins = sub.add_parser("inspect", help="inspect a sample, skill or evidence snippet")
    ins.add_argument("--run", type=Path, default=Path("runs/seed42"))
    group = ins.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample-id", type=int)
    group.add_argument("--skill", type=str)
    group.add_argument("--evidence", type=int)
    ins.add_argument("--out", type=Path, default=None)

    allp = sub.add_parser("all", help="generate, build, train, evaluate, validate and repro")
    allp.add_argument("--seed", type=int, default=42)
    allp.add_argument("--data", type=Path, default=Path("data"))
    allp.add_argument("--run", type=Path, default=Path("runs/seed42"))
    allp.add_argument("--steps", type=int, default=160)
    allp.add_argument("--batch-size", type=int, default=8)
    allp.add_argument("--accum-steps", type=int, default=2)
    allp.add_argument("--lr", type=float, default=0.004)
    allp.add_argument("--warmup-steps", type=int, default=12)
    allp.add_argument("--checkpoint-every", type=int, default=20)
    return parser


def _all(args: argparse.Namespace) -> int:
    generator.generate(args.seed, args.data)
    pipeline.build_artifacts(args.data, args.run, seed=args.seed)
    training.train(
        args.run,
        seed=args.seed,
        steps=args.steps,
        batch_size=args.batch_size,
        accum_steps=args.accum_steps,
        base_lr=args.lr,
        warmup_steps=args.warmup_steps,
        checkpoint_every=args.checkpoint_every,
    )
    evaluation.evaluate_heldout(args.run)
    report = validation.validate_run(args.data, args.run)
    repro_report = repro.repro_check(
        args.data,
        seed=args.seed,
        report_path=Path.cwd() / "repro_report.json",
    )
    print(
        f"all_done validation={report['passed']} "
        f"repro={repro_report['all_identical']} run={args.run}"
    )
    return 0 if report["passed"] and repro_report["all_identical"] else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        return generator.main(["--seed", str(args.seed), "--out", str(args.out)])
    if args.command == "build":
        return pipeline.main(
            [
                "--data",
                str(args.data),
                "--out",
                str(args.out),
                "--seed",
                str(args.seed),
                "--top-k",
                str(args.top_k),
                "--max-evidence",
                str(args.max_evidence),
                "--coverage-threshold",
                str(args.coverage_threshold),
                "--similarity-weight",
                str(args.similarity_weight),
                "--coverage-weight",
                str(args.coverage_weight),
            ]
        )
    if args.command == "train":
        return training.main(
            [
                "--run",
                str(args.run),
                "--seed",
                str(args.seed),
                "--steps",
                str(args.steps),
                "--batch-size",
                str(args.batch_size),
                "--accum-steps",
                str(args.accum_steps),
                "--lr",
                str(args.lr),
                "--warmup-steps",
                str(args.warmup_steps),
                "--max-len",
                str(args.max_len),
                "--d-model",
                str(args.d_model),
                "--d-hidden",
                str(args.d_hidden),
                "--checkpoint-every",
                str(args.checkpoint_every),
            ]
        )
    if args.command == "eval":
        eval_argv = ["--run", str(args.run), "--max-len", str(args.max_len)]
        if args.checkpoint:
            eval_argv.extend(["--checkpoint", str(args.checkpoint)])
        return evaluation.main(eval_argv)
    if args.command == "validate":
        return validation.main(
            ["--data", str(args.data), "--run", str(args.run), "--tolerance", str(args.tolerance)]
        )
    if args.command == "repro":
        repro_argv = [
            "--data",
            str(args.data),
            "--seed",
            str(args.seed),
            "--top-k",
            str(args.top_k),
            "--max-evidence",
            str(args.max_evidence),
            "--coverage-threshold",
            str(args.coverage_threshold),
            "--similarity-weight",
            str(args.similarity_weight),
            "--coverage-weight",
            str(args.coverage_weight),
        ]
        if args.keep_dir:
            repro_argv.extend(["--keep-dir", str(args.keep_dir)])
        return repro.main(repro_argv)
    if args.command == "inspect":
        inspect_argv = ["--run", str(args.run)]
        if args.sample_id is not None:
            inspect_argv.extend(["--sample-id", str(args.sample_id)])
        elif args.skill is not None:
            inspect_argv.extend(["--skill", args.skill])
        else:
            inspect_argv.extend(["--evidence", str(args.evidence)])
        if args.out:
            inspect_argv.extend(["--out", str(args.out)])
        return inspect_cli.main(inspect_argv)
    if args.command == "all":
        return _all(args)
    raise SystemExit(f"unknown command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
