from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .engine import TimeWheelEngine
from .errors import GateWheelError
from .generator import canonical_json_bytes, generate_files, sha256_bytes
from .loader import load_bundle
from .storage import StateStore


def _default_paths(workspace: Path) -> dict[str, Path]:
    return {
        "workspace": workspace,
        "spec": workspace / "wheel_spec.json",
        "events": workspace / "event_stream.json",
        "manifest": workspace / "manifest.json",
        "db": workspace / "state.db",
        "trace": workspace / "run_trace.json",
        "summary": workspace / "run_summary.json",
        "diagnostics": workspace / "diagnostics.json",
    }


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json_bytes(value))


def _print_json(value: Any, *, stderr: bool = False) -> None:
    stream = sys.stderr if stderr else sys.stdout
    stream.write(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    stream.write("\n")


def _remove_state_files(paths: dict[str, Path]) -> list[str]:
    removed = []
    for key in ("db", "trace", "summary"):
        path = paths[key]
        if path.exists():
            path.unlink()
            removed.append(str(path))
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(paths["db"]) + suffix)
        if sidecar.exists():
            sidecar.unlink()
            removed.append(str(sidecar))
    return removed


def _load(paths: dict[str, Path]):
    return load_bundle(paths["spec"], paths["events"])


def command_generate(args: argparse.Namespace) -> dict[str, Any]:
    paths = _default_paths(Path(args.workspace))
    removed = _remove_state_files(paths) if args.reset_state else []
    generated = generate_files(paths["workspace"], args.seed)
    payload = {
        "ok": True,
        "command": "generate",
        "seed": args.seed,
        "workspace": str(paths["workspace"].resolve()),
        "files": {
            name: {
                "path": str(path.resolve()),
                "sha256": sha256_bytes(path.read_bytes()),
                "bytes": path.stat().st_size,
            }
            for name, path in generated.items()
        },
        "reset_state_files": removed,
    }
    _write_json(paths["diagnostics"], {"ok": True, "diagnostics": []})
    return payload


def command_validate(args: argparse.Namespace) -> dict[str, Any]:
    paths = _default_paths(Path(args.workspace))
    config, events = _load(paths)
    _write_json(paths["diagnostics"], {"ok": True, "diagnostics": []})
    return {
        "ok": True,
        "command": "validate",
        "config": config.to_dict(),
        "event_count": len(events),
        "alarm_count": sum(event.is_alarm for event in events),
        "cancel_count": sum(event.is_cancel for event in events),
        "first_event": events[0].to_dict() if events else None,
        "last_event": events[-1].to_dict() if events else None,
    }


def command_run(args: argparse.Namespace) -> dict[str, Any]:
    paths = _default_paths(Path(args.workspace))
    if args.reset:
        _remove_state_files(paths)
    config, events = _load(paths)
    with StateStore.open(paths["db"], config) as store:
        engine = TimeWheelEngine(store, config, events)
        run_summary = engine.run(args.until)
        trace = store.build_trace()
    trace["resume"]["stopped_logical_minute"] = trace["final_state"][
        "current_minute"
    ]
    _write_json(paths["trace"], trace)
    _write_json(paths["diagnostics"], {"ok": True, "diagnostics": []})
    result = {
        "ok": True,
        "command": "run",
        "workspace": str(paths["workspace"].resolve()),
        "state_db": str(paths["db"].resolve()),
        "trace": str(paths["trace"].resolve()),
        "run": run_summary,
        "summary": trace["summary"],
        "verification": trace["verification"],
    }
    _write_json(paths["summary"], result)
    return result


def command_status(args: argparse.Namespace) -> dict[str, Any]:
    paths = _default_paths(Path(args.workspace))
    if not paths["db"].exists():
        raise GateWheelError.from_message(
            "E_EVENT", "状态库不存在，请先运行 run"
        )
    config, _ = _load(paths)
    with StateStore.open(paths["db"], config) as store:
        trace = store.build_trace()
    return {
        "ok": True,
        "command": "status",
        "state_db": str(paths["db"].resolve()),
        "final_state": trace["final_state"],
        "summary": trace["summary"],
        "verification": trace["verification"],
        "resume": trace["resume"],
    }


def command_serve(args: argparse.Namespace) -> dict[str, Any]:
    from .web import create_app

    paths = _default_paths(Path(args.workspace))
    if not paths["db"].exists():
        raise GateWheelError.from_message(
            "E_EVENT", "状态库不存在，请先运行 run 后再启动诊断视图"
        )
    app = create_app(paths["db"])
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
    return {"ok": True, "command": "serve"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gate-wheel",
        description="防洪闸站遥测超限延迟投递时间轮",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成确定性样本")
    generate.add_argument("--seed", type=int, default=20261203)
    generate.add_argument("--workspace", default="workspace")
    generate.add_argument(
        "--reset-state",
        action="store_true",
        help="同时删除旧的 SQLite 状态库与旧轨迹",
    )
    generate.set_defaults(handler=command_generate)

    validate = subparsers.add_parser("validate", help="校验时间轮规格与事件流")
    validate.add_argument("--workspace", default="workspace")
    validate.set_defaults(handler=command_validate)

    run = subparsers.add_parser("run", help="推进时间轮并持久化状态")
    run.add_argument("--workspace", default="workspace")
    run.add_argument(
        "--until",
        type=int,
        default=None,
        help="只推进到指定逻辑分钟（须为刻度整数倍），省略则处理全部已知事件",
    )
    run.add_argument(
        "--reset",
        action="store_true",
        help="删除状态库后从 start_minute 重新运行",
    )
    run.set_defaults(handler=command_run)

    status = subparsers.add_parser("status", help="读取当前持久化状态与核验结果")
    status.add_argument("--workspace", default="workspace")
    status.set_defaults(handler=command_status)

    serve = subparsers.add_parser("serve", help="启动本地 Flask 诊断视图")
    serve.add_argument("--workspace", default="workspace")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)
    serve.set_defaults(handler=command_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = Path(getattr(args, "workspace", "workspace"))
    paths = _default_paths(workspace)
    try:
        result = args.handler(args)
        if args.command != "serve":
            _print_json(result)
        return 0
    except GateWheelError as exc:
        payload = exc.as_dict()
        try:
            _write_json(paths["diagnostics"], payload)
        except OSError:
            pass
        _print_json(payload, stderr=True)
        return 2
    except (OSError, ValueError, sqlite3.Error) as exc:
        payload = {
            "ok": False,
            "code": "E_EVENT",
            "diagnostics": [
                {
                    "code": "E_EVENT",
                    "message": str(exc),
                    "field": "runtime",
                }
            ],
        }
        try:
            _write_json(paths["diagnostics"], payload)
        except OSError:
            pass
        _print_json(payload, stderr=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

