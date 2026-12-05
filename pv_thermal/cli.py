from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AnalysisConfig, GenerationConfig
from .engine import (
    InspectionEngine,
    validate_gain_peaks,
    validate_shadow_annotations,
)
from .generator import generate_sequence
from .incremental import incremental_component_update
from .io import save_bundle
from .statistics import sort_review_items
from .storage import InspectionStore, _json_safe, parameter_hash
from .views import launch_view


def _add_generation_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20251206)
    parser.add_argument("--components", default="PV-01,PV-02,PV-03")
    parser.add_argument("--frames", type=int, default=4)
    parser.add_argument("--width", type=int, default=128)
    parser.add_argument("--height", type=int, default=96)
    parser.add_argument("--vignette-peak", type=float, default=1.0)
    parser.add_argument("--vignette-offset", default="0.12,-0.08")
    parser.add_argument("--vignette-drop", type=float, default=0.28)
    parser.add_argument("--noise-c", type=float, default=0.11)
    parser.add_argument("--shadow-angle", type=float, default=90.0)
    parser.add_argument("--shadow-drop-c", type=float, default=4.6)
    parser.add_argument("--shadow-width", type=float, default=0.105)
    parser.add_argument(
        "--anomaly",
        choices=("none", "zero-frame", "gain-overflow", "shadow-mismatch"),
        default="none",
    )
    parser.add_argument("--anomaly-component")
    parser.add_argument("--allowed-gain-peak", type=float, default=1.25)


def _add_analysis_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--morph-kernel", type=int)
    parser.add_argument("--fit-tolerance", type=float, default=0.085)
    parser.add_argument("--gain-cap", type=float, default=1.2)
    parser.add_argument("--shadow-hit-threshold", type=float, default=0.34)
    parser.add_argument("--trend-threshold", type=float, default=0.05)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pv-thermal",
        description="确定性光伏热像巡检、平场/去影、SQLite 历史与遮蔽诊断",
    )
    subparsers = parser.add_subparsers(dest="command")

    run = subparsers.add_parser("run", help="生成样本、执行巡检并写入 SQLite")
    _add_generation_options(run)
    _add_analysis_options(run)
    run.add_argument("--db", default="pv_inspection.db")
    run.add_argument("--batch")
    run.add_argument("--output-json")

    generate = subparsers.add_parser("generate", help="仅生成可复现样本与真值文件")
    _add_generation_options(generate)
    generate.add_argument("--output", default="samples")

    view = subparsers.add_parser("view", help="启动四层遮蔽诊断视图")
    _add_generation_options(view)
    _add_analysis_options(view)
    view.add_argument("--component")
    view.add_argument("--frame", type=int, default=0)
    view.add_argument("--ascii", action="store_true", dest="force_ascii")
    view.add_argument("--scale", type=int, default=5)

    incremental = subparsers.add_parser(
        "incremental",
        help="调整单组件增益参数并核验增量/全量一致性",
    )
    _add_generation_options(incremental)
    _add_analysis_options(incremental)
    incremental.add_argument("--db", default="pv_inspection.db")
    incremental.add_argument("--component", required=True)
    incremental.add_argument("--gain-scale", type=float, default=1.10)
    incremental.add_argument("--batch")

    trend = subparsers.add_parser("trend", help="输出相邻巡检批次的参数趋势摘要")
    trend.add_argument("--db", default="pv_inspection.db")
    trend.add_argument("--component")
    trend.add_argument("--threshold", type=float, default=0.05)
    return parser


def _parse_offset(raw: str) -> tuple[float, float]:
    values = [part.strip() for part in raw.split(",")]
    if len(values) != 2:
        raise ValueError("vignette offset must be 'dx,dy'")
    return float(values[0]), float(values[1])


def generation_config(args: argparse.Namespace) -> GenerationConfig:
    component_ids = tuple(
        part.strip() for part in str(args.components).split(",") if part.strip()
    )
    if not component_ids:
        raise ValueError("--components must contain at least one id")
    anomaly_component = args.anomaly_component
    if args.anomaly != "none" and anomaly_component is None:
        anomaly_component = component_ids[0]
    if anomaly_component is not None and anomaly_component not in component_ids:
        raise ValueError(
            f"anomaly component {anomaly_component!r} not in --components {component_ids}"
        )
    dx, dy = _parse_offset(args.vignette_offset)
    return GenerationConfig(
        seed=int(args.seed),
        component_ids=component_ids,
        frames_per_component=int(args.frames),
        height=int(args.height),
        width=int(args.width),
        vignette_peak=float(args.vignette_peak),
        vignette_dx=float(dx),
        vignette_dy=float(dy),
        vignette_drop=float(args.vignette_drop),
        detector_noise_sigma_c=float(args.noise_c),
        shadow_angle_deg=float(args.shadow_angle),
        shadow_drop_c=float(args.shadow_drop_c),
        shadow_width_frac=float(args.shadow_width),
        anomaly=args.anomaly,
        anomaly_component=anomaly_component,
        allowed_gain_peak_max=float(args.allowed_gain_peak),
    )


