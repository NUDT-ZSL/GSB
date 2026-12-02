"""Command line entry points for generation, replay, and audit lookup."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import PaginationEngine, verify_expected_pages
from .generator import DEFAULT_SEED, generate_sample


def _read_requests(path: Path) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                value = {"invalid_json": raw}
            if isinstance(value, dict):
                value["__line_no"] = line_no
            requests.append(value)
    return requests


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _generate(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    manifest = generate_sample(workdir, seed=args.seed)
    print(
        json.dumps(
            {
                "status": "OK",
                "seed": manifest["seed"],
                "db": manifest["db"]["path"],
                "files": sorted(manifest["files"].keys()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _replay(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    db_path = Path(args.db) if args.db else workdir / "data/monitor.sqlite3"
    requests_path = (
        Path(args.requests)
        if args.requests
        else workdir / "sample/page_requests.jsonl"
    )
    expected_path = (
        Path(args.expected)
        if args.expected
        else workdir / "sample/manual_expected_pages.json"
    )
    output_dir = Path(args.out) if args.out else workdir / "out"
    output_dir.mkdir(parents=True, exist_ok=True)

    requests = _read_requests(requests_path)
    with PaginationEngine(db_path) as engine:
        run = engine.run_requests(
            requests,
            output_dir=output_dir,
            seed=args.seed,
        )
        if expected_path.exists():
            expected = json.loads(expected_path.read_text(encoding="utf-8"))
            expected_report = verify_expected_pages(run, expected)
            _write_json(output_dir / "expected_vs_actual.json", expected_report)
        else:
            expected_report = None

    summary = {
        "status": (
            "OK"
            if expected_report is None or expected_report["overall"] == "PASS"
            else "FAIL"
        ),
        "accepted_pages": run["summary"]["accepted_pages"],
        "rejected_requests": run["summary"]["rejected_requests"],
        "expected_comparison": (
            None if expected_report is None else expected_report["overall"]
        ),
        "output_dir": str(output_dir),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["status"] == "OK" else 1


def _audit(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    db_path = Path(args.db) if args.db else workdir / "data/monitor.sqlite3"
    with PaginationEngine(db_path) as engine:
        audit = engine.read_page_audit(args.session_id, args.page_no)
    if audit is None:
        print(
            json.dumps(
                {
                    "status": "NOT_FOUND",
                    "session_id": args.session_id,
                    "page_no": args.page_no,
                },
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _demo(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    generate_sample(workdir, seed=args.seed)
    replay_args = argparse.Namespace(
        workdir=str(workdir),
        db=None,
        requests=None,
        expected=None,
        out=None,
        seed=args.seed,
    )
    return _replay(replay_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="SQLite 行版本链与逻辑快照游标分页内核"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成确定性样本与数据库")
    generate_parser.add_argument("--workdir", default=".")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.set_defaults(func=_generate)

    replay_parser = subparsers.add_parser("replay", help="重放逐页请求并核对人工期望")
    replay_parser.add_argument("--workdir", default=".")
    replay_parser.add_argument("--db")
    replay_parser.add_argument("--requests")
    replay_parser.add_argument("--expected")
    replay_parser.add_argument("--out")
    replay_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    replay_parser.set_defaults(func=_replay)

    audit_parser = subparsers.add_parser("audit", help="按会话和页号读取审计记录")
    audit_parser.add_argument("--workdir", default=".")
    audit_parser.add_argument("--db")
    audit_parser.add_argument("--session-id", required=True)
    audit_parser.add_argument("--page-no", type=int, required=True)
    audit_parser.set_defaults(func=_audit)

    demo_parser = subparsers.add_parser("demo", help="生成、重放并核对完整样例")
    demo_parser.add_argument("--workdir", default=".")
    demo_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo_parser.set_defaults(func=_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
