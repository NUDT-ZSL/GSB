from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import clone_config
from .generator import generate_sample
from .service import RestorationService
from .util import write_json
from .verification import verify_latest


def _common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--artifacts", default="artifacts", help="artifact root")
    parser.add_argument("--sample", default=None, help="sample directory (default: <artifacts>/sample)")
    parser.add_argument("--db", default=None, help="SQLite path (default: <artifacts>/restoration.db)")


def _service(args: argparse.Namespace) -> RestorationService:
    artifacts = Path(args.artifacts)
    sample = Path(args.sample) if args.sample else artifacts / "sample"
    db = Path(args.db) if args.db else artifacts / "restoration.db"
    return RestorationService(
        sample_dir=sample,
        artifacts_dir=artifacts,
        db_path=db,
    )


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def command_generate(args: argparse.Namespace) -> int:
    config = clone_config()
    if args.seed is not None:
        config["seed"] = int(args.seed)
    out = Path(args.out or (Path(args.artifacts) / "sample"))
    manifest = generate_sample(out, config)
    _print(
        {
            "out": str(out.resolve()),
            "seed": manifest["seed"],
            "mesh": manifest["mesh"],
            "content_sha256": manifest["content_sha256"],
        }
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    service = _service(args)
    config = clone_config()
    if args.render_size:
        config["sample"]["render_size"] = int(args.render_size)
    if args.supersample is not None:
        config["rendering"]["supersample"] = int(args.supersample)
    result = service.workflow.run_full(config, label=args.label, publish=True)
    _print(
        {
            "snapshot_id": result.snapshot_id,
            "run_dir": str(result.run_dir),
            "summary": str(result.run_dir / "summary.json"),
            "mesh": result.summary["mesh"],
            "regions": result.summary["regions"],
        }
    )
    return 0


def command_recompute(args: argparse.Namespace) -> int:
    service = _service(args)
    service.bootstrap()
    changes = json.loads(args.changes)
    if isinstance(changes, dict) and "changes" in changes:
        changes = changes["changes"]
    _print(service.incremental_recompute(changes, label=args.label))
    return 0


def command_stage(args: argparse.Namespace) -> int:
    service = _service(args)
    service.bootstrap()
    _print(service.stage_edit(json.loads(args.changes)))
    return 0


def command_publish(args: argparse.Namespace) -> int:
    service = _service(args)
    service.bootstrap()
    _print(service.publish_working(label=args.label))
    return 0


def command_recover(args: argparse.Namespace) -> int:
    service = _service(args)
    payload = service.recover()
    _print(
        {
            "snapshot_id": payload["snapshot"]["snapshot_id"],
            "published_at": payload["snapshot"]["published_at"],
            "patches": len(payload["patches"]),
            "sources": len(payload["displacement_sources"]),
            "working_state": payload["recovered_working_state"],
        }
    )
    return 0


def command_summary(args: argparse.Namespace) -> int:
    service = _service(args)
    payload = service.repository.published_payload()
    if payload is None:
        print("no published snapshot", file=sys.stderr)
        return 1
    _print(payload["snapshot"]["summary"])
    return 0


def command_verify(args: argparse.Namespace) -> int:
    service = _service(args)
    service.bootstrap()
    result = verify_latest(service)
    if args.out:
        write_json(args.out, result)
    _print(result)
    return 0 if result["passed"] else 1


def command_serve(args: argparse.Namespace) -> int:
    from .api import create_app

    artifacts = Path(args.artifacts)
    sample = Path(args.sample) if args.sample else artifacts / "sample"
    db = Path(args.db) if args.db else artifacts / "restoration.db"
    app = create_app(
        sample_dir=sample,
        artifacts_dir=artifacts,
        db_path=db,
        auto_bootstrap=not args.lazy,
    )
    app.run(host=args.host, port=args.port, debug=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ceramic-restoration",
        description="Deterministic ceramic restoration and archival render demo",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate the deterministic sample")
    _common_paths(generate)
    generate.add_argument("--out", default=None)
    generate.add_argument("--seed", type=int, default=None)
    generate.set_defaults(func=command_generate)

    run = subparsers.add_parser("run", help="run and publish a full restoration snapshot")
    _common_paths(run)
    run.add_argument("--label", default="baseline restoration")
    run.add_argument("--render-size", type=int, default=None)
    run.add_argument("--supersample", type=int, default=None)
    run.set_defaults(func=command_run)

    recompute = subparsers.add_parser("recompute", help="run and publish an incremental recompute")
    _common_paths(recompute)
    recompute.add_argument("changes", help="JSON change object or list")
    recompute.add_argument("--label", default="incremental restoration recompute")
    recompute.set_defaults(func=command_recompute)

    stage = subparsers.add_parser("stage", help="stage an unpublished edit")
    _common_paths(stage)
    stage.add_argument("changes", help="JSON change object or list")
    stage.set_defaults(func=command_stage)

    publish = subparsers.add_parser("publish", help="publish staged edits")
    _common_paths(publish)
    publish.add_argument("--label", default="publish staged edits")
    publish.set_defaults(func=command_publish)

    recover = subparsers.add_parser("recover", help="restore the latest published snapshot")
    _common_paths(recover)
    recover.set_defaults(func=command_recover)

    summary = subparsers.add_parser("summary", help="print the published summary")
    _common_paths(summary)
    summary.set_defaults(func=command_summary)

    verify = subparsers.add_parser("verify", help="run acceptance verification")
    _common_paths(verify)
    verify.add_argument("--out", default=None)
    verify.set_defaults(func=command_verify)

    serve = subparsers.add_parser("serve", help="start the Flask demo service")
    _common_paths(serve)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)
    serve.add_argument("--lazy", action="store_true", help="bootstrap on first API request")
    serve.set_defaults(func=command_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