def analysis_config(args: argparse.Namespace) -> AnalysisConfig:
    return AnalysisConfig(
        morphological_kernel=args.morph_kernel,
        fit_residual_tolerance=float(args.fit_tolerance),
        gain_cap_multiplier=float(args.gain_cap),
        shadow_consistency_min=float(args.shadow_hit_threshold),
        trend_threshold=float(args.trend_threshold),
    )


def _batch_code(args: argparse.Namespace, prefix: str) -> str:
    if getattr(args, "batch", None):
        return str(args.batch)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return f"{prefix}-{args.seed}-{timestamp}"


def _component_summary(component, *, reused: bool = False) -> dict[str, Any]:
    return {
        "component_id": component.component_id,
        "reused": bool(reused or component.reused),
        "metrics": component.metrics,
        "gain_parameters": component.gain_parameters,
        "validation": component.validation,
        "review_items": component.review_dicts(),
        "shadow_summaries": component.shadow_summaries,
        "fallback_frames": component.fallback_frames,
        "zero_frames": component.zero_frames,
    }


def _combined_review(components: list) -> list[dict[str, Any]]:
    items = []
    for component in components:
        items.extend(component.review_items)
    return [item.to_dict() for item in sort_review_items(items)]


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(_json_safe(payload), ensure_ascii=False, indent=2))


def _error(code: str, component_id: str, **details: Any) -> None:
    detail_text = " ".join(
        f"{key}={value}" for key, value in details.items() if value is not None
    )
    suffix = f" {detail_text}" if detail_text else ""
    print(f"{code} component={component_id}{suffix}", file=sys.stderr)


