from __future__ import annotations

import argparse
import copy
import json
import sys
import traceback
from pathlib import Path
from typing import Any

import numpy as np

from . import codes
from .engine import run_simulation
from .errors import InputError, ValidationError
from .generator import DEFAULT_BATCH_COUNT, DEFAULT_SEED, DEFAULT_SHARD_COUNT, apply_injection, generate_case, write_sample_bundle
from .reference import build_tick_ledger, verify_result
from .validation import parse_case


def emit_json(payload: dict[str, Any], output: str | Path | None = None, compact: bool = False) -> str:
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=None if compact else 2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"
    if output is not None:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(text, end="")
    return text


def load_json_file(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"输入文件不存在: {path}", codes.BUSINESS_INPUT_IO) from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"JSON 解析失败 {path}: line {exc.lineno} column {exc.colno}: {exc.msg}", codes.BUSINESS_INPUT_IO) from exc


def load_case_raw(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "case", None):
        data = load_json_file(args.case)
        if not isinstance(data, dict):
            raise InputError("--case 指向的 JSON 顶层必须是对象")
        return data

    if not (getattr(args, "manifest", None) and getattr(args, "requests", None) and getattr(args, "lease", None)):
        raise InputError("必须提供 --case，或同时提供 --manifest、--requests、--lease")

    manifest = load_json_file(args.manifest)
    requests_doc = load_json_file(args.requests)
    lease = load_json_file(args.lease)
    shards = manifest.get("shards", manifest) if isinstance(manifest, dict) else manifest
    requests = requests_doc.get("requests", requests_doc) if isinstance(requests_doc, dict) else requests_doc
    if not isinstance(shards, list):
        raise InputError("manifest 中找不到分片数组 shards")
    if not isinstance(requests, list):
        raise InputError("requests 文件中找不到请求数组 requests")
    if not isinstance(lease, dict):
        raise InputError("memory lease 必须是 JSON 对象")
    return {
        "schema": "wildlife-loader/case/v1",
        "shards": shards,
        "requests": requests,
        "memory_lease": lease,
    }


