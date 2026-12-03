from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .alignment import build_alignment_report
from .audio import detect_speech, read_audio, write_pcm_audio
from .config import (
    ConfigError,
    apply_overrides,
    load_config,
    public_config,
    validate_config,
)
from .errors import (
    EXIT_NO_SPEECH,
    EXIT_OK,
    EXIT_PROCESSING,
    EXIT_USAGE,
    EXIT_WINDOW_INFEASIBLE,
    AppError,
)
from .evaluation import compare_truth
from .reporting import read_json, write_json
from .retime import retime_audio
from .synth import (
    SYNTH_PROFILE_ORDER,
    SynthConfigError,
    generate_samples,
    load_synth_config,
    validate_synth_config,
)
from .timing import decide_silence, plan_timing


COMMANDS = ("retime", "synth", "evaluate")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        _build_parser().print_help()
        return EXIT_USAGE
    if arguments[0] not in COMMANDS and arguments[0] not in {"-h", "--help"}:
        arguments.insert(0, "retime")
    parser = _build_parser()
    args = parser.parse_args(arguments)
    if args.command == "retime":
        return _command_retime(args)
    if args.command == "synth":
        return _command_synth(args)
    if args.command == "evaluate":
        return _command_evaluate(args)
    parser.print_help()
    return EXIT_USAGE


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="broadcast-retimer",
        description="水产育苗场循环水车间离线口令重定时工具",
    )
    subparsers = parser.add_subparsers(dest="command")

    retime = subparsers.add_parser("retime", help="检测静音并重定时播报录音")
    retime.add_argument("audio_positional", nargs="?", help="单声道录音路径")
    retime.add_argument(
        "--input", "--audio", "--recording", dest="input_path", help="单声道录音路径"
    )
    retime.add_argument("-o", "--output", "--output-dir", dest="output_dir", help="输出目录")
    retime.add_argument("--config", "--config-file", help="JSON 配置路径")
    retime.add_argument(
        "--window",
        "--target-window",
        "--window-seconds",
        "--target-window-seconds",
        dest="target_window_seconds",
        type=float,
        help="目标播报窗口(秒)",
    )
    retime.add_argument(
        "--scale-min",
        "--min-scale",
        type=float,
        help="语音时长伸缩因子下限(输出/输入)",
    )
    retime.add_argument(
        "--scale-max",
        "--max-scale",
        type=float,
        help="语音时长伸缩因子上限(输出/输入)",
    )
    retime.add_argument(
        "--silence-policy",
        "--silence-policy-config",
        help="静音策略: preserve/compress/delete/adaptive/delete_long 或 JSON",
    )
    retime.add_argument(
        "--retain-ms",
        "--silence-retain-ms",
        "--silence-retention-ms",
        dest="retain_silence_ms",
        type=float,
    )
    retime.add_argument("--preserve-upto-ms", type=float)
    retime.add_argument(
        "--long-silence-action", choices=["preserve", "compress", "delete"]
    )
    retime.add_argument("--frame-ms", type=float)
    retime.add_argument("--hop-ms", type=float)
    retime.add_argument("--noise-quantile", type=float)
    retime.add_argument("--energy-margin-db", type=float)
    retime.add_argument("--flatness-threshold", type=float)
    retime.add_argument("--min-silence-ms", type=float)
    retime.add_argument("--expected-sample-rate", "--sample-rate", type=int)
    retime.add_argument("--alignment-band-ms", type=float)
    retime.add_argument("--alignment-max-step-frames", type=int)
    retime.add_argument("--output-audio-name")
    retime.add_argument("--truth", help="可选的合成样本真值 JSON")
    retime.add_argument(
        "--include-frame-details",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="在检测与报告中写入逐帧指标",
    )

    synth = subparsers.add_parser("synth", help="生成固定种子的播报录音样本")
    synth.add_argument("output_positional", nargs="?", help="样本输出目录")
    synth.add_argument("-o", "--output", "--output-dir", dest="output_dir", help="样本输出目录")
    synth.add_argument("--config", "--config-file", help="JSON 合成器配置路径")
    synth.add_argument("--seed", type=int, help="固定随机种子")
    synth.add_argument(
        "--profile",
        choices=[*SYNTH_PROFILE_ORDER, "all"],
        default="all",
        help="样本档位",
    )
    synth.add_argument("--sample-rate", type=int, help="样本采样率")

    evaluate = subparsers.add_parser(
        "evaluate", help="核对重定时报告中的真值检测偏差"
    )
    evaluate.add_argument("--report", required=True, help="retime report.json")
    evaluate.add_argument("--truth", required=True, help="合成样本真值 JSON")
    evaluate.add_argument("--output", help="核对结果 JSON 路径")
    evaluate.add_argument("--max-boundary-error-ms", type=float, default=50.0)
    return parser