def command_generate(args: argparse.Namespace) -> int:
    bundle = generate_sequence(generation_config(args))
    manifest = save_bundle(bundle, args.output)
    _print_json(
        {
            "status": "ok",
            "output": str(Path(args.output).resolve()),
            "seed": bundle.seed,
            "component_ids": bundle.component_ids,
            "frame_count": len(bundle.frames),
            "height": manifest["height"],
            "width": manifest["width"],
            "units": manifest["units"],
        }
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    bundle = generate_sequence(generation_config(args))
    gain_errors = validate_gain_peaks(bundle, bundle.config.allowed_gain_peak_max)
    if gain_errors:
        first = gain_errors[0]
        _error(
            "E_GAIN",
            first["component_id"],
            frame=first["frame_index"],
            truth_peak=f"{first['truth_peak']:.4f}",
            allowed_peak=f"{first['allowed_peak']:.4f}",
        )
        return 2

    analysis = analysis_config(args)
    engine = InspectionEngine(analysis)
    components = engine.analyze_bundle(bundle)
    shadow_errors = validate_shadow_annotations(components, analysis.shadow_consistency_min)
    if shadow_errors:
        first = shadow_errors[0]
        _error(
            "E_SHADOW",
            first["component_id"],
            frame=first["frame_index"],
            hit_rate=f"{first['hit_rate']:.4f}",
            minimum=f"{first['minimum_hit_rate']:.4f}",
        )
        return 3

    batch_code = _batch_code(args, "RUN")
    db_path = Path(args.db).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    config_payload = {
        "generation": asdict(bundle.config),
        "analysis": asdict(analysis),
    }
    cache_hash = parameter_hash(config_payload)
    with InspectionStore(db_path) as store:
        store.save_batch(
            batch_code=batch_code,
            seed=bundle.seed,
            mode="run",
            config=config_payload,
            components=components,
            cache_hash=cache_hash,
            update_cache=True,
        )

    summary = {
        "status": "ok",
        "exit_code": 0,
        "batch_code": batch_code,
        "seed": bundle.seed,
        "db": str(db_path),
        "anomaly": bundle.config.anomaly,
        "component_ids": bundle.component_ids,
        "components": [_component_summary(component) for component in components],
        "review_list": _combined_review(components),
        "validation": {
            "gain_peak_bound_ok": True,
            "shadow_annotation_consistency_min": analysis.shadow_consistency_min,
            "shadow_hit_rates": {
                component.component_id: component.validation["shadow_hit_rate"]
                for component in components
            },
            "uniformity_improvement": {
                component.component_id: component.validation["uniformity_improvement"]
                for component in components
            },
            "zero_frames": {
                component.component_id: component.zero_frames
                for component in components
                if component.zero_frames
            },
        },
    }
    if args.output_json:
        Path(args.output_json).write_text(
            json.dumps(_json_safe(summary), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    _print_json(summary)
    return 0


def command_view(args: argparse.Namespace) -> int:
    bundle = generate_sequence(generation_config(args))
    components = InspectionEngine(analysis_config(args)).analyze_bundle(bundle)
    launch_view(
        components,
        component_id=args.component,
        frame_index=int(args.frame),
        force_ascii=bool(args.force_ascii),
        scale=max(1, int(args.scale)),
    )
    return 0


def _ensure_baseline(
    *,
    args: argparse.Namespace,
    bundle,
    store: InspectionStore,
    analysis: AnalysisConfig,
) -> str:
    missing = [
        component_id
        for component_id in bundle.component_ids
        if store.load_cache(component_id) is None
    ]
    if not missing:
        return store.latest_batch() or ""
    components = InspectionEngine(analysis).analyze_bundle(bundle)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    batch_code = f"BASE-{bundle.seed}-{timestamp}"
    config_payload = {
        "generation": asdict(bundle.config),
        "analysis": asdict(analysis),
        "baseline_seeded_by_incremental": True,
    }
    store.save_batch(
        batch_code=batch_code,
        seed=bundle.seed,
        mode="baseline",
        config=config_payload,
        components=components,
        cache_hash=parameter_hash(config_payload),
        update_cache=True,
    )
    return batch_code


def command_incremental(args: argparse.Namespace) -> int:
    bundle = generate_sequence(generation_config(args))
    if bundle.config.anomaly != "none":
        print("E_USAGE incremental mode does not accept anomaly injection", file=sys.stderr)
        return 2
    if args.component not in bundle.component_ids:
        print(
            f"E_USAGE component={args.component} is not in {bundle.component_ids}",
            file=sys.stderr,
        )
        return 2
    analysis = analysis_config(args)
    db_path = Path(args.db).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with InspectionStore(db_path) as store:
        _ensure_baseline(args=args, bundle=bundle, store=store, analysis=analysis)
        batch_code = _batch_code(args, "INC")
        config_payload = {
            "generation": asdict(bundle.config),
            "analysis": asdict(analysis),
            "gain_scale": float(args.gain_scale),
        }
        result = incremental_component_update(
            bundle=bundle,
            store=store,
            component_id=args.component,
            gain_adjustment=float(args.gain_scale),
            analysis_config=analysis,
            batch_code=batch_code,
            config_payload=config_payload,
        )
        comparison = result["comparison"]
        if not comparison["consistent"]:
            mismatch = comparison["first_mismatch"]
            _error(
                "E_DIFF",
                args.component,
                x=mismatch["x"],
                y=mismatch["y"],
                incremental_mk=mismatch["incremental_mk"],
                full_mk=mismatch["full_mk"],
                max_abs_diff_mk=comparison["max_abs_difference_mk"],
            )
            return 4
        reused_from = result["reused_from_batches"]
        summary = {
            "status": "ok",
            "exit_code": 0,
            "batch_code": result["batch_code"],
            "component_id": args.component,
            "gain_adjustment": float(args.gain_scale),
            "comparison": comparison,
            "reused_components": result["reused_components"],
            "reused_component_summaries": result["reused_component_summaries"],
            "reused_from_batches": reused_from,
            "incremental_component": _component_summary(result["incremental"]),
            "trend_report": store.trend_report(
                component_id=args.component,
                threshold=analysis.trend_threshold,
            )[0],
        }
        _print_json(summary)
    return 0


def command_trend(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve()
    if not db_path.exists():
        print(f"E_USAGE database not found: {db_path}", file=sys.stderr)
        return 2
    with InspectionStore(db_path) as store:
        reports = store.trend_report(
            component_id=args.component,
            threshold=float(args.threshold),
        )
    _print_json({"status": "ok", "db": str(db_path), "reports": reports})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    known_commands = {"run", "generate", "view", "incremental", "trend"}
    if not arguments:
        arguments = ["run"]
    elif arguments[0] not in known_commands and arguments[0] not in {"-h", "--help"}:
        arguments = ["run", *arguments]
    args = parser.parse_args(arguments)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "run":
            return command_run(args)
        if args.command == "generate":
            return command_generate(args)
        if args.command == "view":
            return command_view(args)
        if args.command == "incremental":
            return command_incremental(args)
        if args.command == "trend":
            return command_trend(args)
        parser.error(f"unknown command {args.command!r}")
    except ValueError as error:
        print(f"E_USAGE {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