def add_injection_args(parser: argparse.ArgumentParser, include_recover: bool = True) -> None:
    parser.add_argument(
        "--inject",
        choices=["none", "cycle", "missing-dependency", "load-failure", "verify-failure", "memory-boundary"],
        default="none",
        help="在内存中注入一类异常；不会修改源码或输入文件",
    )
    parser.add_argument(
        "--boundary",
        choices=["exact", "minus-one", "shadow-only"],
        default="exact",
        help="--inject memory-boundary 时的显存临界构造",
    )
    parser.add_argument("--fail-shard", help="装载失败/校验失败的指定分片 ID；缺省取拓扑第 4 片")
    if include_recover:
        parser.add_argument("--recover", action="store_true", help="失败回滚后执行重排计划，重试失效分片并完成切换")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wildlife-loader",
        description="确定性夜间红外相机模型分片装载、显存账本、原子切换与回滚内核",
    )
    parser.add_argument("--debug", action="store_true", help="内部错误时输出堆栈")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="用固定种子生成请求、分片清单与显存租约")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--shard-count", type=int, default=DEFAULT_SHARD_COUNT)
    generate.add_argument("--batch-count", type=int, default=DEFAULT_BATCH_COUNT)
    generate.add_argument("--out-dir", default=None, help="输出目录，默认 samples/night-seed-<seed>")
    generate.add_argument("--output", help="可选生成报告 JSON 路径")
    generate.add_argument("--compact", action="store_true")
    add_injection_args(generate, include_recover=False)
    generate.set_defaults(handler=cmd_generate)

    run = subparsers.add_parser("run", help="读取用例并运行装载内核，输出完整 JSON 结果")
    run.add_argument("--case", help="合并用例 case.json")
    run.add_argument("--manifest", help="分片清单 JSON（数组或含 shards 的对象）")
    run.add_argument("--requests", help="批处理请求 JSON（数组或含 requests 的对象）")
    run.add_argument("--lease", help="显存租约 JSON")
    run.add_argument("--output", "-o", help="把完整结果写入该 JSON 文件")
    run.add_argument("--compact", action="store_true")
    run.add_argument("--no-reference", dest="reference", action="store_false", help="跳过独立区间重算校验")
    run.add_argument("--strict-outcome", action="store_true", help="非 SWITCHED/RECOVERED 状态返回退出码 6")
    add_injection_args(run, include_recover=True)
    run.set_defaults(handler=cmd_run)

    boundary = subparsers.add_parser("boundary", help="运行三种人工显存临界输入矩阵")
    boundary.add_argument("--seed", type=int, default=DEFAULT_SEED)
    boundary.add_argument("--shard-count", type=int, default=DEFAULT_SHARD_COUNT)
    boundary.add_argument("--batch-count", type=int, default=DEFAULT_BATCH_COUNT)
    boundary.add_argument("--output", "-o", help="把边界矩阵写入 JSON 文件")
    boundary.add_argument("--compact", action="store_true")
    boundary.set_defaults(handler=cmd_boundary)

    verify = subparsers.add_parser("verify", help="用独立参考重算器核对 case 与 run 结果")
    verify.add_argument("--case", help="完整 case.json；省略时使用结果中的 parsed_view")
    verify.add_argument("--result", required=True)
    verify.add_argument("--output", "-o")
    verify.add_argument("--compact", action="store_true")
    verify.set_defaults(handler=cmd_verify)

    env = subparsers.add_parser("check-env", help="检查 Python 与 NumPy 环境")
    env.add_argument("--compact", action="store_true")
    env.set_defaults(handler=cmd_env)
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    out_dir = args.out_dir or f"samples/night-seed-{args.seed}"
    case = generate_case(seed=args.seed, shard_count=args.shard_count, batch_count=args.batch_count)
    if args.inject and args.inject != "none":
        case = apply_injection(case, args.inject, args.boundary, args.fail_shard)
    files = write_sample_bundle(out_dir, case)
    report = {
        "ok": True,
        "command": "generate",
        "seed": args.seed,
        "parameters": {
            "shard_count": args.shard_count,
            "batch_count": args.batch_count,
            "logical_time_unit": "tick",
            "generator": "random.Random(seed)",
            "numpy_version": np.__version__,
        },
        "out_dir": str(Path(out_dir).resolve()),
        "files": files,
        "input_fingerprint": case.get("generator", {}).get("input_fingerprint") or __import__("wildlife_loader.canonical", fromlist=["fingerprint"]).fingerprint(case),
        "injection": case.get("injection", {"type": "none"}),
        "expected_topological_order": case.get("generator", {}).get("expected_topological_order"),
    }
    emit_json(report, args.output, args.compact)
    return codes.EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    raw = load_case_raw(args)
    if args.inject and args.inject != "none":
        raw = apply_injection(raw, args.inject, args.boundary, args.fail_shard)
    case = parse_case(raw)
    result = run_simulation(case, recover_after_failure=bool(args.recover))
    result["memory_ledger"]["tick_ledger"] = build_tick_ledger(case, result)
    if args.reference:
        result["reference_check"] = verify_result(case, result)
    result["cli"] = {
        "command": "run",
        "inject": args.inject,
        "boundary": args.boundary if args.inject == "memory-boundary" else None,
        "fail_shard": args.fail_shard,
        "recover": bool(args.recover),
    }
    emit_json(result, args.output, args.compact)

    if args.reference and not result["reference_check"]["passed"]:
        return codes.EXIT_REFERENCE_MISMATCH
    if args.strict_outcome and result["status"] not in ("SWITCHED", "RECOVERED_SWITCHED"):
        return 6
    return codes.EXIT_OK


