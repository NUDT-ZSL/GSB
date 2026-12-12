"""Command-line entry points."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import deque
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import parse_qs, urlparse

from .engine import RunConfig, run_pipeline
from .generator import generate_dataset
from .input import discover_inputs
from .report import read_jsonl_tail, safe_name, write_json, write_jsonl
from .storage import HandoverStore
from .validate import validate_artifacts


PROFILE_BYTES = {
    "fast": 128 * 1024 * 1024,
    "lean": 48 * 1024 * 1024,
}


def _resolve_inputs(args) -> tuple[Path, Path, list[Path]]:
    if args.input_dir:
        return discover_inputs(args.input_dir)
    if not (args.looms and args.subscriptions and args.events):
        raise SystemExit(
            "provide --input-dir, or all of --looms --subscriptions --events"
        )
    return Path(args.looms), Path(args.subscriptions), [Path(item) for item in args.events]


def command_generate(args) -> int:
    result = generate_dataset(
        args.output_dir,
        looms=args.looms,
        stops=args.stops,
        events_target=args.events,
        seed=args.seed,
        pending_stops=args.pending_stops,
        chunk_files=args.chunk_files,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def command_run(args) -> int:
    loom_file, subscription_file, event_files = _resolve_inputs(args)
    config = RunConfig(
        loom_file=loom_file,
        subscription_file=subscription_file,
        event_files=event_files,
        output_dir=args.output_dir,
        state_db=args.state_db,
        chunk_bytes=args.chunk_bytes or PROFILE_BYTES[args.profile],
        merge_grace=args.merge_grace,
        retention=args.retention,
        checkpoint_every=args.checkpoint_every,
        resume=args.resume,
        progress=args.progress,
    )
    result = run_pipeline(config)
    print(json.dumps(result.summary, ensure_ascii=False, indent=2))
    return 0


def command_validate(args) -> int:
    result = validate_artifacts(
        args.data_dir,
        args.output_dir,
        truth_path=args.truth,
        skip_delivery_scan=args.skip_delivery_scan,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def command_query(args) -> int:
    state_db = Path(args.state_db)
    if not state_db.exists():
        raise SystemExit(f"state database not found: {state_db}")
    store = HandoverStore(state_db)
    changes_path = state_db.parent / "occupancy_changes.jsonl"

    try:
        result: dict[str, Any]
        if args.loom:
            result = store.query_loom(args.loom)
            result["recent_occupancy_changes"] = _matching_changes(
                changes_path, args.loom, args.axis, 100
            )
            if args.axis:
                result["occupancy"] = [
                    row
                    for row in result.get("occupancy", [])
                    if str(row.get("axis_id")) == args.axis
                ]
                result["axis_query"] = store.query_axis(args.axis)
                result["axis_query"]["segments_and_changes"] = _matching_changes(
                    changes_path, None, args.axis, 100
                )
        elif args.axis:
            result = store.query_axis(args.axis)
            result["segments_and_changes"] = _matching_changes(
                changes_path, None, args.axis, 100
            )
        else:
            raise SystemExit("provide --loom and/or --axis")
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _matching_changes(
    changes_path: Path,
    loom_id: str | None,
    axis_id: str | None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if not changes_path.exists():
        return []
    rows: deque[dict[str, Any]] = deque(maxlen=limit)
    with open(changes_path, "r", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if loom_id is not None and row.get("loom_id") != loom_id:
                continue
            if axis_id is not None and row.get("axis_id") != axis_id:
                continue
            rows.append(row)
    return list(rows)


def command_handover(args) -> int:
    store = HandoverStore(args.state_db)
    try:
        result = store.handover_data(recent_changes_limit=0)
    finally:
        store.close()
    changes_path = Path(args.state_db).parent / "occupancy_changes.jsonl"
    result["recent_occupancy_changes"] = read_jsonl_tail(
        changes_path, args.change_limit
    )
    output = Path(args.output)
    write_json(output, result)
    axes_output = output.with_name("handover_released_axes.jsonl")
    store = HandoverStore(args.state_db)
    try:
        write_jsonl(axes_output, store.iter_released_axes())
    finally:
        store.close()
    print(
        json.dumps(
            {
                "output": str(output),
                "released_axes": str(axes_output),
                "released": result["released_stop_count"],
                "occupying": result["pending_stop_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _hash_artifacts(output_dir: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    names = (
        "dispositions.jsonl",
        "occupancy.json",
        "delivery_manifest.json",
        "dispatch_stream.jsonl",
    )
    for name in names:
        path = output_dir / name
        if path.exists():
            result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def command_check_chunks(args) -> int:
    data_dir = Path(args.data_dir)
    base_out = Path(args.output_dir)
    if base_out.exists():
        shutil.rmtree(base_out)
    base_out.mkdir(parents=True, exist_ok=True)

    event_files = sorted((data_dir / "event_chunks").glob("*.jsonl"))
    if not event_files:
        event_files = [data_dir / "events.jsonl"]
    loom_file = data_dir / "looms.json"
    subscription_file = data_dir / "subscriptions.json"

    outputs: list[Path] = []
    # First run: one monolithic stream.  Subsequent runs use the supplied
    # chunks in reverse order; global logical-time sorting must erase that
    # arrival-order difference.
    runs: list[list[Path]] = [[data_dir / "events.jsonl"]] if (data_dir / "events.jsonl").exists() else [event_files]
    runs.append(list(reversed(event_files)))
    if args.extra_chunk_runs:
        for index in range(args.extra_chunk_runs):
            rotated = event_files[index % len(event_files) :] + event_files[: index % len(event_files)]
            runs.append(list(reversed(rotated)))
    for index, paths in enumerate(runs):
        out = base_out / f"run-{index}"
        result = run_pipeline(
            RunConfig(
                loom_file=loom_file,
                subscription_file=subscription_file,
                event_files=paths,
                output_dir=out,
                chunk_bytes=args.chunk_bytes or PROFILE_BYTES[args.profile],
                checkpoint_every=args.checkpoint_every,
            )
        )
        outputs.append(out)

    hashes = [_hash_artifacts(path) for path in outputs]
    differences = 0
    detail: dict[str, Any] = {}
    for key in sorted(set().union(*(hash_set.keys() for hash_set in hashes))):
        values = [hash_set.get(key) for hash_set in hashes]
        if len(set(values)) != 1:
            differences += 1
            detail[key] = values
    report = {
        "passed": differences == 0,
        "runs": len(outputs),
        "different_artifacts": differences,
        "details": detail,
        "artifact_hashes": hashes[0] if hashes else {},
    }
    write_json(base_out / "chunk_consistency.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if differences == 0 else 1


def command_serve(args) -> int:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state_db = Path(args.state_db)
    changes_path = state_db.parent / "occupancy_changes.jsonl"

    class Handler(BaseHTTPRequestHandler):
        server_version = "LoomBusQuery/1.0"

        def log_message(self, format, *values):
            if args.verbose:
                super().log_message(format, *values)

        def _send(self, status: int, value: Any) -> None:
            payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            parsed = urlparse(self.path)
            query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
            if parsed.path == "/health":
                self._send(200, {"ok": True, "state_db": str(state_db)})
                return
            store = HandoverStore(state_db)
            try:
                if parsed.path == "/query":
                    loom_id = query.get("loom")
                    axis_id = query.get("axis")
                    if not loom_id and not axis_id:
                        self._send(400, {"error": "provide loom and/or axis"})
                        return
                    if loom_id:
                        result = store.query_loom(loom_id)
                        result["recent_occupancy_changes"] = _matching_changes(
                            changes_path, loom_id, axis_id, 100
                        )
                        if axis_id:
                            result["axis_query"] = store.query_axis(axis_id)
                            result["axis_query"][
                                "segments_and_changes"
                            ] = _matching_changes(
                                changes_path, None, axis_id, 100
                            )
                    else:
                        result = store.query_axis(axis_id)
                        result["segments_and_changes"] = _matching_changes(
                            changes_path, None, axis_id, 100
                        )
                    self._send(200, result)
                    return
                if parsed.path == "/handover":
                    result = store.handover_data(recent_changes_limit=0)
                    result["recent_occupancy_changes"] = read_jsonl_tail(
                        changes_path, 10_000
                    )
                    self._send(200, result)
                    return
                self._send(404, {"error": "not found"})
            finally:
                store.close()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(
        json.dumps(
            {
                "listening": f"http://{args.host}:{args.port}",
                "endpoints": ["/health", "/query?loom=...&axis=...", "/handover"],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def command_materialize(args) -> int:
    output_dir = Path(args.output_dir)
    dispatch_path = output_dir / "dispatch_stream.jsonl"
    manifest_path = output_dir / "delivery_manifest.json"
    if not dispatch_path.exists():
        raise SystemExit(f"dispatch stream not found: {dispatch_path}")
    if not manifest_path.exists():
        raise SystemExit(f"delivery manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    channels = sorted(
        manifest.get("channels", []), key=lambda row: int(row["channel_index"])
    )
    reason_codes = {
        str(value): key
        for key, value in manifest.get("dispatch_row_shape", {})
        .get("reason_codes", {})
        .items()
    }
    delivery_dir = output_dir / "deliveries"
    rejection_dir = output_dir / "rejections"
    delivery_dir.mkdir(parents=True, exist_ok=True)
    rejection_dir.mkdir(parents=True, exist_ok=True)
    for directory in (delivery_dir, rejection_dir):
        for path in directory.glob("*.jsonl"):
            path.unlink()
    delivery_handles: dict[str, Any] = {}
    rejection_handles: dict[str, Any] = {}
    delivered = 0
    filtered = 0
    with open(dispatch_path, "r", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            at_time = row["t"]
            event_id = row["e"]
            for channel_idx, rule_idx, sequence in row.get("d", []):
                channel = channels[int(channel_idx)]
                subscriber = str(channel["subscriber_id"])
                subscription_id = str(channel["subscription_ids"][int(rule_idx)])
                out_handle = delivery_handles.get(subscriber)
                if out_handle is None:
                    out_handle = open(
                        delivery_dir / f"{safe_name(subscriber)}.jsonl",
                        "w",
                        encoding="utf-8",
                        buffering=1024 * 1024,
                    )
                    delivery_handles[subscriber] = out_handle
                out_handle.write(
                    '{"sequence":'
                    + str(sequence)
                    + ',"logical_time":'
                    + str(at_time)
                    + ',"event_id":'
                    + json.dumps(event_id, ensure_ascii=False)
                    + ',"subscription_id":'
                    + json.dumps(subscription_id, ensure_ascii=False)
                    + "}\n"
                )
                delivered += 1
            for channel_idx, rule_idx, sequence, reason_code in row.get("x", []):
                channel = channels[int(channel_idx)]
                subscriber = str(channel["subscriber_id"])
                subscription_id = str(channel["subscription_ids"][int(rule_idx)])
                reason = reason_codes.get(str(reason_code), "not_subscribed")
                out_handle = rejection_handles.get(subscriber)
                if out_handle is None:
                    out_handle = open(
                        rejection_dir / f"{safe_name(subscriber)}.jsonl",
                        "w",
                        encoding="utf-8",
                        buffering=1024 * 1024,
                    )
                    rejection_handles[subscriber] = out_handle
                out_handle.write(
                    '{"decision_seq":'
                    + str(sequence)
                    + ',"logical_time":'
                    + str(at_time)
                    + ',"event_id":'
                    + json.dumps(event_id, ensure_ascii=False)
                    + ',"subscription_id":'
                    + json.dumps(subscription_id, ensure_ascii=False)
                    + ',"reason":'
                    + json.dumps(reason, ensure_ascii=False)
                    + "}\n"
                )
                filtered += 1
    for out_handle in list(delivery_handles.values()) + list(rejection_handles.values()):
        out_handle.close()
    result = {
        "delivery_dir": str(delivery_dir),
        "rejection_dir": str(rejection_dir),
        "delivered": delivered,
        "filtered": filtered,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m loom_bus",
        description="Deterministic weaving-floor event bus and downtime kernel",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="write a deterministic acceptance dataset")
    gen.add_argument("--output-dir", required=True)
    gen.add_argument("--looms", type=int, default=450)
    gen.add_argument("--stops", type=int, default=8_000)
    gen.add_argument("--events", type=int, default=320_000)
    gen.add_argument("--seed", type=int, default=20261212)
    gen.add_argument("--pending-stops", type=int, default=0)
    gen.add_argument("--chunk-files", type=int, default=1)
    gen.set_defaults(func=command_generate)

    run = sub.add_parser("run", help="ingest, merge and process an event stream")
    run.add_argument("--input-dir")
    run.add_argument("--looms")
    run.add_argument("--subscriptions")
    run.add_argument("--events", nargs="+")
    run.add_argument("--output-dir", required=True)
    run.add_argument("--state-db")
    run.add_argument("--profile", choices=("fast", "lean"), default="lean")
    run.add_argument("--chunk-bytes", type=int)
    run.add_argument("--merge-grace", type=int, default=10_000)
    run.add_argument("--retention", type=int, default=12_000)
    run.add_argument("--checkpoint-every", type=int, default=250_000)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--progress", action="store_true")
    run.set_defaults(func=command_run)

    val = sub.add_parser("validate", help="independently verify all output artifacts")
    val.add_argument("--data-dir", required=True)
    val.add_argument("--output-dir", required=True)
    val.add_argument("--truth")
    val.add_argument("--skip-delivery-scan", action="store_true")
    val.set_defaults(func=command_validate)

    query = sub.add_parser("query", help="query current occupancy and downtime step")
    query.add_argument("--state-db", required=True)
    query.add_argument("--loom")
    query.add_argument("--axis")
    query.set_defaults(func=command_query)

    handover = sub.add_parser("handover", help="materialize a fresh handover view")
    handover.add_argument("--state-db", required=True)
    handover.add_argument("--output", required=True)
    handover.add_argument("--change-limit", type=int, default=10_000)
    handover.set_defaults(func=command_handover)

    chunks = sub.add_parser(
        "check-chunks", help="verify logical-time invariance across arrival chunks"
    )
    chunks.add_argument("--data-dir", required=True)
    chunks.add_argument("--output-dir", required=True)
    chunks.add_argument("--profile", choices=("fast", "lean"), default="lean")
    chunks.add_argument("--chunk-bytes", type=int)
    chunks.add_argument("--checkpoint-every", type=int, default=250_000)
    chunks.add_argument("--extra-chunk-runs", type=int, default=1)
    chunks.set_defaults(func=command_check_chunks)

    serve = sub.add_parser("serve", help="serve read-only occupancy queries over HTTP")
    serve.add_argument("--state-db", required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--verbose", action="store_true")
    serve.set_defaults(func=command_serve)

    materialize = sub.add_parser(
        "materialize",
        help="expand dispatch_stream.jsonl into per-terminal delivery/rejection files",
    )
    materialize.add_argument("--output-dir", required=True)
    materialize.set_defaults(func=command_materialize)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
