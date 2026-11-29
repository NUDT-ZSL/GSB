#!/usr/bin/env python3
"""CLI for deterministic multi-version residency planning and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from residency_sim.catalog import CatalogError, build_catalog
from residency_sim.fixtures import run_manual_fixture
from residency_sim.generator import (
    generate_scenario,
    make_peak_event,
    make_switch_event,
)
from residency_sim.pipeline import execute_custom, execute_scenario
from residency_sim.request_model import request_from_dict


DEFAULT_SEED = 20261130


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_event_file(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    payload = _load_json(Path(path))
    if isinstance(payload, dict):
        events = payload.get("events")
        if not isinstance(events, list):
            raise ValueError("事件文件对象必须包含 events 数组")
        return events
    if not isinstance(payload, list):
        raise ValueError("事件文件必须为数组或包含 events 数组的对象")
    return payload


def _parse_switch(value: str) -> tuple[int, str, str]:
    try:
        time_raw, domain, version = value.split(":", 2)
        time = int(time_raw)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(
            "版本切换格式应为 TIME:DOMAIN:VERSION"
        ) from exc
    if time < 0 or not domain or not version:
        raise argparse.ArgumentTypeError(
            "版本切换格式应为 TIME:DOMAIN:VERSION"
        )
    return time, domain, version


def _parse_peak(value: str) -> tuple[int, str, int]:
    try:
        time_raw, domain, count_raw = value.split(":", 2)
        time = int(time_raw)
        count = int(count_raw)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(
            "高峰格式应为 TIME:DOMAIN:COUNT"
        ) from exc
    if time < 0 or not domain or count <= 0:
        raise argparse.ArgumentTypeError(
            "高峰格式应为 TIME:DOMAIN:COUNT"
        )
    return time, domain, count


def _collect_events(args: argparse.Namespace) -> list[dict[str, Any]]:
    events = list(_load_event_file(getattr(args, "events_file", None)))
    for index, value in enumerate(getattr(args, "switch", []) or [], start=1):
        time, domain, version = _parse_switch(value)
        events.append(
            make_switch_event(
                f"CLI-SW-{index:04d}",
                time,
                domain,
                version,
                order=10,
            )
        )
    for index, value in enumerate(getattr(args, "peak", []) or [], start=1):
        time, domain, count = _parse_peak(value)
        events.append(
            make_peak_event(
                f"CLI-PEAK-{index:04d}",
                time,
                domain,
                count,
                order=20,
            )
        )
    return events


def _write_generation_bundle(
    output_dir: Path,
    raw_catalog: dict[str, Any],
    catalog: Any,
    requests: list[Any],
    events: list[dict[str, Any]],
    seed: int,
) -> None:
    _write_json(output_dir / "model_manifest.json", raw_catalog)
    _write_json(output_dir / "model_graph.json", catalog.normalized_graph())
    _write_json(
        output_dir / "requests.json",
        [request.as_dict() for request in requests],
    )
    _write_json(output_dir / "events.json", events)
    _write_json(
        output_dir / "bundle_meta.json",
        {
            "seed": seed,
            "request_count": len(requests),
            "event_count": len(events),
            "deterministic": True,
        },
    )


def _write_run_bundle(output_dir: Path, bundle: dict[str, Any]) -> None:
    report = bundle["report"]
    _write_json(output_dir / "model_manifest.json", bundle["raw_catalog"])
    _write_json(output_dir / "model_graph.json", report["model_graph"])
    _write_json(output_dir / "requests.json", report["requests"])
    _write_json(output_dir / "events.json", report["events"])
    _write_json(output_dir / "decisions.json", report["decisions"])
    _write_json(output_dir / "executions.json", report["executions"])
    _write_json(output_dir / "memory_curve.json", report["memory_curve"])
    _write_json(output_dir / "allocations.json", report["allocations"])
    _write_json(
        output_dir / "shared_lifecycle.json", report["shared_lifecycle"]
    )
    _write_json(
        output_dir / "version_switches.json", report["version_switches"]
    )
    _write_json(output_dir / "snapshots.json", report["snapshots"])
    _write_json(output_dir / "baseline.json", report["baseline"])
    _write_json(
        output_dir / "consistency_report.json",
        report["consistency_report"],
    )
    _write_json(output_dir / "audit.json", report["audit"])
    _write_json(output_dir / "run_report.json", report)


def _load_custom_inputs(
    catalog_path: str, requests_path: str
) -> tuple[dict[str, Any], Any, list[Any]]:
    raw_catalog = _load_json(Path(catalog_path))
    catalog = build_catalog(raw_catalog)
    request_payload = _load_json(Path(requests_path))
    if isinstance(request_payload, dict):
        request_payload = request_payload.get("requests")
    if not isinstance(request_payload, list):
        raise ValueError("请求文件必须为数组或包含 requests 数组的对象")
    requests = [request_from_dict(item) for item in request_payload]
    return raw_catalog, catalog, requests


def _print_run_summary(report: dict[str, Any], output_dir: Path | None) -> None:
    summary = report["summary"]
    status_counts = ", ".join(
        f"{status}={count}"
        for status, count in summary["final_status_counts"].items()
    )
    print(f"审计状态: {summary['audit_status']}")
    print(
        "基准核对: "
        + ("PASS" if summary["baseline_all_match"] else "FAIL")
    )
    print(f"最终裁决: {status_counts}")
    print(
        "显存峰值: "
        f"{summary['peak_bytes']} / {summary['device_memory_bytes']} bytes "
        f"(时刻 {summary['peak_time']}, 余量 "
        f"{summary['peak_headroom_bytes']} bytes)"
    )
    print(
        "版本切换/零引用回收: "
        f"{summary['version_switch_count']} / "
        f"{summary['reclaimed_group_count']}"
    )
    if summary["first_mismatch"]:
        print(
            "首个不一致请求: "
            + json.dumps(
                summary["first_mismatch"], ensure_ascii=False, sort_keys=True
            )
        )
    if output_dir is not None:
        print(f"报告目录: {output_dir}")


def cmd_run(args: argparse.Namespace) -> int:
    events = _collect_events(args)
    if args.catalog or args.requests:
        if not (args.catalog and args.requests):
            raise ValueError("--catalog 与 --requests 必须同时提供")
        raw_catalog, catalog, requests = _load_custom_inputs(
            args.catalog, args.requests
        )
        bundle = execute_custom(
            raw_catalog,
            catalog,
            requests,
            events,
            seed=args.seed,
        )
    else:
        bundle = execute_scenario(
            seed=args.seed,
            request_count=args.request_count,
            time_horizon=args.time_horizon,
            device_memory_bytes=args.device_memory,
            shared_slot_capacity=args.shared_slots,
            events=events,
        )
    output_dir = None if args.no_write else Path(args.output)
    if output_dir is not None:
        _write_run_bundle(output_dir, bundle)
    _print_run_summary(bundle["report"], output_dir)
    return 0 if bundle["audit"]["status"] == "PASS" else 4


def cmd_generate(args: argparse.Namespace) -> int:
    events = _collect_events(args)
    raw_catalog, catalog, requests, normalized_events = generate_scenario(
        seed=args.seed,
        request_count=args.request_count,
        time_horizon=args.time_horizon,
        device_memory_bytes=args.device_memory,
        shared_slot_capacity=args.shared_slots,
        events=events,
    )
    output_dir = Path(args.output)
    _write_generation_bundle(
        output_dir,
        raw_catalog,
        catalog,
        requests,
        normalized_events,
        args.seed,
    )
    print(
        f"已生成 {len(requests)} 条请求、{len(normalized_events)} 个注入事件"
    )
    print(f"样本目录: {output_dir}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    raw_catalog = _load_json(Path(args.catalog))
    catalog = build_catalog(raw_catalog)
    graph = catalog.normalized_graph()
    if args.output:
        _write_json(Path(args.output), graph)
        print(f"归一化层组依赖图: {args.output}")
    else:
        print(
            json.dumps(graph, ensure_ascii=False, indent=2, sort_keys=True)
        )
    return 0


def cmd_selftest(_: argparse.Namespace) -> int:
    fixture = run_manual_fixture()
    print(f"手工样例状态: {fixture['status']}")
    print(
        json.dumps(
            fixture["checks"], ensure_ascii=False, indent=2, sort_keys=True
        )
    )
    print("手工峰值与裁决:")
    print(
        json.dumps(
            fixture["actual"],
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if fixture["status"] == "PASS" else 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "多版本市政校验模型单卡驻留、显存仲裁与全量重装载一致性核对"
        )
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run", help="运行确定性主流程并生成审计报告"
    )
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--request-count", type=int, default=36)
    run_parser.add_argument("--time-horizon", type=int, default=10)
    run_parser.add_argument(
        "--device-memory",
        type=int,
        default=None,
        help="覆盖设备显存上限（字节）",
    )
    run_parser.add_argument(
        "--shared-slots",
        type=int,
        default=5,
        help="共享层组驻留槽位上限",
    )
    run_parser.add_argument(
        "--switch",
        action="append",
        default=[],
        metavar="TIME:DOMAIN:VERSION",
        help="注入版本切换事件，可重复",
    )
    run_parser.add_argument(
        "--peak",
        action="append",
        default=[],
        metavar="TIME:DOMAIN:COUNT",
        help="注入请求高峰事件，可重复",
    )
    run_parser.add_argument(
        "--events",
        dest="events_file",
        default=None,
        help="附加 JSON 事件文件",
    )
    run_parser.add_argument(
        "--catalog", default=None, help="自定义模型清单 JSON"
    )
    run_parser.add_argument(
        "--requests", default=None, help="自定义请求流 JSON"
    )
    run_parser.add_argument(
        "--output", default="artifacts/latest", help="报告输出目录"
    )
    run_parser.add_argument(
        "--no-write", action="store_true", help="只打印摘要，不写文件"
    )
    run_parser.set_defaults(func=cmd_run)

    generate_parser = subparsers.add_parser(
        "generate", help="导出固定种子样本清单、请求流与事件"
    )
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--request-count", type=int, default=36)
    generate_parser.add_argument("--time-horizon", type=int, default=10)
    generate_parser.add_argument(
        "--device-memory", type=int, default=None
    )
    generate_parser.add_argument(
        "--shared-slots", type=int, default=5
    )
    generate_parser.add_argument(
        "--switch",
        action="append",
        default=[],
        metavar="TIME:DOMAIN:VERSION",
    )
    generate_parser.add_argument(
        "--peak",
        action="append",
        default=[],
        metavar="TIME:DOMAIN:COUNT",
    )
    generate_parser.add_argument(
        "--events", dest="events_file", default=None
    )
    generate_parser.add_argument(
        "--output", default="artifacts/generated"
    )
    generate_parser.set_defaults(func=cmd_generate)

    validate_parser = subparsers.add_parser(
        "validate", help="校验模型清单并输出归一化层组依赖图"
    )
    validate_parser.add_argument("--catalog", required=True)
    validate_parser.add_argument("--output", default=None)
    validate_parser.set_defaults(func=cmd_validate)

    selftest_parser = subparsers.add_parser(
        "selftest", help="运行人工小规模样例"
    )
    selftest_parser.set_defaults(func=cmd_selftest)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if not argv_list:
        argv_list = ["run"]
    parser = build_parser()
    args = parser.parse_args(argv_list)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except CatalogError as exc:
        print(
            json.dumps(exc.as_dict(), ensure_ascii=False, sort_keys=True),
            file=sys.stderr,
        )
        return 3
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
