"""命令行入口：生成确定性输入 → 裁决 → 落盘全部产物。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .engine import adjudicate
from .generate import generate_inputs
from .report import render_report
from .serialize import sha256_file, write_json, write_jsonl

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def sanitize_seed(seed: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("-", "_", ".")) else "_" for ch in str(seed))
    return cleaned[:48] or "seed"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dockyard-gateway-kernel",
        description="船坞检测资料汇聚网关离线裁决内核：确定性生成输入并完成解析/路由/连接池/转投裁决。",
    )
    parser.add_argument("--seed", required=True, help="确定性种子（任意字符串，同种子+同事件数输入逐字节相同）")
    parser.add_argument("--events", type=int, required=True, help="连接事件数量（>=1，建议 >=24 以覆盖全部畸形分类）")
    parser.add_argument(
        "--max-idle-connections", "--max-connections",
        dest="max_connections", type=int, default=6,
        help="每后端最大上游连接数（含空闲池与在途连接，即题述“最大空闲连接数”；默认 6）",
    )
    parser.add_argument("--max-concurrency", type=int, default=3, help="每条上游连接的并发请求上限（默认 3）")
    parser.add_argument("--idle-timeout", type=int, default=120, help="空闲连接超时回收时长，逻辑毫秒（默认 120）")
    parser.add_argument("--data-dir", default=None, help="数据根目录（默认项目根下 data/；相对路径按当前工作目录解析）")
    return parser


def resolve_data_dir(data_dir: str | None) -> Path:
    if data_dir:
        path = Path(data_dir)
        return path if path.is_absolute() else Path.cwd() / path
    return PROJECT_ROOT / "data"


def run_cli(argv: list[str] | None = None) -> Path:
    args = build_parser().parse_args(argv)
    if args.events < 1:
        raise ValueError("--events 必须 >= 1")
    if args.max_connections < 1 or args.max_concurrency < 1 or args.idle_timeout < 0:
        raise ValueError("连接池参数非法：--max-idle-connections>=1、--max-concurrency>=1、--idle-timeout>=0")

    run_id = (
        f"seed-{sanitize_seed(args.seed)}"
        f"-n{args.events}"
        f"-mc{args.max_connections}"
        f"-cc{args.max_concurrency}"
        f"-it{args.idle_timeout}"
    )
    run_dir = resolve_data_dir(args.data_dir) / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    stale_verification = run_dir / "verification_report.json"
    if stale_verification.exists():
        stale_verification.unlink()

    events, mapping, health = generate_inputs(args.seed, args.events)
    params: dict[str, Any] = {
        "schema": f"{SCHEMA_VERSION}/pool-params",
        "seed": str(args.seed),
        "max_connections": args.max_connections,
        "max_idle_connections": args.max_connections,
        "max_per_connection": args.max_concurrency,
        "idle_timeout_ms": args.idle_timeout,
        "time_unit": "ms",
        "reuse_policy": "least_active_then_oldest",
    }

    write_jsonl(run_dir / "input_events.jsonl", events)
    write_json(run_dir / "mapping.json", mapping)
    write_json(run_dir / "health.json", health)
    write_json(run_dir / "pool_params.json", params)

    input_hashes = {
        name: sha256_file(run_dir / name)
        for name in ("input_events.jsonl", "mapping.json", "health.json", "pool_params.json")
    }
    write_json(
        run_dir / "generation_manifest.json",
        {
            "schema": f"{SCHEMA_VERSION}/manifest",
            "seed": str(args.seed),
            "event_count": args.events,
            "run_id": run_id,
            "generator": "gw_kernel.generate.generate_inputs",
            "determinism": "同一种子与事件数量重复构造的输入逐字节相同；产物不含任何墙钟时间",
            "input_sha256": input_hashes,
        },
    )

    pool_params = {
        "max_connections": args.max_connections,
        "max_per_connection": args.max_concurrency,
        "idle_timeout_ms": args.idle_timeout,
    }
    result = adjudicate(events, mapping, health, pool_params, args.seed)

    write_jsonl(run_dir / "parse_records.jsonl", result["parse_records"])
    write_jsonl(run_dir / "route_records.jsonl", result["route_records"])
    write_jsonl(run_dir / "pool_events.jsonl", result["ledger"])
    write_jsonl(run_dir / "transfers.jsonl", result["transfers"])
    write_jsonl(run_dir / "connection_traces.jsonl", result["traces"])
    write_jsonl(run_dir / "connections.jsonl", result["connections"])
    write_json(run_dir / "backend_accounts.json", result["backend_accounts"])

    hash_summary = " ".join(f"{name}={digest[:12]}" for name, digest in input_hashes.items())
    report = render_report(result, run_id, hash_summary)
    (run_dir / "report.md").write_text(report, encoding="utf-8")

    artifact_hashes = {
        path.name: sha256_file(path)
        for path in sorted(run_dir.iterdir())
        if path.is_file() and path.name != "summary.json"
    }
    result["summary"]["artifact_sha256"] = artifact_hashes
    write_json(run_dir / "summary.json", result["summary"])

    summary = result["summary"]
    counts = summary["counts"]
    identities = summary["accounting_identities"]
    invariants = summary["invariants"]
    print(f"[ok] 裁决完成：{run_dir}")
    print(
        f"     事件 {counts['events']} | 解析失败 {counts['parse_failed']} | "
        f"路由拒绝(未登记 {counts['rejected_sni_not_registered']} / 无证书 {counts['rejected_cert_no_usable']})"
    )
    print(
        f"     池判定 {counts['pool_assignments']}（复用 {counts['reuse_decisions']} / 新建 {counts['create_decisions']}）"
        f" | 触顶入队 {counts['queue_enqueues']} | 空闲回收 {counts['connections_idle_reclaimed']}"
        f" | 转投 {counts['transfers_redirected']} 成功 / {counts['transfers_unreachable']} 不可达"
    )
    print(
        f"     恒等校验 reuse={identities['reuse_identity_ok']} create={identities['create_identity_ok']} "
        f"trace={identities['trace_identity_ok']} | 容量 invariant={invariants['open_cap_never_exceeded']} "
        f"per-conn={invariants['per_conn_cap_never_exceeded']}"
    )
    print(f"     报告：{run_dir / 'report.md'}")
    print(f"     独立比对：python tools/independent_pool_check.py {run_dir}")
    return run_dir


def main(argv: list[str] | None = None) -> int:
    try:
        run_cli(argv)
    except ValueError as error:
        print(f"[error] {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
