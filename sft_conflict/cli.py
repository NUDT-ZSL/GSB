"""命令行入口：数据生成、训练、消融、清单复算与诊断报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch

from .errors import ERROR_EXIT_CODES, PipelineError
from .manifest import build_manifest, save_manifest, verify_data_hashes
from .model import SmallInstructionModel, count_parameters
from .replay import replay_manifest
from .recompute import recompute_manifest
from .report import write_reports
from .schemas import build_strata, load_dataset, read_jsonl
from .synthdata import (
    ALL_TASKS,
    GENERAL_TASK,
    LABEL_TO_ID,
    TASKS,
    generate_dataset,
    generate_validation,
    inject_bad_records,
    write_base_config,
    write_jsonl,
)
from .tokenizer import CharTokenizer
from .trainer import TrainConfig, Trainer, set_seed


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _load_model_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    required = {"model_type", "hidden_size", "bottleneck", "max_length"}
    missing = required - set(config)
    if missing:
        from .errors import ConfigError

        raise ConfigError(f"基座模型配置缺少字段: {sorted(missing)}")
    return config


def cmd_generate(args: argparse.Namespace) -> dict:
    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    train_path = data_dir / "train_instructions.jsonl"
    val_path = data_dir / "validation_qa.jsonl"
    config_path = Path(args.base_config)

    records = generate_dataset(args.seed, per_difficulty=args.per_difficulty)
    if args.include_bad_records:
        records = inject_bad_records(records, args.seed)
    write_jsonl(records, train_path)
    write_jsonl(generate_validation(args.seed), val_path)
    write_base_config(config_path)

    # 首次运行即校验格式并输出加载摘要（坏样本文件使用非严格模式展示拒绝原因）。
    strata, summary = build_strata(read_jsonl(train_path), expected_tasks=ALL_TASKS, strict=False)
    payload = {
        "train_file": str(train_path),
        "validation_file": str(val_path),
        "base_config": str(config_path),
        "load_summary": summary.to_dict(),
    }
    _print(payload)
    return payload


def _general_retention(initial: dict, final: dict) -> dict:
    before = initial[GENERAL_TASK]["accuracy"]
    after = final[GENERAL_TASK]["accuracy"]
    if before > 1e-12:
        ratio = after / before
    else:
        # 基线准确率为 0 时无法定义相对保持率：末值同样为 0 记 1.0，否则记 0.0。
        ratio = 1.0 if after <= 1e-12 else 0.0
    return {
        "initial_accuracy": before,
        "final_accuracy": after,
        "retention_ratio": round(ratio, 8),
        "absolute_delta": round(after - before, 8),
        "baseline_zero": before <= 1e-12,
    }


def _state_hash(model: torch.nn.Module) -> str:
    import hashlib

    payload = json.dumps(
        {name: tensor.detach().tolist() for name, tensor in model.state_dict().items()},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_training(
    *,
    run_name: str,
    mode: str,
    args: argparse.Namespace,
    output_subdir: str,
    uniform: bool,
) -> Path:
    out_dir = Path(args.output_dir) / output_subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    model_config = _load_model_config(Path(args.base_config))

    strata, load_summary = load_dataset(
        args.train_file, expected_tasks=ALL_TASKS, strict=not args.lenient
    )
    validation, _ = load_dataset(args.validation_file, expected_tasks=ALL_TASKS, strict=True)

    tokenizer = CharTokenizer.build(
        [sample.text() for stratum in strata.values() for sample in stratum.samples]
        + [sample.output_text for stratum in strata.values() for sample in stratum.samples]
    )
    tokenizer.save(out_dir / "tokenizer.json")

    set_seed(args.seed)
    model = SmallInstructionModel(
        vocab_size=tokenizer.vocab_size,
        hidden_size=model_config["hidden_size"],
        bottleneck=model_config["bottleneck"],
        max_length=model_config["max_length"],
        num_classes=len(LABEL_TO_ID),
        dropout=model_config.get("dropout", 0.0),
    )
    trainable = model.set_freeze(not args.update_base)
    initial_hash = _state_hash(model)
    counts = count_parameters(model)

    config = TrainConfig(
        rounds=args.rounds,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        seed=args.seed,
        freeze_base=not args.update_base,
        uniform=uniform,
        conflict_threshold=args.conflict_threshold,
        patience=args.patience,
        restore_after=args.restore_after,
        penalty_floor=args.penalty_floor,
        grad_clip=args.grad_clip,
        warmstart_rounds=args.warmstart_rounds,
        warmstart_learning_rate=args.warmstart_learning_rate,
        anchor_weight=args.anchor_weight,
    )
    trainer = Trainer(model, tokenizer, strata, validation, config, list(TASKS))
    results = trainer.fit(validation_every=args.validation_every)
    results["general_qa_retention"] = _general_retention(
        results["initial_validation"], results["final_validation"]
    )

    torch.save(model.state_dict(), out_dir / "model.pt")
    manifest = build_manifest(
        run_name=run_name,
        mode=mode,
        config=config.to_dict(),
        model_config=model_config,
        data_files={"train": args.train_file, "validation": args.validation_file},
        seed=args.seed,
        freeze_base=not args.update_base,
        trainable_parameters=trainable,
        parameter_counts=counts,
        initial_state_sha256=initial_hash,
        load_summary=load_summary.to_dict(),
        results=results,
    )
    manifest_path = out_dir / "run_manifest.json"
    save_manifest(manifest, manifest_path)
    return manifest_path


def cmd_train(args: argparse.Namespace) -> dict:
    manifest_path = run_training(
        run_name=args.run_name, mode="dynamic", args=args,
        output_subdir="dynamic", uniform=False,
    )
    payload = {"manifest": str(manifest_path), "status": "completed"}
    _print(payload)
    return payload


def cmd_ablation(args: argparse.Namespace) -> dict:
    dynamic_path = run_training(
        run_name=f"{args.run_name}-dynamic", mode="dynamic", args=args,
        output_subdir="dynamic", uniform=False,
    )
    uniform_path = run_training(
        run_name=f"{args.run_name}-uniform", mode="uniform", args=args,
        output_subdir="uniform", uniform=True,
    )
    report = write_reports(dynamic_path, Path(args.output_dir) / "report", uniform_path)
    payload = {
        "dynamic_manifest": str(dynamic_path),
        "uniform_manifest": str(uniform_path),
        "report_markdown": report["markdown"],
        "report_json": report["json"],
        "status": "completed",
    }
    _print(payload)
    return payload


def cmd_recompute(args: argparse.Namespace) -> dict:
    from .manifest import load_manifest

    manifest = load_manifest(args.manifest)
    verify_data_hashes(manifest, root=Path(args.data_root) if args.data_root else None)
    result = recompute_manifest(manifest)
    out_path = Path(args.output) if args.output else Path(args.manifest).parent / "recompute.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    payload = {"verified": result["verified"], "failures": result["failures"], "output": str(out_path)}
    _print(payload)
    if not result["verified"]:
        from .errors import ManifestError

        raise ManifestError("冲突矩阵或采样权重复算不一致: " + "; ".join(result["failures"]))
    return payload


def cmd_report(args: argparse.Namespace) -> dict:
    result = write_reports(args.dynamic_manifest, args.output_dir, args.uniform_manifest)
    payload = {"report_markdown": result["markdown"], "report_json": result["json"]}
    _print(payload)
    return payload


def cmd_replay(args: argparse.Namespace) -> dict:
    from .manifest import load_manifest

    manifest = load_manifest(args.manifest)
    result = replay_manifest(
        manifest, data_root=Path(args.data_root) if args.data_root else None
    )
    out_path = (
        Path(args.output)
        if args.output
        else Path(args.manifest).parent / "replay.json"
    )
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    payload = {
        "replayed": result["replayed"],
        "failures": result["failures"],
        "output": str(out_path),
    }
    _print(payload)
    if not result["replayed"]:
        from .errors import ManifestError

        raise ManifestError("重放轨迹与清单不一致: " + "; ".join(result["failures"]))
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sft-conflict",
        description="文化遗产多任务指令微调：梯度冲突检测与动态重加权（CPU）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成固定种子合成数据与基座配置")
    gen.add_argument("--data-dir", default="data")
    gen.add_argument("--base-config", default="configs/base_model.json")
    gen.add_argument("--seed", type=int, default=2026)
    gen.add_argument("--per-difficulty", type=int, default=15)
    gen.add_argument("--include-bad-records", action="store_true", help="追加坏样本用于异常拦截测试")
    gen.set_defaults(func=cmd_generate)

    def add_train_args(target: argparse.ArgumentParser) -> None:
        target.add_argument("--train-file", default="data/train_instructions.jsonl")
        target.add_argument("--validation-file", default="data/validation_qa.jsonl")
        target.add_argument("--base-config", default="configs/base_model.json")
        target.add_argument("--output-dir", default="outputs")
        target.add_argument("--run-name", default="heritage-sft")
        target.add_argument("--seed", type=int, default=2026)
        target.add_argument("--rounds", type=int, default=18)
        target.add_argument("--batch-size", type=int, default=8)
        target.add_argument("--learning-rate", type=float, default=0.05)
        target.add_argument("--validation-every", type=int, default=2)
        target.add_argument(
            "--warmstart-rounds",
            type=int,
            default=6,
            help="多任务训练前在通用问答任务头上的保持率校准轮数",
        )
        target.add_argument(
            "--warmstart-learning-rate",
            type=float,
            default=0.2,
            help="保持率校准阶段使用的学习率",
        )
        target.add_argument(
            "--update-base",
            action="store_true",
            help="解冻基座参与更新（默认冻结基座，仅训练任务头，保护通用表示）",
        )
        target.add_argument("--conflict-threshold", type=float, default=0.565)
        target.add_argument("--patience", type=int, default=2)
        target.add_argument("--restore-after", type=int, default=2)
        target.add_argument("--penalty-floor", type=float, default=0.45)
        target.add_argument("--grad-clip", type=float, default=5.0)
        target.add_argument(
            "--anchor-weight",
            type=float,
            default=0.5,
            help="通用问答任务头锚定正则强度，0 表示关闭锚定",
        )
        target.add_argument("--lenient", action="store_true", help="非严格加载：拒绝坏样本但继续")

    train = sub.add_parser("train", help="动态冲突重加权训练")
    add_train_args(train)
    train.set_defaults(func=cmd_train)

    ablation = sub.add_parser("ablation", help="动态重加权与均匀采样同种子对比")
    add_train_args(ablation)
    ablation.set_defaults(func=cmd_ablation)

    recompute = sub.add_parser("recompute", help="由运行清单独立复算冲突矩阵与权重")
    recompute.add_argument("--manifest", required=True)
    recompute.add_argument("--data-root")
    recompute.add_argument("--output")
    recompute.set_defaults(func=cmd_recompute)

    replay = sub.add_parser("replay", help="按清单重新执行训练并校验参数更新轨迹")
    replay.add_argument("--manifest", required=True)
    replay.add_argument("--data-root")
    replay.add_argument("--output")
    replay.set_defaults(func=cmd_replay)

    report = sub.add_parser("report", help="生成诊断报告")
    report.add_argument("--dynamic-manifest", required=True)
    report.add_argument("--uniform-manifest")
    report.add_argument("--output-dir", required=True)
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except PipelineError as exc:
        _print({"status": "error", **exc.to_dict()})
        return ERROR_EXIT_CODES.get(exc.error_code, 90)
    return 0


if __name__ == "__main__":
    sys.exit(main())