def _command_retime(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir) if args.output_dir else None
    config: dict[str, Any] | None = None
    raw_config: dict[str, Any] = {}
    try:
        loaded, raw_config = load_config(args.config)
        config = loaded
        output_dir = _resolve_output_dir(args.output_dir, raw_config)
        input_path = _resolve_input_path(
            args.input_path or args.audio_positional, raw_config
        )
        if not input_path:
            raise _usage_error(
                "missing_input_audio", "未指定录音路径", {"argument": "--input"}
            )
        overrides = _retime_overrides(args)
        config = apply_overrides(config, overrides)
        if config.get("target_window_seconds") is None:
            raise _usage_error(
                "missing_target_window",
                "未指定目标播报窗口",
                {"argument": "--window"},
            )
        config = validate_config(config)
        audio_name = _validate_output_audio_name(config["output_audio_name"])
    except ConfigError as exc:
        error = AppError(
            marker="invalid_configuration",
            message=str(exc),
            exit_code=EXIT_USAGE,
            details=dict(exc.details),
        )
        return _write_failure_report(
            output_dir or Path("output"), error, config, raw_config
        )
    except AppError as exc:
        return _write_failure_report(
            output_dir or Path("output"), exc, config, raw_config
        )

    try:
        audio = read_audio(input_path, config["expected_sample_rate"])
    except AppError as exc:
        return _write_failure_report(output_dir, exc, config, raw_config)

    try:
        detection = detect_speech(
            audio.samples,
            audio.sample_rate,
            frame_ms=config["frame_ms"],
            hop_ms=config["hop_ms"],
            noise_quantile=config["noise_quantile"],
            energy_margin_db=config["energy_margin_db"],
            flatness_threshold=config["flatness_threshold"],
            min_silence_ms=config["min_silence_ms"],
        )
    except AppError as exc:
        return _write_failure_report(
            output_dir, exc, config, raw_config, input_info=_audio_info(audio)
        )
    detection_payload = detection.as_dict(bool(args.include_frame_details))
    _safe_write_json(output_dir / "detection.json", detection_payload)
    if not detection.speech_segments:
        error = AppError(
            marker="empty_speech_segments",
            message="检测结果中没有语音段",
            exit_code=EXIT_NO_SPEECH,
            details={"detected_segments": len(detection.segments)},
        )
        return _write_detection_failure(
            output_dir=output_dir,
            error=error,
            config=config,
            raw_config=raw_config,
            audio_info=_audio_info(audio),
            detection_payload=detection_payload,
        )

    decisions = decide_silence(detection, config["silence_policy"])
    decision_payload = {
        "policy": config["silence_policy"],
        "decisions": [
            decision.as_dict(audio.sample_rate) for decision in decisions
        ],
        "original_silence_samples": sum(
            decision.original_samples for decision in decisions
        ),
        "retained_silence_samples": sum(
            decision.retained_samples for decision in decisions
        ),
        "removed_silence_samples": sum(
            decision.removed_samples for decision in decisions
        ),
    }
    _safe_write_json(output_dir / "silence_decisions.json", decision_payload)
    try:
        plan = plan_timing(
            detection,
            decisions,
            window_seconds=float(config["target_window_seconds"]),
            scale_min=float(config["scale_min"]),
            scale_max=float(config["scale_max"]),
        )
    except AppError as exc:
        return _write_detection_failure(
            output_dir=output_dir,
            error=exc,
            config=config,
            raw_config=raw_config,
            audio_info=_audio_info(audio),
            detection_payload=detection_payload,
            extra={
                "silence_decisions": decision_payload,
            },
        )

    try:
        retimed = retime_audio(audio, plan)
        audio_output_path = output_dir / audio_name
        write_pcm_audio(audio_output_path, retimed.samples, audio.sample_rate)
    except AppError as exc:
        return _write_detection_failure(
            output_dir=output_dir,
            error=exc,
            config=config,
            raw_config=raw_config,
            audio_info=_audio_info(audio),
            detection_payload=detection_payload,
            extra={
                "silence_decisions": decision_payload,
                "timing": plan.as_dict(),
            },
        )

    try:
        alignment_payload = build_alignment_report(
            original_samples=audio.samples,
            retimed_samples=retimed.samples,
            detection=detection,
            plan=plan,
            alignment_band_ms=float(config["alignment_band_ms"]),
            alignment_max_step_frames=int(config["alignment_max_step_frames"]),
        )
    except Exception as exc:
        error = AppError(
            marker="alignment_failed",
            message="包络对齐或补偿报告生成失败",
            exit_code=EXIT_PROCESSING,
            details={"reason": str(exc)},
        )
        return _write_detection_failure(
            output_dir=output_dir,
            error=error,
            config=config,
            raw_config=raw_config,
            audio_info=_audio_info(audio),
            detection_payload=detection_payload,
            extra={
                "silence_decisions": decision_payload,
                "timing": plan.as_dict(),
                "output": _output_info(audio_output_path, retimed.samples, audio),
            },
        )

    truth_comparison, warnings = _optional_truth_comparison(args.truth, detection)
    timing_payload = plan.as_dict()
    if plan.constraint == "above_configured_maximum":
        warnings.append(
            {
                "marker": "window_target_above_maximum_reachable",
                "message": "目标窗口长于伸缩上限可达时长，已用 scale_max 完整播完但不填满窗口",
            }
        )
    if plan.window_infeasible:
        error = AppError(
            marker="target_window_shorter_than_minimum_reachable",
            message="目标窗口短于伸缩下限可达时长",
            exit_code=EXIT_WINDOW_INFEASIBLE,
            details={
                "target_window_seconds": round(
                    float(config["target_window_seconds"]), 9
                ),
                "scale_min": float(config["scale_min"]),
                "minimum_reachable_seconds": timing_payload[
                    "closest_reachable_seconds"
                ],
                "generated_output_seconds": timing_payload[
                    "accounted_output_seconds"
                ],
            },
        )
    else:
        error = None
    _safe_write_json(output_dir / "timing_report.json", timing_payload)
    _safe_write_json(output_dir / "alignment_report.json", alignment_payload)
    output_payload = _output_info(audio_output_path, retimed.samples, audio)
    output_payload["speech_resampling"] = retimed.speech_resampling
    report = {
        "status": "error" if error is not None else "ok",
        "command": "retime",
        "error_code": error.exit_code if error is not None else EXIT_OK,
        "error_marker": error.marker if error is not None else None,
        "error": error.as_record() if error is not None else None,
        "errors": [error.as_record()] if error is not None else [],
        "warnings": warnings,
        "input": _audio_info(audio),
        "config": public_config(config),
        "provided_config": raw_config,
        "detection": detection_payload,
        "silence_decisions": decision_payload,
        "timing": timing_payload,
        "output": output_payload,
        "alignment": alignment_payload,
        "truth_comparison": truth_comparison,
        "files": {
            "report": str(output_dir / "report.json"),
            "detection": str(output_dir / "detection.json"),
            "silence_decisions": str(output_dir / "silence_decisions.json"),
            "timing": str(output_dir / "timing_report.json"),
            "alignment": str(output_dir / "alignment_report.json"),
            "audio": str(audio_output_path),
        },
    }
    _safe_write_json(output_dir / "report.json", report)
    _print_retime_summary(report)
    return error.exit_code if error is not None else EXIT_OK


