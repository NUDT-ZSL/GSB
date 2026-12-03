"""Command-line entry for batch scene reconstruction and sample generation."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from .errors import (
    EXIT_INTERNAL,
    EXIT_INPUT_MISSING,
    EXIT_NO_VALID_INPUT,
    EXIT_OK,
    EXIT_OUTPUT_FAILURE,
    EXIT_PARTIAL_PARSE_FAILURE,
    EXIT_VIEW_PARAMETER_INVALID,
    BusinessError,
    ParseError,
)
from .pipeline import _write_json, run_pipeline
from .renderer import canonical_view_names
from .samples import (
    find_truth_file,
    generate_custom_sample,
    generate_sample_pack,
)


DEFAULT_VIEWS = ["north", "south", "east", "west"]


class CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise BusinessError("E_ARGUMENT_INVALID", message, EXIT_INPUT_MISSING)


def build_parser() -> argparse.ArgumentParser:
    parser = CliParser(
        prog="streetscene",
        description=(
            "确定性街巷体块重建、多视角颜色/深度渲染、相邻视角重投影核验、"
            "独立参考深度核验与要素覆盖清单。"
        ),
    )
    parser.add_argument("--version", action="version", version="streetscene 1.0.0")
    subparsers = parser.add_subparsers(dest="command", parser_class=CliParser)

    run_parser = subparsers.add_parser(
        "run",
        aliases=["generate"],
        help="处理一份或多份访谈文本并落盘场景、渲染、一致性、覆盖与参考报告。",
    )
    _add_run_arguments(run_parser)

    samples_parser = subparsers.add_parser(
        "generate-samples",
        aliases=["samples"],
        help="生成确定性访谈样本、退化注入样本与标注真值。",
    )
    samples_parser.add_argument("--output-dir", required=True, help="样本输出目录")
    samples_parser.add_argument("--seed", type=int, default=2026, help="固定随机种子")
    samples_parser.add_argument(
        "--name",
        default=None,
        help="仅生成一个自定义样本时的样本名；省略则生成完整四类样本包",
    )
    samples_parser.add_argument(
        "--degradations",
        default=None,
        help=(
            "逗号分隔退化项：interval_conflict,street_direction_conflict,"
            "material_missing；none 表示无退化"
        ),
    )
    return parser


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("inputs", nargs="*", help="访谈文本路径或包含 .txt/.md 的目录")
    parser.add_argument("--input", "--interview", action="append", default=[], help="额外/可重复输入路径")
    parser.add_argument("--output-dir", "--output", "--out", required=True, help="输出目录")
    parser.add_argument("--seed", "--random-seed", type=int, default=0, help="固定随机种子")
    parser.add_argument(
        "--views",
        "--view",
        action="append",
        default=None,
        help=(
            "目标视角列表，逗号分隔或重复传入；支持 north/south/east/west/top/overview/"
            "street_west/street_east 及中文别名。默认 north,south,east,west"
        ),
    )
    parser.add_argument("--width", type=int, default=320, help="颜色/深度图宽度，16..4096")
    parser.add_argument("--height", type=int, default=240, help="颜色/深度图高度，16..4096")
    parser.add_argument("--fov", "--fov-deg", type=float, default=60.0, help="水平视场角（度），10..120")
    parser.add_argument("--near", "--near-clip", type=float, default=0.1, help="近裁剪面（米），>=0.01")
    parser.add_argument("--far", "--far-clip", type=float, default=500.0, help="远裁剪面（米），>near")
    parser.add_argument(
        "--depth-threshold",
        type=float,
        default=0.25,
        help="重投影矛盾阈值（米），必须 >0",
    )
    parser.add_argument(
        "--min-region-pixels",
        type=int,
        default=12,
        help="矛盾区域最小像素数，>=1",
    )
    parser.add_argument("--truth-dir", default=None, help="标注真值目录；文件名为 <stem>.json")
    parser.add_argument("--no-truth", action="store_true", help="不自动查找标注真值")
    parser.add_argument("--floor-height", type=float, default=3.0, help="生成器层高（米）")
    parser.add_argument("--default-depth", type=float, default=8.0, help="缺失进深时的默认值")
    parser.add_argument("--default-width", type=float, default=12.0, help="缺失面宽时的默认值")
    parser.add_argument("--default-setback", type=float, default=0.5, help="缺失退让时的默认值")
    parser.add_argument("--default-spacing", type=float, default=0.8, help="缺失间距时的默认值")
    parser.add_argument("--sidewalk-width", type=float, default=2.0, help="地面步道宽度")
    parser.add_argument("--ground-margin", type=float, default=6.0, help="地面外扩边距")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    known_commands = {"run", "generate", "generate-samples", "samples"}
    if not argv:
        argv = ["run"]
    elif argv[0] not in known_commands and argv[0] not in ("-h", "--help", "--version"):
        argv = ["run", *argv]

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except BusinessError as exc:
        _print_error(exc)
        return exc.exit_code
    except SystemExit as exc:  # argparse help/version
        return int(exc.code or 0)

    try:
        if args.command in ("generate-samples", "samples"):
            return _run_samples(args)
        if args.command in ("run", "generate", None):
            return _run_batch(args)
    except BusinessError as exc:
        output = getattr(args, "output_dir", None)
        if output:
            _write_error_report(Path(output), exc)
        _print_error(exc)
        return exc.exit_code
    except Exception as exc:
        error = BusinessError(
            "E_INTERNAL",
            f"{type(exc).__name__}: {exc}",
            EXIT_INTERNAL,
        )
        output = getattr(args, "output_dir", None)
        if output:
            _write_error_report(Path(output), error)
        _print_error(error)
        return error.exit_code
    error = BusinessError("E_UNKNOWN_COMMAND", f"未知命令: {args.command}", EXIT_INPUT_MISSING)
    _print_error(error)
    return error.exit_code


def _run_samples(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    try:
        if args.name is not None or args.degradations is not None:
            name = args.name or "sample_custom"
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                raise BusinessError(
                    "E_SAMPLE_NAME_INVALID",
                    "样本名只能包含字母、数字、下划线、短横线和点",
                    EXIT_INPUT_MISSING,
                )
            degradations_raw = [] if (args.degradations or "").strip().lower() == "none" else str(args.degradations or "").split(",")
            degradations = [item.strip() for item in degradations_raw if item.strip()]
            result = generate_custom_sample(
                output_dir,
                args.seed,
                name=name,
                degradations=degradations,
            )
            payload = {
                "status": "success",
                "exit_code": EXIT_OK,
                "business_error_code": "OK",
                "mode": "custom",
                "seed": args.seed,
                "sample": result,
            }
        else:
            result = generate_sample_pack(output_dir, args.seed)
            payload = {
                "status": "success",
                "exit_code": EXIT_OK,
                "business_error_code": "OK",
                "mode": "pack",
                "seed": args.seed,
                "output_dir": str(output_dir),
                "index": result,
            }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return EXIT_OK
    except BusinessError as exc:
        _write_error_report(output_dir, exc)
        _print_error(exc)
        return exc.exit_code
    except ValueError as exc:
        error = BusinessError("E_DEGRADATION_INVALID", str(exc), EXIT_INPUT_MISSING)
        _write_error_report(output_dir, error)
        _print_error(error)
        return error.exit_code
    except OSError as exc:
        error = BusinessError("E_OUTPUT_FAILURE", f"写样本失败：{exc}", EXIT_OUTPUT_FAILURE)
        _print_error(error)
        return error.exit_code


def _run_batch(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    try:
        view_order, render_params = _validate_request(args)
    except BusinessError as exc:
        _write_error_report(output_dir, exc, {"request": _request_snapshot(args)})
        _print_error(exc)
        return exc.exit_code

    raw_inputs = [*getattr(args, "inputs", []), *getattr(args, "input", [])]
    if not raw_inputs:
        error = BusinessError("E_INPUT_MISSING", "未提供访谈文本路径", EXIT_INPUT_MISSING)
        _write_error_report(output_dir, error, {"request": _request_snapshot(args)})
        _print_error(error)
        return error.exit_code

    inputs, missing = _collect_inputs(raw_inputs)
    if not inputs:
        error = BusinessError(
            "E_INPUT_MISSING",
            "所有指定输入均不存在或不包含可处理的 .txt/.md 文件",
            EXIT_INPUT_MISSING,
        )
        _write_error_report(
            output_dir,
            error,
            {"request": _request_snapshot(args), "missing_inputs": missing},
        )
        _print_error(error)
        return error.exit_code

    output_dir.mkdir(parents=True, exist_ok=True)
    scene_config = {
        "floor_height_m": args.floor_height,
        "default_depth_m": args.default_depth,
        "default_width_m": args.default_width,
        "default_setback_m": args.default_setback,
        "default_spacing_m": args.default_spacing,
        "sidewalk_width_m": args.sidewalk_width,
        "ground_margin_m": args.ground_margin,
    }
    failures: list[dict[str, Any]] = [
        {"input_path": path, "error_code": "E_INPUT_MISSING", "message": "输入路径不存在"}
        for path in missing
    ]
    samples: list[dict[str, Any]] = []
    multi = len(inputs) > 1
    for index, input_path in enumerate(inputs, start=1):
        truth_path = _resolve_truth(input_path, args)
        try:
            # Parse once to establish the stable sample id used in the folder name.
            from .parser import parse_file

            sample_id = parse_file(input_path, args.seed).sample_id
            safe_id = _safe_name(sample_id)
            destination = output_dir / f"{index:02d}_{safe_id}" if multi else output_dir
            report = run_pipeline(
                input_path,
                destination,
                seed=args.seed,
                view_order=view_order,
                width=render_params["width"],
                height=render_params["height"],
                fov_deg=render_params["fov_deg"],
                near_clip_m=render_params["near_clip_m"],
                far_clip_m=render_params["far_clip_m"],
                depth_threshold_m=args.depth_threshold,
                min_region_pixels=args.min_region_pixels,
                truth_path=truth_path,
                scene_config=scene_config,
            )
            samples.append(
                {
                    "sample_id": report["sample_id"],
                    "input_path": str(input_path),
                    "artifacts_dir": "." if not multi else destination.name,
                    "status": "success",
                    "truth_validation_passed": report["truth_validation"]["passed"],
                    "reference_verification_passed": report["reference_verification"]["passed"],
                }
            )
        except ParseError as exc:
            failures.append(
                {
                    "input_path": str(input_path),
                    "error_code": exc.code,
                    "message": exc.message,
                }
            )
        except OSError as exc:
            failures.append(
                {
                    "input_path": str(input_path),
                    "error_code": "E_OUTPUT_FAILURE",
                    "message": f"写入输出失败：{exc}",
                }
            )
        except Exception as exc:  # isolate one bad input from the rest of a batch
            failures.append(
                {
                    "input_path": str(input_path),
                    "error_code": "E_PROCESSING_FAILURE",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )

    if not samples:
        exit_code = EXIT_NO_VALID_INPUT
        business_code = "E_NO_VALID_INPUT"
        status = "failed"
    elif failures:
        exit_code = EXIT_PARTIAL_PARSE_FAILURE
        business_code = "E_PARTIAL_PARSE_FAILURE"
        status = "partial"
    else:
        exit_code = EXIT_OK
        business_code = "OK"
        status = "success"
    batch_report = {
        "schema_version": "1.0",
        "status": status,
        "exit_code": exit_code,
        "business_error_code": business_code,
        "sample_count": len(samples),
        "failure_count": len(failures),
        "seed": args.seed,
        "view_order": view_order,
        "render": render_params,
        "request": _request_snapshot(args),
        "input_count": len(raw_inputs),
        "resolved_input_file_count": len(inputs),
        "missing_inputs": missing,
        "samples": samples,
        "failures": failures,
        "failure_policy": (
            "单份文本解析失败只记入 failures，不中断同批其余文本；"
            "有成功样本但存在失败项时退出码为 4、业务码 E_PARTIAL_PARSE_FAILURE。"
        ),
    }
    try:
        _write_json(output_dir / "batch_report.json", batch_report)
        _write_json(
            output_dir / "batch_failures.json",
            {
                "schema_version": "1.0",
                "failures": failures,
            },
        )
    except OSError as exc:
        error = BusinessError("E_OUTPUT_FAILURE", f"写批次报告失败：{exc}", EXIT_OUTPUT_FAILURE)
        _print_error(error)
        return error.exit_code

    summary = {
        "status": status,
        "exit_code": exit_code,
        "business_error_code": business_code,
        "output_dir": str(output_dir),
        "sample_count": len(samples),
        "failure_count": len(failures),
        "samples": samples,
        "batch_report": str(output_dir / "batch_report.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return exit_code


def _validate_request(args: argparse.Namespace) -> tuple[list[str], dict[str, Any]]:
    try:
        views = canonical_view_names(args.views or DEFAULT_VIEWS)
    except ValueError as exc:
        raise BusinessError("E_VIEW_NAME_INVALID", str(exc), EXIT_VIEW_PARAMETER_INVALID) from exc
    if not views:
        raise BusinessError("E_VIEW_LIST_EMPTY", "目标视角列表为空", EXIT_VIEW_PARAMETER_INVALID)
    if len(views) > 16:
        raise BusinessError(
            "E_VIEW_COUNT_OUT_OF_RANGE",
            f"目标视角数量 {len(views)} 超出 1..16",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if len(set(views)) != len(views):
        raise BusinessError(
            "E_VIEW_NAME_DUPLICATE",
            "目标视角列表中存在重复视角",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if not 16 <= args.width <= 4096:
        raise BusinessError(
            "E_VIEW_WIDTH_OUT_OF_RANGE",
            f"画幅宽度 {args.width} 超出 16..4096",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if not 16 <= args.height <= 4096:
        raise BusinessError(
            "E_VIEW_HEIGHT_OUT_OF_RANGE",
            f"画幅高度 {args.height} 超出 16..4096",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if args.width * args.height > 16_777_216:
        raise BusinessError(
            "E_VIEW_PIXEL_BUDGET",
            "画幅总像素超过 16,777,216",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if not 10.0 <= args.fov <= 120.0:
        raise BusinessError(
            "E_VIEW_FOV_OUT_OF_RANGE",
            f"视场角 {args.fov} 超出 10..120 度",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if not 0.01 <= args.near <= 1000.0:
        raise BusinessError(
            "E_VIEW_NEAR_OUT_OF_RANGE",
            f"近裁剪面 {args.near} 超出 0.01..1000 米",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if not args.far > args.near or args.far > 100000.0:
        raise BusinessError(
            "E_VIEW_FAR_OUT_OF_RANGE",
            f"远裁剪面 {args.far} 必须大于近裁剪面且不超过 100000 米",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if args.depth_threshold <= 0:
        raise BusinessError(
            "E_DEPTH_THRESHOLD_INVALID",
            "矛盾深度阈值必须大于 0",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if args.min_region_pixels < 1:
        raise BusinessError(
            "E_MIN_REGION_INVALID",
            "矛盾区域最小像素数必须 >=1",
            EXIT_VIEW_PARAMETER_INVALID,
        )
    if args.floor_height <= 0:
        raise BusinessError("E_SCENE_CONFIG_INVALID", "层高必须大于 0", EXIT_VIEW_PARAMETER_INVALID)
    return views, {
        "width": args.width,
        "height": args.height,
        "fov_deg": args.fov,
        "near_clip_m": args.near,
        "far_clip_m": args.far,
        "depth_threshold_m": args.depth_threshold,
        "min_region_pixels": args.min_region_pixels,
    }


def _collect_inputs(raw_inputs: list[str]) -> tuple[list[Path], list[str]]:
    paths: list[Path] = []
    missing: list[str] = []
    for raw in raw_inputs:
        path = Path(raw)
        if not path.exists():
            missing.append(raw)
            continue
        if path.is_dir():
            found = sorted(
                item for item in path.rglob("*") if item.is_file() and item.suffix.lower() in (".txt", ".md")
            )
            if not found:
                missing.append(raw)
            paths.extend(found)
        elif path.is_file():
            paths.append(path)
        else:
            missing.append(raw)
    unique: list[Path] = []
    seen = set()
    for path in paths:
        resolved = str(path.resolve())
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique, missing


def _resolve_truth(input_path: Path, args: argparse.Namespace) -> Path | None:
    if args.no_truth:
        return None
    if args.truth_dir:
        candidate = Path(args.truth_dir) / f"{input_path.stem}.json"
        return candidate if candidate.is_file() else None
    return find_truth_file(input_path)


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._-")
    return cleaned or "sample"


def _request_snapshot(args: argparse.Namespace) -> dict[str, Any]:
    keys = (
        "seed",
        "views",
        "width",
        "height",
        "fov",
        "near",
        "far",
        "depth_threshold",
        "min_region_pixels",
    )
    return {key: getattr(args, key, None) for key in keys}


def _write_error_report(
    output_dir: Path,
    error: BusinessError,
    extra: dict[str, Any] | None = None,
) -> None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "status": "error",
            **error.to_dict(),
        }
        if extra:
            payload.update(extra)
        _write_json(output_dir / "run_error.json", payload)
        if extra and "request" in extra:
            _write_json(output_dir / "batch_report.json", payload)
    except OSError:
        pass


def _print_error(error: BusinessError) -> None:
    payload = {"status": "error", **error.to_dict()}
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())

