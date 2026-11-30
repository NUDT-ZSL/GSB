#!/usr/bin/env python3
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from railway_sre.config import load_config, validate_for_startup  # noqa: E402
from railway_sre.http_client import post_json  # noqa: E402
from railway_sre.samples import generate_sample_stream  # noqa: E402
from railway_sre.util import utc_now  # noqa: E402


def safe_name(value: str) -> str:
    return "".join(
        character if character.isalnum() or character in "._-" else "_"
        for character in value
    )


def _load_stream(
    config: Any,
    args: argparse.Namespace,
) -> dict[str, Any]:
    if args.sample_file:
        path = Path(args.sample_file)
        if not path.is_absolute():
            path = config.root / path
        return json.loads(path.read_text(encoding="utf-8"))
    return generate_sample_stream(
        config.app,
        batch_id=args.batch_id,
        count=args.count,
        seed=args.seed,
        inject_fault=args.inject_fault,
        inject_malformed=args.inject_malformed,
        include_replays=not args.no_replays,
    )


def _send_entry(
    config: Any,
    batch_id: str,
    entry: dict[str, Any],
    stop_event: threading.Event,
    timeout: float,
    retries: int,
) -> dict[str, Any]:
    if stop_event.is_set():
        return {
            "instance_id": entry["instance_id"],
            "kind": entry.get("kind"),
            "ok": False,
            "status": None,
            "skipped": True,
            "errors": ["stop requested before dispatch"],
        }
    headers = dict(entry.get("headers", {}))
    headers["X-Instance-Id"] = entry["instance_id"]
    url = config.service_url(config.entry_service) + "/ingest"
    started = time.perf_counter()
    last_error = ""
    for attempt in range(retries + 1):
        try:
            status, response = post_json(url, entry.get("body", {}), headers, timeout=timeout)
            result = {
                "instance_id": entry["instance_id"],
                "kind": entry.get("kind"),
                "request_seq": entry.get("request_seq"),
                "stress_id": response.get("trace", {}).get("stress_id"),
                "ok": status == 200 and bool(response.get("ok")),
                "status": status,
                "attempts": attempt + 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "errors": response.get("errors", []),
            }
            if result["ok"] or status < 500 or attempt >= retries:
                if status == 200 and not result["ok"] and attempt < retries:
                    last_error = "; ".join(str(item) for item in result["errors"]) or (
                        f"入口返回 ok=false (HTTP {status})"
                    )
                    time.sleep(0.1 * (attempt + 1))
                    continue
                return result
            last_error = "; ".join(str(item) for item in result["errors"]) or (
                f"HTTP {status}"
            )
            if stop_event.is_set():
                return result
            time.sleep(0.1 * (attempt + 1))
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if stop_event.is_set() or attempt >= retries:
                break
            time.sleep(0.1 * (attempt + 1))
    return {
        "instance_id": entry["instance_id"],
        "kind": entry.get("kind"),
        "request_seq": entry.get("request_seq"),
        "ok": False,
        "status": None,
        "attempts": retries + 1,
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
        "errors": [last_error],
    }