def _command_synth(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir or args.output_positional or "synthetic_samples")
    try:
        config = load_synth_config(args.config)
        if args.seed is not None:
            config["seed"] = args.seed
        if args.sample_rate is not None:
            config["sample_rate"] = args.sample_rate
        profile_names = (
            list(SYNTH_PROFILE_ORDER)
            if args.profile == "all"
            else [args.profile]
        )
        config = validate_synth_config(config, profile_names)
        report = generate_samples(output_dir, config, profile_names)
    except SynthConfigError as exc:
        error = AppError(
            marker="invalid_synthesis_configuration",
            message=str(exc),
            exit_code=EXIT_USAGE,
            details=exc.details,
        )
        return _write_synth_failure(output_dir, error)
    except AppError as exc:
        return _write_synth_failure(output_dir, exc)
    except Exception as exc:
        error = AppError(
            marker="synthesis_failed",
            message="合成样本生成失败",
            exit_code=EXIT_PROCESSING,
            details={"reason": str(exc)},
        )
        return _write_synth_failure(output_dir, error)
    for item in report["generated"]:
        print(
            f"{item['file']}: {item['duration_seconds']:.3f}s, "
            f"{item['speech_segment_count']} 个语音段, "
            f"{item['silence_segment_count']} 个静音段"
        )
    print(f"报告: {output_dir / 'synth_report.json'}")
    return EXIT_OK


