"""命令行入口：生成 / 校验清单 / 运行重建 / 回看批次 / 跨批次比较 / 验收。"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .acceptance import evaluate_run
from .batch import compare_batches, list_batches, load_batch
from .config import load_manifest, plan_overview
from .errors import BusinessError
from .gen import SCENES, DEFAULT_SEED, dataset_file_bytes, generate_dataset
from .pipeline import run_pipeline


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
    prog="bee-bwe",
    description="蜂箱 8kHz 窄带录音 -> 宽带 PCM 确定性扩展与逐帧证据工具（离线 NumPy）",
    )
    parser.add_argument("--version", action="version", version=f"bee-bwe {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="固定种子生成成对窄带/宽带 PCM 与真值元数据")
    p_gen.add_argument("--out", default="data/generated", help="数据集输出根目录（默认 data/generated）")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"随机种子（默认 {DEFAULT_SEED}）")
    p_gen.add_argument("--scenes", nargs="*", default=list(SCENES), choices=list(SCENES), help="场景列表")
    p_gen.add_argument("--duration", type=float, default=8.0, help="每场景时长秒（默认 8.0）")
    p_gen.add_argument("--check", action="store_true", help="再生成一份到临时目录并逐字节比对")

    p_inspect = sub.add_parser("inspect", help="校验 manifest/分帧配置并输出逐帧下标与频带清单")
    p_inspect.add_argument("manifest", help="窄带录音描述文件 manifest.json")

    p_run = sub.add_parser("run", help="执行重建、能量账目、置信度与参考对照并持久化批次")
    p_run.add_argument("manifest", help="manifest.json 路径")
    p_run.add_argument("--batch-id", required=True, help="巡检批次 ID（目录名）")
    p_run.add_argument("--batch-root", default="batches", help="批次根目录（默认 batches）")
    p_run.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY.PATH=VALUE",
                       help="覆盖 frame_config 标量参数，可重复，如 --set confidence.low_threshold=0.7")

    p_show = sub.add_parser("show", help="重新载入批次并还原账目/置信度摘要")
    p_show.add_argument("--batch-id", required=True)
    p_show.add_argument("--batch-root", default="batches")

    p_list = sub.add_parser("list-batches", help="列出全部巡检批次")
    p_list.add_argument("--batch-root", default="batches")

    p_cmp = sub.add_parser("compare", help="比较同一录音两个批次的增益与谱失真差异")
    p_cmp.add_argument("--batch-a", required=True)
    p_cmp.add_argument("--batch-b", required=True)
    p_cmp.add_argument("--recording", required=True, help="recording_id，如 swarm_pulse")
    p_cmp.add_argument("--batch-root", default="batches")

    p_acc = sub.add_parser("acceptance", help="运行流水线并核对低置信帧与真实振翅区间")
    p_acc.add_argument("manifest")
    p_acc.add_argument("--batch-id", required=True)
    p_acc.add_argument("--batch-root", default="batches")
    p_acc.add_argument("--set", dest="overrides", action="append", default=[])

    sub.add_parser("selftest", help="快速确定性/COLA 自检")
    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    info = generate_dataset(args.out, seed=args.seed, scenes=tuple(args.scenes), duration_s=args.duration)
    result: dict[str, Any] = {
        "dataset_dir": str(info.dataset_dir),
        "manifest": str(info.manifest_path),
        "meta": str(info.meta_path),
        "recordings": info.recordings,
        "file_count": len(info.checksums),
    }
    if args.check:
        with tempfile.TemporaryDirectory(prefix="bee_bwe_rerun_") as tmp:
            rerun = generate_dataset(tmp, seed=args.seed, scenes=tuple(args.scenes), duration_s=args.duration)
            first = dataset_file_bytes(info.dataset_dir)
            second = dataset_file_bytes(rerun.dataset_dir)
            mismatches = sorted(set(first) ^ set(second))
            for name in sorted(set(first) & set(second)):
                if first[name] != second[name]:
                    mismatches.append(name)
            if mismatches:
                from .errors import BusinessError, ErrorCode

                raise BusinessError(
                    ErrorCode.DETERMINISM_MISMATCH,
                    "重跑产物与首次生成逐字节不一致",
                    location=str(info.dataset_dir),
                    actual=mismatches,
                )
            result["byte_identical_rerun"] = True
            result["rerun_dir"] = str(rerun.dataset_dir)
            result["compared_files"] = len(first)
    _print_json(result)
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    plan = load_manifest(args.manifest)
    overview = plan_overview(plan)
    _print_json(overview)
    return 0


def _run_summary(run: Any) -> dict[str, Any]:
    return {
        "batch_id": run.batch_id,
        "batch_dir": str(run.batch_dir),
        "recordings": [
            {
                "recording_id": item.recording_id,
                "frame_count": len(item.ledger.rows),
                "length_consistent": item.result.length_audit["length_consistent"],
                "ola_output_samples": item.result.length_audit["wideband_output_samples"],
                "cola_ok": item.result.cola_report["ok"],
                "mean_conservation_dev_abs": float(np.mean(np.abs(item.result.conservation_dev_rel))),
                "max_conservation_dev_abs": float(np.max(np.abs(item.result.conservation_dev_rel))),
                "low_confidence_frames": item.ledger.low_confidence_indices,
                "account_anomaly_frames": item.ledger.account_anomaly_indices,
                "label_counts": item.ledger.label_counts,
                "reference": item.reference.summary,
                "recon_wav": str(item.recon_wav_path),
                "recon_sha256": item.recon_sha256,
            }
            for item in run.runs
        ],
    }


def _cmd_run(args: argparse.Namespace) -> int:
    run = run_pipeline(args.manifest, args.batch_id, args.batch_root, args.overrides or None)
    _print_json(_run_summary(run))
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    record = load_batch(Path(args.batch_root) / args.batch_id)
    payload = {
        "batch_id": record.batch_id,
        "batch_dir": str(record.batch_dir),
        "summary": record.summary,
        "recordings": {
            rec_id: {
                "frame_count": len(art.ledger_rows),
                "low_confidence_rows": [
                    {
                        "frame_index": row["frame_index"],
                        "confidence": row["confidence"],
                        "labels": row["attribution_labels"],
                    }
                    for row in art.ledger_rows
                    if row.get("is_low_confidence") in ("True", "true", True)
                ],
                "account_anomalies": art.anomaly_features,
                "reference_summary": art.reference_summary,
                "paths": {
                    "accounts": str(record.batch_dir / "recordings" / rec_id / "frame_accounts.csv"),
                    "confidence": str(record.batch_dir / "recordings" / rec_id / "confidence.csv"),
                    "reference": str(record.batch_dir / "recordings" / rec_id / "reference_report.csv"),
                    "evidence_npz": str(record.batch_dir / "recordings" / rec_id / "evidence.npz"),
                    "recon_wav": str(record.batch_dir / "recordings" / rec_id / art.recon_wav_name),
                },
            }
            for rec_id, art in record.recordings.items()
        },
    }
    _print_json(payload)
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    _print_json(list_batches(args.batch_root))
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    comparison = compare_batches(
        args.batch_root, args.batch_a, args.batch_b, args.recording
    )
    _print_json(comparison)
    return 0


def _cmd_acceptance(args: argparse.Namespace) -> int:
    run = run_pipeline(args.manifest, args.batch_id, args.batch_root, args.overrides or None)
    report = evaluate_run(run)
    _print_json(report)
    return 0 if report["passed"] else 3


def _cmd_selftest(_args: argparse.Namespace) -> int:
    from .config import _validate_frame_config
    from .envelope import build_frame_model
    from .errors import BusinessError
    from .framing import check_ola_cola
    from .gen import default_frame_config

    cfg = _validate_frame_config(default_frame_config())
    rng = np.random.default_rng(7)
    n = cfg.frame_length
    t = np.arange(n) / 8000.0
    signal = np.zeros(n)
    for order, amp in enumerate(0.2 * np.arange(1, 25) ** -1.3, start=1):
        signal += amp * np.cos(2 * np.pi * 120 * order * t)
    window = np.sqrt(0.5 * (1 - np.cos(2 * np.pi * np.arange(n) / n)))
    spectrum = np.fft.rfft(signal * window)
    model_a = build_frame_model(0, spectrum, cfg)
    model_b = build_frame_model(0, spectrum, cfg)
    fields_a = model_a.mapping_record()
    fields_b = model_b.mapping_record()
    assert fields_a == fields_b, "重复计算的映射字段不一致"
    assert np.array_equal(model_a.env_high_curve, model_b.env_high_curve)
    assert model_a.f0_hz == 120, f"f0 估计错误: {model_a.f0_hz}"
    bad = check_ola_cola("hamming", cfg.frame_length_out, cfg.frame_shift_out)
    assert not bad.ok, "Hamming 在 50% 重叠下不应通过 COLA"
    try:
        from .config import _validate_frame_config as vfc

        bad_cfg = default_frame_config()
        bad_cfg["window"] = "hamming"
        vfc(bad_cfg)
        raise AssertionError("坏 COLA 配置未被拒绝")
    except BusinessError as exc:
        assert exc.code == "E_COLA_FAIL", exc.code
    noise = rng.standard_normal(16)
    assert noise.shape == (16,)
    print(
        json.dumps(
            {
                "selftest": "ok",
                "numpy": np.__version__,
                "f0_hz": model_a.f0_hz,
                "mapping_ratio": model_a.mapping_ratio,
                "harmonic_matched": model_a.harmonic_match_count,
                "cola_default_ok": cfg.cola_ok,
                "cola_bad_window_rejected": True,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": _cmd_generate,
        "inspect": _cmd_inspect,
        "run": _cmd_run,
        "show": _cmd_show,
        "list-batches": _cmd_list,
        "compare": _cmd_compare,
        "acceptance": _cmd_acceptance,
        "selftest": _cmd_selftest,
    }
    try:
        return handlers[args.command](args)
    except BusinessError as exc:
        _print_json({"ok": False, "error": exc.to_dict()})
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
