"""Command-line entry points for the offline chemistry distillation lab."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .data import (
    DatasetValidationError,
    generate_dataset,
    load_dataset,
    save_dataset,
    validate_dataset_package,
    validate_run_id,
)
from .experiment import ExperimentConfig, run_experiment
from .persistence import (
    list_run_summaries,
    load_checkpoint,
    load_run_summary,
    prepare_run_directory,
    save_checkpoint,
    save_training_result,
)
from .trainer import TASKS, TrainingConfig, train_model


DEFAULT_ROOT = "artifacts/chemistry-distillation"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chem_distill",
        description="Offline synthetic chemistry instruction distillation diagnostics",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate fixed-seed samples and soft labels")
    generate.add_argument("--seed", type=int, default=20261207)
    generate.add_argument(
        "--output",
        default=f"{DEFAULT_ROOT}/dataset.json",
        help="destination JSON path",
    )
    generate.add_argument("--teacher-temperature", type=float, default=4.0)
    generate.add_argument("--phenomenon-train-count", type=int, default=600)
    generate.add_argument("--procedure-train-count", type=int, default=60)
    generate.add_argument("--phenomenon-heldout-count", type=int, default=240)
    generate.add_argument("--procedure-heldout-count", type=int, default=240)
    generate.add_argument("--max-len", type=int, default=48)
    generate.set_defaults(handler=_handle_generate)

    validate = subparsers.add_parser("validate", help="validate dataset fields and probability vectors")
    validate.add_argument("--dataset", required=True)
    validate.add_argument("--json", action="store_true", help="print the full validation report as JSON")
    validate.set_defaults(handler=_handle_validate)

    train = subparsers.add_parser("train", help="train and persist one configuration")
    train.add_argument("--dataset", required=True)
    train.add_argument("--output-dir", default=DEFAULT_ROOT)
    train.add_argument("--run-id", required=True)
    train.add_argument("--temperature", type=float, default=2.0)
    train.add_argument("--phenomenon-weight", type=float, default=1.0)
    train.add_argument("--procedure-weight", type=float, default=1.0)
    train.add_argument("--soft-weight", type=float, default=1.0)
    train.add_argument("--epochs", type=int, default=100)
    train.add_argument("--batch-size", type=int, default=24)
    train.add_argument("--learning-rate", type=float, default=0.005)
    train.add_argument("--max-grad-norm", type=float, default=5.0)
    train.add_argument("--embedding-dim", type=int, default=16)
    train.add_argument("--hidden-dim", type=int, default=16)
    train.add_argument("--checkpoint-interval", type=int, default=10)
    train.add_argument("--seed", type=int, default=20261207)
    train.add_argument(
        "--tasks",
        default=",".join(TASKS),
        help="comma-separated active tasks (phenomenon,procedure)",
    )
    train.add_argument(
        "--filter-invalid-train",
        action="store_true",
        help="exclude invalid training samples and report them; held-out errors remain fatal",
    )
    train.add_argument("--overwrite", action="store_true")
    train.set_defaults(handler=_handle_train)

    experiment = subparsers.add_parser(
        "experiment",
        help="run single-task baselines, temperature/weight matrix, and recommendation",
    )
    experiment.add_argument("--output-dir", default=DEFAULT_ROOT)
    experiment.add_argument("--dataset", default=None, help="use an existing validated dataset pack")
    experiment.add_argument("--seed", type=int, default=20261207)
    experiment.add_argument("--teacher-temperature", type=float, default=4.0)
    experiment.add_argument("--phenomenon-train-count", type=int, default=600)
    experiment.add_argument("--procedure-train-count", type=int, default=60)
    experiment.add_argument("--phenomenon-heldout-count", type=int, default=240)
    experiment.add_argument("--procedure-heldout-count", type=int, default=240)
    experiment.add_argument("--max-len", type=int, default=48)
    experiment.add_argument(
        "--temperatures",
        default="0.5,1,2,4,8",
        help="comma-separated distillation temperatures",
    )
    experiment.add_argument(
        "--weight-pairs",
        default="1:1,1:4,1:10,2:0.5",
        help="comma-separated phenomenon:procedure task-loss weight pairs; "
        "1:10 compensates the default 10:1 sample ratio",
    )
    experiment.add_argument("--epochs", type=int, default=100)
    experiment.add_argument("--batch-size", type=int, default=24)
    experiment.add_argument("--learning-rate", type=float, default=0.005)
    experiment.add_argument("--max-grad-norm", type=float, default=5.0)
    experiment.add_argument("--embedding-dim", type=int, default=16)
    experiment.add_argument("--hidden-dim", type=int, default=16)
    experiment.add_argument("--soft-weight", type=float, default=1.0)
    experiment.add_argument("--checkpoint-interval", type=int, default=10)
    experiment.add_argument("--baseline-temperature", type=float, default=2.0)
    experiment.add_argument("--baseline-soft-weight", type=float, default=1.0)
    experiment.add_argument(
        "--reference-temperature",
        type=float,
        default=1.0,
        help="natural 1:1 reference temperature used by the bias audit",
    )
    experiment.set_defaults(handler=_handle_experiment)

    show = subparsers.add_parser("show", help="review metrics and checkpoints by run id")
    show.add_argument("--output-dir", default=DEFAULT_ROOT)
    show.add_argument("--run-id", default=None)
    show.add_argument("--epoch", type=int, default=None)
    show.add_argument("--all", action="store_true", help="print every epoch")
    show.add_argument("--json", action="store_true")
    show.add_argument("--list", action="store_true", help="list available run ids")
    show.add_argument(
        "--verify-checkpoint",
        default=None,
        help="checkpoint path relative to the run directory, e.g. checkpoints/epoch_0060.npz",
    )
    show.add_argument(
        "--checkpoint-dataset",
        default=None,
        help="dataset pack used to rebuild vocabulary when verifying a checkpoint",
    )
    show.set_defaults(handler=_handle_show)
    return parser


def _handle_generate(args: argparse.Namespace) -> int:
    package = generate_dataset(
        args.seed,
        teacher_temperature=args.teacher_temperature,
        phenomenon_train_count=args.phenomenon_train_count,
        procedure_train_count=args.procedure_train_count,
        phenomenon_heldout_count=args.phenomenon_heldout_count,
        procedure_heldout_count=args.procedure_heldout_count,
        max_len=args.max_len,
    )
    path = save_dataset(package, args.output)
    from .data import load_dataset as _load

    bundle = _load(package)
    print(
        json.dumps(
            {
                "output": str(path),
                "dataset_id": bundle.dataset_id,
                "dataset_fingerprint": bundle.dataset_fingerprint,
                "counts": bundle.counts,
                "label_distributions": bundle.label_distributions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _handle_validate(args: argparse.Namespace) -> int:
    path = Path(args.dataset)
    with path.open("r", encoding="utf-8") as handle:
        package = json.load(handle)
    report = validate_dataset_package(package)
    if args.json:
        payload = {
            "dataset": str(path),
            "valid": report["valid"],
            "counts": report["counts"],
            "label_distributions": report["label_distributions"],
            "issues": report["issues"],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"dataset: {path}")
        print(f"valid: {report['valid']}")
        print(f"counts: {json.dumps(report['counts'], ensure_ascii=False)}")
        print(
            "label distributions: "
            + json.dumps(report["label_distributions"], ensure_ascii=False)
        )
        if report["issues"]:
            print("loading errors:")
            for issue in report["issues"]:
                print(f"  {issue['path']}: {issue['message']}")
        else:
            print("loading errors: none")
    return 0 if report["valid"] else 1


def _parse_tasks(value: str) -> tuple[str, ...]:
    tasks = tuple(part.strip() for part in value.split(",") if part.strip())
    if not tasks:
        raise ValueError("--tasks must contain at least one task")
    if any(task not in TASKS for task in tasks):
        raise ValueError(f"tasks must be among {TASKS}")
    return tasks


def _handle_train(args: argparse.Namespace) -> int:
    dataset_path = Path(args.dataset)
    bundle = load_dataset(
        dataset_path, filter_invalid_train=args.filter_invalid_train
    )
    if bundle.issues:
        print(
            json.dumps(
                {
                    "excluded_invalid_training_samples": len(bundle.issues),
                    "validation_issues": [issue.as_dict() for issue in bundle.issues],
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
    active_tasks = _parse_tasks(args.tasks)
    config = TrainingConfig(
        temperature=args.temperature,
        phenomenon_weight=args.phenomenon_weight,
        procedure_weight=args.procedure_weight,
        soft_weight=args.soft_weight,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        max_grad_norm=args.max_grad_norm,
        seed=args.seed,
        checkpoint_interval=args.checkpoint_interval,
        embedding_dim=args.embedding_dim,
        hidden_dim=args.hidden_dim,
        active_tasks=active_tasks,
    )
    run_id = validate_run_id(args.run_id)
    output_dir = Path(args.output_dir)
    run_dir = prepare_run_directory(output_dir, run_id, overwrite=args.overwrite)
    checkpoint_entries: list[dict[str, Any]] = []

    def checkpoint_callback(epoch, model, optimizer, history_entry):
        checkpoint_entries.append(
            save_checkpoint(
                run_dir,
                epoch,
                model,
                optimizer,
                history_entry,
                dataset_fingerprint=bundle.dataset_fingerprint,
                config=config.as_dict(),
            )
        )

    result = train_model(
        bundle,
        config,
        checkpoint_callback=checkpoint_callback,
    )
    summary = save_training_result(
        run_dir,
        run_id=run_id,
        kind="multitask" if len(active_tasks) > 1 else "single_task_baseline",
        bundle=bundle,
        result=result,
        dataset_path=str(dataset_path),
        checkpoint_entries=checkpoint_entries,
        extra={"role": "manual_training"},
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _parse_float_tuple(value: str) -> tuple[float, ...]:
    values = tuple(float(part.strip()) for part in value.split(",") if part.strip())
    if not values:
        raise ValueError("temperature list must not be empty")
    return values


def _parse_weight_pairs(value: str) -> tuple[tuple[float, float], ...]:
    pairs: list[tuple[float, float]] = []
    for item in value.split(","):
        if not item.strip():
            continue
        left, separator, right = item.partition(":")
        if not separator:
            raise ValueError("weight pairs must use phenomenon:procedure syntax")
        pairs.append((float(left), float(right)))
    if not pairs:
        raise ValueError("weight-pair list must not be empty")
    return tuple(pairs)


def _handle_experiment(args: argparse.Namespace) -> int:
    config = ExperimentConfig(
        seed=args.seed,
        output_dir=args.output_dir,
        dataset_path=args.dataset,
        teacher_temperature=args.teacher_temperature,
        phenomenon_train_count=args.phenomenon_train_count,
        procedure_train_count=args.procedure_train_count,
        phenomenon_heldout_count=args.phenomenon_heldout_count,
        procedure_heldout_count=args.procedure_heldout_count,
        max_len=args.max_len,
        temperatures=_parse_float_tuple(args.temperatures),
        weight_pairs=_parse_weight_pairs(args.weight_pairs),
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        max_grad_norm=args.max_grad_norm,
        embedding_dim=args.embedding_dim,
        hidden_dim=args.hidden_dim,
        soft_weight=args.soft_weight,
        checkpoint_interval=args.checkpoint_interval,
        baseline_temperature=args.baseline_temperature,
        baseline_soft_weight=args.baseline_soft_weight,
        reference_temperature=args.reference_temperature,
    )
    result = run_experiment(config, progress=print)
    print("")
    print(f"artifact directory: {result['output_dir']}")
    print(f"recommended run: {result['recommendation']['recommended_run_id']}")
    print(f"report: {result['report_path']}")
    return 0


def _print_run_metrics(metrics: dict[str, Any], epoch: int | None, all_epochs: bool) -> None:
    config = metrics["config"]
    print(f"run_id: {metrics['run_id']} ({metrics['kind']})")
    print(f"dataset fingerprint: {metrics['dataset']['dataset_fingerprint']}")
    print(
        "config: "
        f"T={config['temperature']} "
        f"weights={config['phenomenon_weight']}:{config['procedure_weight']} "
        f"soft_weight={config['soft_weight']} epochs={config['epochs']} "
        f"seed={config['seed']}"
    )
    print(f"baseline/final/best: {json.dumps(metrics['final_accuracy'], ensure_ascii=False)}")
    print(
        "target entropy: "
        f"{json.dumps(metrics['target_entropy'], ensure_ascii=False)}"
    )
    print(f"final parameter checksum: {metrics['final_parameter_checksum']}")
    if epoch is not None:
        matches = [entry for entry in metrics["history"] if int(entry["epoch"]) == int(epoch)]
        selected = matches
    elif all_epochs:
        selected = metrics["history"]
    else:
        selected = metrics["history"][-1:] if metrics["history"] else []
    if epoch is not None and not selected:
        raise ValueError(f"run has no epoch {epoch}")
    for entry in selected:
        print(
            f"epoch {entry['epoch']:03d} steps={entry['steps']} "
            f"total_loss={entry['total_loss']:.6f} "
            f"mean_raw_grad_norm={entry['mean_raw_grad_norm']:.6f} "
            f"order={entry['order_sha256'][:12]}"
        )
        for task, values in entry["tasks"].items():
            if values["hard_loss"] is None:
                print(f"  {task}: no active samples")
                continue
            print(
                f"  {task}: hard={values['hard_loss']:.6f} "
                f"soft={values['soft_loss']:.6f} kl={values['kl']:.6f} "
                f"grad={values['grad_norm']:.6f} "
                f"train_acc={values['train_accuracy']:.4f} "
                f"heldout_acc={values['heldout_accuracy']:.4f}"
            )
    print("checkpoints:")
    for checkpoint in metrics.get("checkpoints", []):
        print(
            f"  {checkpoint['kind']:8s} {checkpoint['file']} "
            f"epoch={checkpoint['epoch']} checksum={checkpoint['parameter_checksum'][:12]}"
        )
    if epoch is None and not all_epochs:
        print("hint: use --all or --epoch N for the full round-by-round trace")


def _handle_show(args: argparse.Namespace) -> int:
    root = Path(args.output_dir)
    if args.list:
        rows = list_run_summaries(root)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for row in rows:
                print(
                    f"{row['run_id']:32s} {row['kind']:24s} "
                    f"final={json.dumps(row['final_accuracy'], ensure_ascii=False)}"
                )
        return 0
    if not args.run_id:
        raise ValueError("--run-id is required unless --list is used")
    metrics = load_run_summary(root, args.run_id)
    if args.json:
        payload: dict[str, Any] = metrics
        if args.epoch is not None:
            selected = [
                entry for entry in metrics["history"] if int(entry["epoch"]) == args.epoch
            ]
            if not selected:
                raise ValueError(f"run has no epoch {args.epoch}")
            payload = {**metrics, "history": selected}
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0
    _print_run_metrics(metrics, args.epoch, args.all)
    if args.verify_checkpoint:
        if not args.checkpoint_dataset:
            raise ValueError("--checkpoint-dataset is required with --verify-checkpoint")
        bundle = load_dataset(args.checkpoint_dataset)
        model, _, metadata = load_checkpoint(
            root,
            args.run_id,
            args.verify_checkpoint,
            bundle=bundle,
        )
        print(f"verified checkpoint parameter checksum: {model.parameter_checksum()}")
        print(f"checkpoint metadata: {json.dumps(metadata, ensure_ascii=False)}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (DatasetValidationError, ValueError, FileExistsError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except FloatingPointError as exc:
        print(f"numerical error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