def _command_evaluate(args: argparse.Namespace) -> int:
    try:
        report = read_json(args.report)
        truth = read_json(args.truth)
    except Exception as exc:
        error = AppError(
            marker="evaluation_input_unreadable",
            message="无法读取报告或真值文件",
            exit_code=EXIT_USAGE,
            details={
                "report": args.report,
                "truth": args.truth,
                "reason": str(exc),
            },
        )
        print(json.dumps(error.as_record(), ensure_ascii=False))
        return error.exit_code
    comparison = report.get("truth_comparison")
    if not isinstance(comparison, dict):
        comparison = _comparison_from_report(report, truth)
    if not isinstance(comparison, dict):
        error = AppError(
            marker="truth_comparison_missing",
            message="报告中缺少可用于真值核对的检测段",
            exit_code=EXIT_USAGE,
            details={"report": args.report},
        )
        print(json.dumps(error.as_record(), ensure_ascii=False))
        return error.exit_code
    truth_profile = comparison.get("profile")
    if truth_profile is not None and truth.get("profile") != truth_profile:
        error = AppError(
            marker="truth_profile_mismatch",
            message="报告与真值文件的样本档位不一致",
            exit_code=EXIT_USAGE,
            details={"report_profile": truth_profile, "truth_profile": truth.get("profile")},
        )
        print(json.dumps(error.as_record(), ensure_ascii=False))
        return error.exit_code
    boundary_errors = []
    for kind in ("silence", "speech"):
        for field in ("max_start_error_ms", "max_end_error_ms"):
            value = comparison.get(kind, {}).get(field)
            if value is not None:
                boundary_errors.append(float(value))
    max_error = max(boundary_errors, default=0.0)
    passed = max_error <= float(args.max_boundary_error_ms)
    payload = {
        "status": "ok" if passed else "error",
        "error_code": EXIT_OK if passed else EXIT_WINDOW_INFEASIBLE,
        "error_marker": None if passed else "boundary_error_exceeded",
        "passed": passed,
        "max_boundary_error_ms": round(max_error, 6),
        "allowed_boundary_error_ms": float(args.max_boundary_error_ms),
        "truth_comparison": comparison,
        "input": {"report": args.report, "truth": args.truth},
    }
    if args.output:
        target = Path(args.output)
    else:
        target = Path(args.report).with_name("evaluation.json")
    _safe_write_json(target, payload)
    print(
        f"boundary max error {max_error:.3f} ms; "
        f"{'PASS' if passed else 'FAIL'}; report {target}"
    )
    return EXIT_OK if passed else EXIT_WINDOW_INFEASIBLE


