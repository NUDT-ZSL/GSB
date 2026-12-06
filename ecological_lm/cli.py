from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .batches import build_training_schedule
from .compare import (
    build_configuration_comparison,
    run_parallel_equivalence_checks,
    run_reproducibility_checks,
    run_resume_alignment_check,
    run_tp_gradient_check,
    write_acceptance_summary,
)
from .config import ensure_dir, project_root, read_json, write_json
from .data_gen import generate_bundle
from .data_validation import validate_bundle
from .deterministic import configure_determinism
from .model import create_initial_snapshot, load_initial_snapshot
from .tensor_parallel import run_tensor_parallel_training
from .tokenizer import DomainTokenizer
from .trainer import run_local_training


DEFAULT_SEED = 20261207


def _paths(args: argparse.Namespace) -> tuple[Path, Path]:
    root = Path(args.root) if args.root else project_root()
    data_dir = Path(args.data_dir) if args.data_dir else root / "data"
    artifact_dir = Path(args.artifact_dir) if args.artifact_dir else root / "artifacts"
    return data_dir, artifact_dir


def command_bootstrap(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir = _paths(args)
    configure_determinism(args.seed)
    ensure_dir(data_dir)
    ensure_dir(artifact_dir)
    summary = generate_bundle(
        data_dir,
        seed=args.seed,
        records_per_type=args.records_per_type,
        validation_per_type=args.validation_per_type,
    )
    write_json(artifact_dir / "data_generation.json", summary)
    model_config = read_json(data_dir / "configs" / "model_config.json")
    initial_checkpoint = create_initial_snapshot(
        model_config,
        data_dir / "snapshots",
        args.seed,
    )
    summary["initial_snapshot_hash"] = initial_checkpoint["state_hash"]
    print(
        f"generated corpus={summary['corpus_records']} validation={summary['validation_records']} "
        f"vocab={summary['vocab_size']} init={initial_checkpoint['state_hash'][:16]}"
    )
    return summary


def command_validate(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir = _paths(args)
    report = validate_bundle(data_dir, artifact_dir)
    print(
        f"validation status={report['status']} errors={report['error_count']} "
        f"corpus_records={report['corpus']['total_records']}"
    )
    return report


def command_prepare(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir = _paths(args)
    configure_determinism(args.seed)
    tokenizer = DomainTokenizer.load(
        data_dir / "configs" / "tokenizer_vocab.json",
        read_json(data_dir / "configs" / "model_config.json")["architecture"]["max_seq_len"],
    )
    schedule = build_training_schedule(data_dir, artifact_dir, tokenizer, args.seed)
    print(
        f"prepared updates={len(schedule['updates'])} order={schedule['sample_order_hash'][:16]} "
        f"curriculum_ok={schedule['curriculum']['all_within_tolerance']}"
    )
    return schedule


def _load_experiment_inputs(args: argparse.Namespace) -> tuple[Path, Path, dict, dict]:
    data_dir, artifact_dir = _paths(args)
    initial_checkpoint = load_initial_snapshot(data_dir / "snapshots" / "initial_model.pt")
    plans_file = read_json(data_dir / "configs" / "parallel_plans.json")
    return data_dir, artifact_dir, initial_checkpoint, plans_file


def command_train(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir, initial_checkpoint, plans_file = _load_experiment_inputs(args)
    plan = plans_file["plans"][args.plan]
    configure_determinism(args.seed)
    if int(plan["tensor_parallel"]) > 1:
        record = run_tensor_parallel_training(
            data_dir,
            artifact_dir,
            initial_checkpoint,
            plans_file,
            args.plan,
            args.seed,
            run_id=args.run_id,
            max_updates=args.max_updates,
            resume=args.resume,
        )
    else:
        record = run_local_training(
            data_dir,
            artifact_dir,
            initial_checkpoint,
            plans_file,
            args.plan,
            args.seed,
            run_id=args.run_id,
            max_updates=args.max_updates,
            resume=args.resume,
        )
    print(
        f"trained run={record['run_id']} plan={record['plan_name']} "
        f"status={record['status']} validation_loss={record['validation_metrics']['masked_lm_loss']:.6f} "
        f"term_coverage={record['validation_metrics']['vegetation_term_coverage']:.4f}"
    )
    return record


def command_train_all(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir, initial_checkpoint, plans_file = _load_experiment_inputs(args)
    configure_determinism(args.seed)
    records = {}
    for plan_name, plan in plans_file["plans"].items():
        started = time.perf_counter()
        if int(plan["tensor_parallel"]) > 1:
            record = run_tensor_parallel_training(
                data_dir,
                artifact_dir,
                initial_checkpoint,
                plans_file,
                plan_name,
                args.seed,
            )
        else:
            record = run_local_training(
                data_dir,
                artifact_dir,
                initial_checkpoint,
                plans_file,
                plan_name,
                args.seed,
            )
        records[plan_name] = record
        print(
            f"[{plan_name}] {(time.perf_counter() - started):.2f}s "
            f"loss={record['validation_metrics']['masked_lm_loss']:.6f} "
            f"coverage={record['validation_metrics']['vegetation_term_coverage']:.4f}"
        )
    return records


def command_verify(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir, initial_checkpoint, plans_file = _load_experiment_inputs(args)
    configure_determinism(args.seed)
    equivalence = run_parallel_equivalence_checks(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        steps=args.steps,
    )
    tp_report = run_tp_gradient_check(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        steps=args.steps,
    )
    resume = run_resume_alignment_check(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        split_at=args.steps,
    )
    reproducibility = run_reproducibility_checks(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        tp_steps=min(2, args.steps),
    )
    print(
        f"equivalence={equivalence['all_within_tolerance']} "
        f"tp={tp_report['all_within_tolerance']} "
        f"resume_bitwise={resume['bitwise_loss_alignment'] and resume['bitwise_final_state_alignment']} "
        f"repro={reproducibility['all_bitwise']}"
    )
    return {
        "equivalence": equivalence,
        "tensor_parallel": tp_report,
        "resume": resume,
        "reproducibility": reproducibility,
    }


def command_compare(args: argparse.Namespace) -> dict:
    data_dir, artifact_dir, initial_checkpoint, plans_file = _load_experiment_inputs(args)
    equivalence = read_json(artifact_dir / "baseline_equivalence.json")
    tp_report = read_json(artifact_dir / "tp_gradient_report.json")
    report = build_configuration_comparison(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        equivalence,
        tp_report,
        max_per_device_micro_batch=args.max_per_device_micro_batch,
    )
    print(
        f"recommendation_allowed={report['recommendation_allowed']} "
        f"recommended={report['recommendation'].get('plan_name')}"
    )
    return report


def command_all(args: argparse.Namespace) -> dict:
    started = time.perf_counter()
    print("== bootstrap ==")
    command_bootstrap(args)
    print("== validate ==")
    validation = command_validate(args)
    print("== prepare ==")
    command_prepare(args)
    print("== train all plans ==")
    command_train_all(args)
    print("== independent baseline and parallel equivalence ==")
    data_dir, artifact_dir, initial_checkpoint, plans_file = _load_experiment_inputs(args)
    equivalence = run_parallel_equivalence_checks(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        steps=args.steps,
    )
    print("== tensor parallel gradient report ==")
    tp_report = run_tp_gradient_check(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        steps=args.steps,
    )
    print("== checkpoint resume alignment ==")
    resume_report = run_resume_alignment_check(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        split_at=args.steps,
    )
    print("== same-configuration bitwise rerun ==")
    reproducibility = run_reproducibility_checks(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        tp_steps=min(2, args.steps),
    )
    print("== configuration comparison ==")
    comparison = build_configuration_comparison(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        args.seed,
        equivalence,
        tp_report,
        max_per_device_micro_batch=args.max_per_device_micro_batch,
    )
    acceptance = write_acceptance_summary(
        artifact_dir,
        validation,
        equivalence,
        tp_report,
        resume_report,
        reproducibility,
        comparison,
    )
    print(
        f"== done in {time.perf_counter() - started:.2f}s: "
        f"recommended={acceptance['recommended_plan']} overall_pass={acceptance['overall_pass']} =="
    )
    return acceptance


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ecological-lm",
        description="Reproducible ecological text transformer parallelism experiment",
    )
    parser.add_argument("--root", type=str, default=None)
    parser.add_argument("--data-dir", type=str, default=None)
    parser.add_argument("--artifact-dir", type=str, default=None)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def allow_global_after_command(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument("--root", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument("--data-dir", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        subparser.add_argument(
            "--artifact-dir",
            default=argparse.SUPPRESS,
            help=argparse.SUPPRESS,
        )
        subparser.add_argument("--seed", type=int, default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    bootstrap = subparsers.add_parser("bootstrap", help="generate fixed-seed corpus and model snapshot")
    allow_global_after_command(bootstrap)
    bootstrap.add_argument("--records-per-type", type=int, default=48)
    bootstrap.add_argument("--validation-per-type", type=int, default=16)
    bootstrap.set_defaults(func=command_bootstrap)

    validate_parser = subparsers.add_parser(
        "validate",
        help="validate corpus fields and summarize tokens",
    )
    allow_global_after_command(validate_parser)
    validate_parser.set_defaults(func=command_validate)

    prepare_parser = subparsers.add_parser("prepare", help="build the shared sample-order snapshot")
    allow_global_after_command(prepare_parser)
    prepare_parser.set_defaults(func=command_prepare)

    train = subparsers.add_parser("train", help="train one plan")
    allow_global_after_command(train)
    train.add_argument("--plan", required=True)
    train.add_argument("--run-id", default=None)
    train.add_argument("--max-updates", type=int, default=None)
    train.add_argument("--resume", action="store_true")
    train.set_defaults(func=command_train)

    train_all = subparsers.add_parser("train-all", help="train every configured plan")
    allow_global_after_command(train_all)
    train_all.set_defaults(func=command_train_all)

    verify = subparsers.add_parser("verify", help="run baseline, tensor-parallel, and resume checks")
    allow_global_after_command(verify)
    verify.add_argument("--steps", type=int, default=3)
    verify.set_defaults(func=command_verify)

    compare = subparsers.add_parser("compare", help="build recommendation report")
    allow_global_after_command(compare)
    compare.add_argument("--max-per-device-micro-batch", type=int, default=2)
    compare.set_defaults(func=command_compare)

    all_parser = subparsers.add_parser("all", help="run the complete experiment and acceptance checks")
    allow_global_after_command(all_parser)
    all_parser.add_argument("--records-per-type", type=int, default=48)
    all_parser.add_argument("--validation-per-type", type=int, default=16)
    all_parser.add_argument("--steps", type=int, default=3)
    all_parser.add_argument("--max-per-device-micro-batch", type=int, default=2)
    all_parser.set_defaults(func=command_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
