"""Command line entry points for sample generation, demo, and search."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .benchmark import (
    build_full_baseline,
    compare_kernels,
    compare_restart,
    normalization_audit,
)
from .engine import ArchiveKernel
from .normalizer import normalize_declaration_files
from .sample_data import (
    DEFAULT_SEED,
    declaration_paths,
    generate_sample_set,
    load_content_manifest,
    load_events,
)
from .storage import SQLiteStore


DEFAULT_DATA_DIR = "sample_data"
DEFAULT_DB_PATH = "runtime/archive_demo.sqlite3"


def _ensure_sample(data_dir: str, seed: int, auto_generate: bool) -> None:
    paths = declaration_paths(data_dir)
    if all(path.exists() for path in paths) and (
        Path(data_dir) / "events.json"
    ).exists():
        return
    if not auto_generate:
        raise FileNotFoundError(
            f"sample set is incomplete under {data_dir!r}"
        )
    generate_sample_set(data_dir, seed=seed)


def _load_inputs(
    data_dir: str,
    seed: int,
    auto_generate: bool,
) -> tuple[Any, list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    _ensure_sample(data_dir, seed, auto_generate)
    normalization = normalize_declaration_files(declaration_paths(data_dir))
    events = load_events(Path(data_dir) / "events.json")
    content_manifest = {}
    content_path = Path(data_dir) / "content_manifest.json"
    if content_path.exists():
        content_manifest = load_content_manifest(content_path)
    sample_manifest = {}
    sample_path = Path(data_dir) / "sample_manifest.json"
    if sample_path.exists():
        sample_manifest = json.loads(
            sample_path.read_text(encoding="utf-8")
        )
    return normalization, events, content_manifest, sample_manifest


def _query_list(
    sample_manifest: dict[str, Any],
    args: argparse.Namespace,
) -> list[dict[str, Any]]:
    queries = [
        dict(item)
        for item in sample_manifest.get("queries", ())
        if isinstance(item, dict)
    ]
    if any(
        value is not None
        for value in (
            args.case_no,
            args.party,
            args.material_type,
            args.trial_stage,
        )
    ):
        query = {
            key: value
            for key, value in {
                "case_no": args.case_no,
                "party": args.party,
                "material_type": args.material_type,
                "trial_stage": args.trial_stage,
            }.items()
            if value is not None
        }
        if query not in queries:
            queries.append(query)
    return queries


def _event_status_summary(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        counts[event["status"]] = counts.get(event["status"], 0) + 1
    return dict(sorted(counts.items()))


def build_demo_report(
    *,
    data_dir: str = DEFAULT_DATA_DIR,
    db_path: str = DEFAULT_DB_PATH,
    seed: int = DEFAULT_SEED,
    clearance: str = "internal",
    reset_db: bool = True,
    restart_at: int | None = None,
    query_overrides: dict[str, Any] | None = None,
    auto_generate: bool = True,
) -> dict[str, Any]:
    normalization, events, content_manifest, sample_manifest = _load_inputs(
        data_dir, seed, auto_generate
    )
    effective_seed = int(sample_manifest.get("seed", seed))
    if not normalization.materials:
        raise ValueError("no valid declarations were normalized")

    db_file = Path(db_path)
    if str(db_file) != ":memory:":
        db_file.parent.mkdir(parents=True, exist_ok=True)
    store = SQLiteStore(db_path)
    if reset_db:
        store.reset()

    split = len(events) // 2 if restart_at is None else int(restart_at)
    split = max(1, min(len(events), split)) if events else 0
    first_run = ArchiveKernel(
        normalization,
        storage=store,
        clearance=clearance,
        load_existing=True,
        emit_stderr=True,
    )
    first_run.process_events(events[:split])
    store.close()

    resumed_store = SQLiteStore(db_path)
    resumed = ArchiveKernel(
        normalization,
        storage=resumed_store,
        clearance=clearance,
        load_existing=True,
        emit_stderr=True,
    )
    resumed.process_events(events)
    resumed_store.close()

    uninterrupted = ArchiveKernel(
        normalization,
        clearance=clearance,
        emit_stderr=False,
    )
    uninterrupted.process_events(events)
    baseline = build_full_baseline(
        normalization, events, clearance=clearance
    )

    args_like = argparse.Namespace(
        case_no=None, party=None, material_type=None, trial_stage=None
    )
    if query_overrides:
        for key, value in query_overrides.items():
            setattr(args_like, key, value)
    queries = _query_list(sample_manifest, args_like)
    incremental_comparison = compare_kernels(
        uninterrupted,
        baseline,
        queries=queries,
        events=events,
    )
    restart_comparison = compare_restart(uninterrupted, resumed)
    audit = normalization_audit(normalization, content_manifest)

    search_reports = [resumed.search(**query) for query in queries]
    processed_summary = [
        {
            "event_id": item["event_id"],
            "logical_time": item["logical_time"],
            "sequence": item["sequence"],
            "status": item["status"],
        }
        for item in resumed.processed_event_snapshot()
    ]
    recomputation_scope = [
        {
            "event_id": item["event_id"],
            "case_no": item["case_no"],
            "trial_stage": item["trial_stage"],
            "material_type": item["material_type"],
        }
        for item in resumed.recompute_log
        if item["event_id"] in resumed.processed_events
    ]
    report = {
        "demo": {
            "seed": effective_seed,
            "clearance": clearance,
            "data_dir": str(Path(data_dir).resolve()),
            "database": str(Path(db_path).resolve())
            if db_path != ":memory:"
            else db_path,
            "event_count": len(events),
            "restart_after_event_count": split,
            "schemas": ["v1", "v2", "v3"],
        },
        "normalization": {
            **normalization.to_dict(),
            "audit": audit,
        },
        "event_processing": {
            "processed_count": len(resumed.processed_events),
            "status_counts": _event_status_summary(
                resumed.processed_event_snapshot()
            ),
            "processed_events": processed_summary,
            "diagnostics": list(resumed.diagnostics),
            "recomputation_scope": recomputation_scope,
        },
        "archive_conclusions": resumed.archive_conclusions(),
        "type_conclusions": resumed.type_conclusions(),
        "effective_versions": resumed.effective_versions(),
        "effective_version_chains": resumed.chain_snapshot(),
        "search": search_reports,
        "consistency": {
            "ok": (
                incremental_comparison["ok"]
                and restart_comparison["ok"]
                and audit["ok"]
            ),
            "normalization_audit": audit,
            "restart_equivalence": restart_comparison,
            "incremental_vs_full": incremental_comparison,
        },
    }
    return report


def _print_text_report(report: dict[str, Any]) -> None:
    demo = report["demo"]
    normalization = report["normalization"]
    print("卷宗归档版本内核演示")
    print(
        f"种子={demo['seed']} 调阅密级={demo['clearance']} "
        f"事件={demo['event_count']}"
    )
    print(
        "归一材料="
        f"{normalization['material_count']} "
        f"来源={normalization['count_by_schema']} "
        f"拒绝={normalization['rejection_count']}"
    )
    print("\n归档结论：")
    for case in report["archive_conclusions"]:
        status = "完整" if case["complete"] else "不完整"
        print(
            f"- {case['case_no']} / {case['trial_stage']}: {status}"
        )
        if case["missing_material_types"]:
            print(
                "  缺失: "
                + ", ".join(case["missing_material_types"])
            )
        if case["blocked_material_types"]:
            print(
                "  阻断: "
                + ", ".join(case["blocked_material_types"])
            )
        for material_type, evidence in case[
            "evidence_by_material_type"
        ].items():
            if evidence:
                print(
                    f"  {material_type}: {evidence['material_id']} "
                    f"{evidence['content_digest'][:19]}..."
                )

    print("\n检索命中：")
    for search_report in report["search"]:
        query = search_report["query"]
        print(f"- 查询 {query}: {search_report['hit_count']} 条")
        for hit in search_report["hits"]:
            print(
                f"  {hit['material_id']} v{hit['version_no']} "
                f"{hit['source_schema_version']} "
                f"链={'>'.join(hit['trace_chain'])}"
            )

    consistency = report["consistency"]
    print(
        "\n一致性: "
        + ("PASS" if consistency["ok"] else "FAIL")
    )
    scope = consistency["incremental_vs_full"]["scope_audit"]
    print(
        "增量重算范围检查="
        f"{'PASS' if scope['ok'] else 'FAIL'} "
        f"({scope['checked_entries']} 项)"
    )
    restart = consistency["restart_equivalence"]
    print(f"重启续算等价={'PASS' if restart['ok'] else 'FAIL'}")
    differences = consistency["incremental_vs_full"][
        "per_case_type"
    ]
    print(f"逐案件逐材料类型差异项={sum(bool(x['differences']) for x in differences)}")
    case_differences = consistency["incremental_vs_full"][
        "case_differences"
    ]
    search_differences = consistency["incremental_vs_full"][
        "search_differences"
    ]
    print(
        "案件级差异项="
        f"{sum(bool(x['differences']) for x in case_differences)} "
        "检索差异项="
        f"{sum(bool(x['differences']) for x in search_differences)}"
    )


def generate_command(args: argparse.Namespace) -> int:
    manifest = generate_sample_set(args.out, seed=args.seed)
    if args.format == "json":
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        print(f"已生成样本目录: {Path(args.out).resolve()}")
        print(f"种子: {args.seed}")
        for filename, item in manifest["files"].items():
            print(f"- {filename}: {item['bytes']} bytes {item['sha256']}")
    return 0


def demo_command(args: argparse.Namespace) -> int:
    overrides = {
        "case_no": args.case_no,
        "party": args.party,
        "material_type": args.material_type,
        "trial_stage": args.trial_stage,
    }
    report = build_demo_report(
        data_dir=args.data,
        db_path=args.db,
        seed=args.seed,
        clearance=args.clearance,
        reset_db=not args.keep_db,
        restart_at=args.restart_at,
        query_overrides=overrides,
        auto_generate=not args.no_generate,
    )
    if args.format == "text":
        _print_text_report(report)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["consistency"]["ok"] else 2


def query_command(args: argparse.Namespace) -> int:
    normalization, events, _content, _manifest = _load_inputs(
        args.data, args.seed, not args.no_generate
    )
    store = SQLiteStore(args.db)
    kernel = ArchiveKernel(
        normalization,
        storage=store,
        clearance=args.clearance,
        load_existing=True,
        emit_stderr=True,
    )
    if args.replay or not kernel.processed_events:
        kernel.process_events(events)
    result = kernel.search(
        case_no=args.case_no,
        party=args.party,
        material_type=args.material_type,
        trial_stage=args.trial_stage,
        clearance=args.clearance,
    )
    store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data",
        default=DEFAULT_DATA_DIR,
        help="sample data directory",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="deterministic sample seed",
    )
    parser.add_argument(
        "--no-generate",
        action="store_true",
        help="fail instead of generating missing sample files",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Court archive version kernel demo"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate sample set")
    generate.add_argument("--out", default=DEFAULT_DATA_DIR)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--format", choices=("json", "text"), default="json")
    generate.set_defaults(func=generate_command)

    demo = subparsers.add_parser("demo", help="run offline demo")
    _add_common(demo)
    demo.add_argument("--db", default=DEFAULT_DB_PATH)
    demo.add_argument(
        "--clearance",
        default="internal",
        choices=("public", "internal", "secret", "confidential", "top_secret"),
    )
    demo.add_argument(
        "--keep-db",
        action="store_true",
        help="resume the existing demo database instead of resetting it",
    )
    demo.add_argument(
        "--restart-at",
        type=int,
        default=None,
        help="number of events before closing and reopening SQLite",
    )
    demo.add_argument("--case-no")
    demo.add_argument("--party")
    demo.add_argument("--material-type")
    demo.add_argument("--trial-stage")
    demo.add_argument("--format", choices=("json", "text"), default="json")
    demo.set_defaults(func=demo_command)

    query = subparsers.add_parser("query", help="query persisted effective versions")
    _add_common(query)
    query.add_argument("--db", default=DEFAULT_DB_PATH)
    query.add_argument(
        "--clearance",
        default="internal",
        choices=("public", "internal", "secret", "confidential", "top_secret"),
    )
    query.add_argument("--case-no")
    query.add_argument("--party")
    query.add_argument("--material-type")
    query.add_argument("--trial-stage")
    query.add_argument(
        "--replay",
        action="store_true",
        help="advance persisted state with the supplied event stream",
    )
    query.set_defaults(func=query_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