def _comparison_from_report(
    report: dict[str, Any], truth: dict[str, Any]
) -> dict[str, Any] | None:
    detection = report.get("detection")
    if not isinstance(detection, dict) or not isinstance(
        detection.get("segments"), list
    ):
        return None
    sample_rate = int(
        report.get("input", {}).get(
            "sample_rate", truth.get("sample_rate", 0)
        )
    )
    if sample_rate <= 0:
        return None
    segments = []
    for segment in detection["segments"]:
        segments.append(
            SimpleNamespace(
                index=int(segment["index"]),
                kind=str(segment["kind"]),
                sample_start=int(segment["sample_start"]),
                sample_end=int(segment["sample_end"]),
            )
        )
    detection_view = SimpleNamespace(
        sample_rate=sample_rate,
        silence_segments=[
            segment for segment in segments if segment.kind == "silence"
        ],
        speech_segments=[
            segment for segment in segments if segment.kind == "speech"
        ],
    )
    return compare_truth(detection_view, truth)


def _retime_overrides(args: argparse.Namespace) -> dict[str, Any]:
    names = (
        "target_window_seconds",
        "scale_min",
        "scale_max",
        "silence_policy",
        "retain_silence_ms",
        "preserve_upto_ms",
        "long_silence_action",
        "frame_ms",
        "hop_ms",
        "noise_quantile",
        "energy_margin_db",
        "flatness_threshold",
        "min_silence_ms",
        "expected_sample_rate",
        "alignment_band_ms",
        "alignment_max_step_frames",
        "output_audio_name",
    )
    return {name: getattr(args, name, None) for name in names}


def _resolve_output_dir(cli_value: str | None, raw: dict[str, Any]) -> Path:
    if cli_value:
        return Path(cli_value)
    configured = raw.get("output_dir", raw.get("out_dir"))
    if configured is not None:
        return Path(str(configured))
    output_section = raw.get("output")
    if isinstance(output_section, dict):
        configured_output = output_section.get(
            "output_dir", output_section.get("out_dir", output_section.get("dir"))
        )
        if configured_output:
            return Path(str(configured_output))
    return Path("output")


def _resolve_input_path(cli_value: str | None, raw: dict[str, Any]) -> str | None:
    if cli_value:
        return cli_value
    for key in (
        "input_audio",
        "audio_path",
        "audio_file",
        "recording",
        "input_path",
        "input",
    ):
        value = raw.get(key)
        if isinstance(value, (str, Path)) and str(value).strip():
            return str(value)
    return None


def _validate_output_audio_name(value: Any) -> str:
    name = str(value).strip()
    if not name or Path(name).name != name:
        raise ConfigError(
            "输出音频文件名无效",
            {"field": "output_audio_name", "value": value},
        )
    return name


def _audio_info(audio: Any) -> dict[str, Any]:
    return {
        "path": audio.path,
        "sample_rate": audio.sample_rate,
        "samples": len(audio.samples),
        "channels": 1,
        "duration_seconds": round(audio.duration_seconds, 9),
        "format": audio.format,
        "subtype": audio.subtype,
    }


def _output_info(path: Path, samples: Any, audio: Any) -> dict[str, Any]:
    return {
        "path": str(path),
        "sample_rate": audio.sample_rate,
        "samples": int(len(samples)),
        "duration_seconds": round(len(samples) / audio.sample_rate, 9),
        "channels": 1,
        "subtype": "PCM_16",
    }


