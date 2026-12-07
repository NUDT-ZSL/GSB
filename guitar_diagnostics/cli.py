"""Command-line entry points for setup, generation, diagnosis and audit."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .diagnosis import diagnose_file
from .generator import generate_all
from .ledger import (
    append_diagnosis,
    build_recommendations,
    read_ledger,
    search_ledger,
)
from .verify import verify_workspace
from .workspace import (
    Workspace,
    initialize_workspace,
    load_annotations,
    load_rounds,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="guitar-diagnostics",
        description="固定种子的吉他工坊音素混淆诊断账本",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="工作目录（默认当前目录）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="创建模板、轮次、测量与标注文件")
    init_parser.add_argument("--seed", type=int, default=20261208)

    generate_parser = subparsers.add_parser("generate", help="生成全部固定种子录音")
    generate_parser.add_argument("--seed", type=int, default=None)
    generate_parser.add_argument("--force", action="store_true")
    generate_parser.add_argument(
        "--check-determinism",
        action="store_true",
        help="覆盖前核对新旧 WAV 与元数据逐字节一致",
    )

    diagnose_parser = subparsers.add_parser("diagnose", help="诊断一段或全部录音")
    diagnose_parser.add_argument("--all", action="store_true")
    diagnose_parser.add_argument("--wav", type=Path)
    diagnose_parser.add_argument("--metadata", type=Path)

    recommend_parser = subparsers.add_parser(
        "recommend", help="从账本重算重练建议"
    )
    recommend_parser.add_argument("--print", action="store_true")

    search_parser = subparsers.add_parser("search", help="检索账本历史诊断")
    search_parser.add_argument("--luthier", dest="luthier_id")
    search_parser.add_argument("--round", dest="round_id")
    search_parser.add_argument("--position", choices=("occluded", "near_panel"))
    search_parser.add_argument("--latest", action="store_true")

    verify_parser = subparsers.add_parser("verify", help="执行自动验收核对")
    verify_parser.add_argument("--no-persist", action="store_true")

    demo_parser = subparsers.add_parser("demo", help="一键完整演示")
    demo_parser.add_argument("--fresh", action="store_true")
    demo_parser.add_argument("--seed", type=int, default=20261208)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ws = Workspace.for_root(args.root)
    if args.command == "init":
        initialize_workspace(ws.root, seed=args.seed)
        print(f"已初始化工作区: {ws.root}")
        return 0
    if args.command == "generate":
        if not ws.rounds_path.exists():
            initialize_workspace(ws.root, seed=args.seed or 20261208)
        manifest = generate_all(
            ws,
            force=args.force,
            compare_existing=args.check_determinism,
            seed=args.seed,
        )
        print(
            json.dumps(
                {
                    "recording_count": manifest["recording_count"],
                    "config_seed": manifest["config_seed"],
                    "template_library_hash": manifest["template_library_hash"],
                    "unchanged_on_recheck": manifest["unchanged_on_recheck"],
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.command == "diagnose":
        if not ws.rounds_path.exists() or not ws.templates_path.exists():
            print("工作区未初始化，请先运行 init", file=sys.stderr)
            return 2
        if args.all:
            return diagnose_all(ws)
        if not args.wav or not args.metadata:
            print("diagnose 需要 --all 或同时提供 --wav 与 --metadata", file=sys.stderr)
            return 2
        return diagnose_one(ws, args.wav, args.metadata)
    if args.command == "recommend":
        if not ws.ledger_path.exists():
            print("账本不存在，请先运行 diagnose --all", file=sys.stderr)
            return 2
        value = build_recommendations(ws, persist=True)
        if args.print:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            print(
                json.dumps(
                    {
                        "scopes": list(value["scopes"]),
                        "recommendations_path": str(ws.recommendations_path),
                    },
                    ensure_ascii=False,
                )
            )
        return 0
    if args.command == "search":
        events = search_ledger(
            ws,
            luthier_id=args.luthier_id,
            round_id=args.round_id,
            position=args.position,
            latest_only=args.latest,
        )
        print(json.dumps(events, ensure_ascii=False, indent=2))
        return 0
    if args.command == "verify":
        report = verify_workspace(ws, persist=not args.no_persist)
        print(
            json.dumps(
                {
                    "overall_passed": report["overall_passed"],
                    "classification": report["classification"],
                    "alignment_quantiles": report["alignment"][
                        "boundary_absolute_error_samples"
                    ],
                    "report_path": str(ws.reports_dir / "verification.json"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report["overall_passed"] else 1
    if args.command == "demo":
        if args.fresh:
            for directory in (
                ws.generated_dir,
                ws.ledger_dir,
                ws.reports_dir,
            ):
                if directory.exists():
                    shutil.rmtree(directory)
        initialize_workspace(ws.root, seed=args.seed)
        generate_all(ws, force=True)
        diagnose_all(ws)
        build_recommendations(ws, persist=True)
        report = verify_workspace(ws, persist=True)
        print(
            json.dumps(
                {
                    "overall_passed": report["overall_passed"],
                    "ledger": str(ws.ledger_path),
                    "recommendations": str(ws.recommendations_path),
                    "verification": str(ws.reports_dir / "verification.json"),
                    "classification": report["classification"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report["overall_passed"] else 1
    raise AssertionError(args.command)


def diagnose_all(ws: Workspace) -> int:
    rounds = load_rounds(ws.rounds_path)
    annotations = load_annotations(ws.annotations_path)
    accepted = 0
    rejected_or_failed = 0
    details: list[dict[str, Any]] = []
    rejection_rows: list[dict[str, Any]] = []
    for recording in rounds["recordings"]:
        recording_id = recording["recording_id"]
        result = diagnose_file(
            ws,
            ws.wav_dir / f"{recording_id}.wav",
            ws.metadata_dir / f"{recording_id}.json",
            annotations=annotations,
        )
        if result["status"] == "ok":
            event = append_diagnosis(ws, result)
            accepted += 1
            details.append(
                {
                    "recording_id": recording_id,
                    "status": "ok",
                    "record_id": event["record_id"],
                    "revision": event["revision"],
                    "judgeable": result["summary"]["judgeable_count"],
                    "undecidable": result["summary"]["undecidable_count"],
                }
            )
        else:
            rejected_or_failed += 1
            row = {
                "recording_id": recording_id,
                "status": result["status"],
                "errors": result.get("errors", []),
            }
            rejection_rows.append(row)
            details.append(row)
    ws.reports_dir.mkdir(parents=True, exist_ok=True)
    with ws.rejection_path.open("w", encoding="utf-8") as handle:
        for row in rejection_rows:
            handle.write(
                json.dumps(
                    row,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            )
    recommendations = build_recommendations(ws, persist=True)
    print(
        json.dumps(
            {
                "accepted": accepted,
                "rejected_or_failed": rejected_or_failed,
                "ledger_event_count": len(read_ledger(ws.ledger_path)),
                "recommendation_scopes": list(recommendations["scopes"]),
                "details": details,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if rejected_or_failed == 0 else 1


def diagnose_one(ws: Workspace, wav_path: Path, metadata_path: Path) -> int:
    result = diagnose_file(ws, wav_path, metadata_path)
    if result["status"] == "ok":
        event = append_diagnosis(ws, result)
        build_recommendations(ws, persist=True)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "record_id": event["record_id"],
                    "revision": event["revision"],
                    "summary": result["summary"],
                },
                ensure_ascii=False,
            )
        )
        return 0
    ws.reports_dir.mkdir(parents=True, exist_ok=True)
    with ws.rejection_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "recording_id": result.get("recording_id", wav_path.stem),
                    "status": result["status"],
                    "errors": result.get("errors", []),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )
    print(json.dumps(result, ensure_ascii=False, indent=2), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