def _finalize(config: Any, batch_id: str) -> dict[str, Any]:
    metrics_timeout = float(config.app.get("request_timeout_seconds", 5.0)) * 3
    status, report = post_json(
        config.service_url("metrics") + "/summarize",
        {"batch_id": batch_id},
        timeout=metrics_timeout,
    )
    if status != 200:
        raise RuntimeError(f"指标汇总失败: HTTP {status}: {report}")

    from railway_sre.db import run_audit
    from railway_sre.util import atomic_write_json

    audit = run_audit(config, batch_id)
    audit_path = config.reports_dir / f"audit_{safe_name(batch_id)}.json"
    atomic_write_json(audit_path, audit)
    config.ledger.append(
        "audit_report",
        batch_id=batch_id,
        report_path=str(audit_path),
        total_records=audit["total_records"],
        suspected_count=audit["suspected_count"],
        production_clean=audit["production_clean"],
        report=audit,
    )
    metric_path = config.reports_dir / f"metrics_{safe_name(batch_id)}.json"
    config.ledger.append(
        "batch_finished",
        batch_id=batch_id,
        finished_at=utc_now(),
        production_clean=audit["production_clean"],
        suspected_count=audit["suspected_count"],
        stress_request_count=report["stress_metrics"]["request_count"],
        excluded_count=report["excluded"]["count"],
    )
    return {
        "metrics_report": str(metric_path),
        "audit_report": str(audit_path),
        "stress_metrics": report["stress_metrics"],
        "excluded": {
            "count": report["excluded"]["count"],
            "reason_distribution": report["excluded"]["reason_distribution"],
        },
        "alert_count": report["alert_count"],
        "dye_chain_complete_ratio": report["confidence"]["trace_complete_ratio"],
        "production_total_records": audit["total_records"],
        "production_suspected_count": audit["suspected_count"],
        "production_clean": audit["production_clean"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发起可中断、可续跑的本地压测批次")
    parser.add_argument("--root", default=None)
    parser.add_argument("--batch-id", default=None)
    parser.add_argument("--count", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--sample-file", default=None)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--retries", type=int, default=2, help="传输超时后的重试次数")
    parser.add_argument("--resume", action="store_true", help="从批次账本已完成的实例之后续跑")
    parser.add_argument("--stop-after", type=int, default=None, help="完成 N 条后模拟正常中断")
    parser.add_argument("--no-finalize", action="store_true")
    parser.add_argument("--inject-fault", action="store_true", help="生成并注入一条漏染色请求")
    parser.add_argument("--inject-malformed", action="store_true", help="生成非法压测标识样本")
    parser.add_argument("--no-replays", action="store_true")
    args = parser.parse_args(argv)

    config = load_config(args.root)
    validate_for_startup(config)
    stream = _load_stream(config, args)
    batch_id = str(stream["batch_id"])
    if not re.fullmatch(config.app["stress"]["batch_pattern"], batch_id):
        print(
            f"批次号 {batch_id!r} 不符合 stress.batch_pattern="
            f"{config.app['stress']['batch_pattern']!r}",
            file=sys.stderr,
        )
        return 2
    if args.batch_id and stream["batch_id"] != args.batch_id:
        print(
            f"样本文件批次 {stream['batch_id']} 与 --batch-id {args.batch_id} 不一致",
            file=sys.stderr,
        )
        return 2

    existing_start = next(
        (
            event
            for event in config.ledger.events("batch_started")
            if event.get("batch_id") == batch_id
        ),
        None,
    )
    if existing_start and not args.resume:
        print(
            f"批次 {batch_id} 已存在于账本。请使用 --resume 续跑，或使用新的 --batch-id / "
            "先执行 scripts/init_environment.py --reset",
            file=sys.stderr,
        )
        return 2
    if not existing_start:
        config.ledger.append(
            "batch_started",
            batch_id=batch_id,
            seed=stream["seed"],
            requested_count=stream["count"],
            sample_source=args.sample_file or "generated",
            started_at=utc_now(),
            started_at_ns=time.time_ns(),
            entry_service=config.entry_service,
        )
    else:
        config.ledger.append(
            "batch_resumed",
            batch_id=batch_id,
            resumed_at=utc_now(),
            pid=os.getpid(),
        )

    completed = config.ledger.completed_instance_ids(batch_id)
    pending_entries = [
        entry for entry in stream["requests"] if entry["instance_id"] not in completed
    ]
    stop_event = threading.Event()
    interrupted = False

    def request_stop(signum: int, frame: object) -> None:
        nonlocal interrupted
        interrupted = True
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    results: list[dict[str, Any]] = []
    completed_this_run = 0
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, args.concurrency)
    ) as executor:
        futures = {
            executor.submit(
                _send_entry,
                config,
                batch_id,
                entry,
                stop_event,
                args.timeout,
                max(0, args.retries),
            ): entry
            for entry in pending_entries
        }
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            results.append(result)
            if not result.get("skipped"):
                completed_this_run += 1
            if args.stop_after is not None and completed_this_run >= args.stop_after:
                interrupted = True
                stop_event.set()

    transport_failures = [
        result for result in results if not result.get("ok") and result.get("status") is None
    ]
    paused = (
        interrupted
        or any(result.get("skipped") for result in results)
        or bool(transport_failures)
    )
    failures = [result for result in results if not result.get("ok")]
    output: dict[str, Any] = {
        "batch_id": batch_id,
        "ok": not failures and not paused,
        "paused": paused,
        "resumed": bool(existing_start),
        "previously_completed": len(completed),
        "submitted_this_run": len(pending_entries),
        "completed_this_run": completed_this_run,
        "failure_count": len(failures),
        "failures": failures[:20],
    }
    if paused:
        config.ledger.append(
            "batch_paused",
            batch_id=batch_id,
            paused_at=utc_now(),
            completed_this_run=completed_this_run,
            note="services may be restarted; run with --resume after recovery",
            pid=os.getpid(),
        )
        output["next_step"] = f"重启服务后执行 scripts/run_batch.py --batch-id {batch_id} --resume"
    elif not args.no_finalize:
        try:
            output["final"] = _finalize(config, batch_id)
        except Exception as exc:
            output["ok"] = False
            output["finalize_error"] = f"{type(exc).__name__}: {exc}"

    config.ledger.sync()
    print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
    if paused:
        return 130
    return 0 if output["ok"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