def _optional_truth_comparison(
    truth_path: str | None, detection: Any
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    if not truth_path:
        return None, warnings
    try:
        truth = read_json(truth_path)
    except Exception as exc:
        warnings.append(
            {
                "marker": "truth_unreadable",
                "message": "真值文件无法读取，已跳过核对",
                "path": truth_path,
                "reason": str(exc),
            }
        )
        return None, warnings
    if not isinstance(truth, dict):
        warnings.append(
            {
                "marker": "truth_invalid",
                "message": "真值文件顶层不是 JSON 对象",
                "path": truth_path,
            }
        )
        return None, warnings
    return compare_truth(detection, truth), warnings


def _write_failure_report(
    output_dir: Path,
    error: AppError,
    config: dict[str, Any] | None,
    raw_config: dict[str, Any],
    input_info: dict[str, Any] | None = None,
) -> int:
    report = {
        "status": "error",
        "command": "retime",
        "error_code": error.exit_code,
        "error_marker": error.marker,
        "error": error.as_record(),
        "errors": [error.as_record()],
        "warnings": [],
        "input": input_info,
        "config": public_config(config) if config is not None else None,
        "provided_config": raw_config,
    }
    try:
        _safe_write_json(output_dir / "report.json", report)
    except Exception:
        pass
    print(json.dumps(error.as_record(), ensure_ascii=False), file=sys.stderr)
    return error.exit_code


def _write_detection_failure(
    output_dir: Path,
    error: AppError,
    config: dict[str, Any],
    raw_config: dict[str, Any],
    audio_info: dict[str, Any],
    detection_payload: dict[str, Any],
    extra: dict[str, Any] | None = None,
) -> int:
    report = {
        "status": "error",
        "command": "retime",
        "error_code": error.exit_code,
        "error_marker": error.marker,
        "error": error.as_record(),
        "errors": [error.as_record()],
        "warnings": [],
        "input": audio_info,
        "config": public_config(config),
        "provided_config": raw_config,
        "detection": detection_payload,
    }
    if extra:
        report.update(extra)
    _safe_write_json(output_dir / "report.json", report)
    print(json.dumps(error.as_record(), ensure_ascii=False), file=sys.stderr)
    return error.exit_code


def _write_synth_failure(output_dir: Path, error: AppError) -> int:
    report = {
        "status": "error",
        "command": "synth",
        "error_code": error.exit_code,
        "error_marker": error.marker,
        "error": error.as_record(),
        "errors": [error.as_record()],
    }
    try:
        _safe_write_json(output_dir / "synth_report.json", report)
    except Exception:
        pass
    print(json.dumps(error.as_record(), ensure_ascii=False), file=sys.stderr)
    return error.exit_code


def _safe_write_json(path: Path, payload: Any) -> None:
    write_json(path, payload)


def _usage_error(
    marker: str, message: str, details: dict[str, Any]
) -> AppError:
    return AppError(
        marker=marker,
        message=message,
        exit_code=EXIT_USAGE,
        details=details,
    )


def _print_retime_summary(report: dict[str, Any]) -> None:
    timing = report["timing"]
    output = report["output"]
    print(
        f"输出 {output['path']}: {output['duration_seconds']:.3f}s @ "
        f"{output['sample_rate']} Hz, scale={timing['time_scale']:.6f}, "
        f"window={timing['target_window_seconds']:.3f}s, "
        f"fit={timing['exact_window_fit']}"
    )
    if report.get("truth_comparison"):
        silence = report["truth_comparison"]["silence"]
        boundary_error = max(
            silence.get("max_start_error_ms") or 0.0,
            silence.get("max_end_error_ms") or 0.0,
        )
        print(
            f"静音真值核对: precision={silence['precision']:.3f}, "
            f"recall={silence['recall']:.3f}, "
            f"max边界误差={boundary_error:.1f}ms"
        )
    print(f"报告: {report['files']['report']}")