def cmd_boundary(args: argparse.Namespace) -> int:
    base = generate_case(seed=args.seed, shard_count=args.shard_count, batch_count=args.batch_count)
    expectations = {
        "exact": ("SWITCHABLE", "容量恰好等于 old_version_bytes + new_shadow_total_bytes，应原子切换"),
        "minus-one": ("OVER_LIMIT_BLOCKED", "容量比并存字节少 1，应在最后一片给出 1 字节阻断且不发布"),
        "shadow-only": ("WARM_ONLY_PUBLISH_BLOCKED", "容量只等于影子分片总字节，应全部预热但发布门拒绝"),
    }
    matrix: list[dict[str, Any]] = []
    all_passed = True
    for boundary in ("exact", "minus-one", "shadow-only"):
        raw = apply_injection(copy.deepcopy(base), "memory-boundary", boundary)
        case = parse_case(raw)
        result = run_simulation(case)
        audit = verify_result(case, result)
        all_passed = all_passed and audit["passed"]
        expected_label, expected_detail = expectations[boundary]
        matrix.append(
            {
                "boundary": boundary,
                "expected_judgment": expected_label,
                "expected_detail": expected_detail,
                "boundary_declaration": raw["injection"]["boundary_bytes"],
                "actual_status": result["status"],
                "business_code": result["business_code"],
                "reference_passed": audit["passed"],
                "reference_checks": f"{audit['passed_check_count']}/{audit['check_count']}",
                "peak_bytes": result["memory_ledger"]["peak_bytes"],
                "switch_count": len(result["version_events"]),
                "batch_version_counts": {
                    case.lease.old_version_id: result["summary"]["old_version_batch_count"],
                    case.new_version_id: result["summary"]["new_version_batch_count"],
                },
                "block_points": result["block_points"],
                "publish_block": result.get("publish_block"),
                "first_batch_version_examples": [
                    {"batch_id": item["batch_id"], "used_version_id": item["used_version_id"], "arrival_time": item["arrival_time"]}
                    for item in result["batches"][:3]
                ],
            }
        )
    payload = {
        "ok": True,
        "command": "boundary",
        "seed": args.seed,
        "all_reference_passed": all_passed,
        "matrix": matrix,
    }
    emit_json(payload, args.output, args.compact)
    return codes.EXIT_OK if all_passed else codes.EXIT_REFERENCE_MISMATCH


def cmd_verify(args: argparse.Namespace) -> int:
    result = load_json_file(args.result)
    if not isinstance(result, dict):
        raise InputError("--result 必须是 run 输出 JSON 对象")
    if args.case:
        raw_case = load_json_file(args.case)
    elif isinstance(result.get("parsed_view"), dict):
        raw_case = result["parsed_view"]
    else:
        raise InputError("verify 需要 --case，或结果中包含 parsed_view")
    case = parse_case(raw_case)
    audit = verify_result(case, result)
    emit_json(audit, args.output, args.compact)
    return codes.EXIT_OK if audit["passed"] else codes.EXIT_REFERENCE_MISMATCH


def cmd_env(args: argparse.Namespace) -> int:
    payload = {
        "ok": True,
        "python_version": sys.version.split()[0],
        "python_executable": sys.executable,
        "numpy_version": np.__version__,
        "numpy_byte_sum_check": int(np.sum(np.asarray([1, 2, 3], dtype=object))),
        "platform": sys.platform,
    }
    emit_json(payload, None, args.compact)
    return codes.EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ValidationError as exc:
        payload = exc.to_payload()
        emit_json(payload, output=getattr(args, "output", None))
        return codes.EXIT_VALIDATION
    except InputError as exc:
        payload = {
            "ok": False,
            "business_code": exc.business_code,
            "error": {"code": "INPUT_ERROR", "message": exc.message, "field_errors": []},
        }
        emit_json(payload, output=getattr(args, "output", None))
        return codes.EXIT_INPUT_IO
    except (FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
        payload = {
            "ok": False,
            "business_code": codes.BUSINESS_INPUT_IO,
            "error": {"code": "INPUT_ERROR", "message": str(exc), "field_errors": []},
        }
        emit_json(payload, output=getattr(args, "output", None))
        return codes.EXIT_INPUT_IO
    except Exception as exc:  # noqa: BLE001 - CLI boundary must always emit integer exit
        if getattr(args, "debug", False):
            traceback.print_exc()
        payload = {
            "ok": False,
            "business_code": codes.BUSINESS_INTERNAL,
            "error": {
                "code": "INTERNAL_ERROR",
                "message": f"{type(exc).__name__}: {exc}",
                "field_errors": [],
            },
        }
        emit_json(payload, output=getattr(args, "output", None))
        return codes.EXIT_INTERNAL


if __name__ == "__main__":
    raise SystemExit(main())
