"""Command line entry point for the genealogy catalog kernel."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path
from typing import Any

from .database import CatalogDB
from .errors import CatalogError, InputError
from .service import CatalogService
from .source import CatalogSource


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "traversal.json"


def _resolve(value: str | Path, base: Path = PROJECT_ROOT) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return (base / path).resolve()


def _load_config(path: str) -> tuple[dict[str, Any], Path]:
    config_path = _resolve(path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            config = json.load(handle)
    except FileNotFoundError as exc:
        raise InputError("config file does not exist", {"path": str(config_path)}) from exc
    except json.JSONDecodeError as exc:
        raise InputError(
            "config file is not valid JSON",
            {"path": str(config_path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(config, dict):
        raise InputError("config root must be an object", {"path": str(config_path)})
    return config, config_path


def _context(
    args: argparse.Namespace,
    *,
    require_db: bool = True,
) -> tuple[CatalogDB, CatalogService, dict[str, Any]]:
    config, config_path = _load_config(args.config)
    base = config_path.parent.parent
    pages = _resolve(args.pages or config.get("base_pages", "data/pages.json"), base)
    events = _resolve(args.events or config.get("events", "data/events.json"), base)
    store = _resolve(args.object_store or config.get("object_store", "data/object_store"), base)
    db_path = _resolve(args.db or config.get("db", "var/catalog.db"), base)
    source = CatalogSource(pages, events, store)
    db = CatalogDB(db_path)
    if require_db:
        if not db_path.exists():
            raise InputError("catalog database does not exist; run build", {"path": str(db_path)})
        db.open()
    return db, CatalogService(db, source), {
        "db_path": db_path,
        "pages": pages,
        "events": events,
        "object_store": store,
        "config": config_path,
        "config_data": config,
    }


def _remove_database(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        if candidate.exists():
            candidate.unlink()


def cmd_build(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args, require_db=False)
    if args.reset:
        if db.conn is not None:
            db.close()
        _remove_database(context["db_path"])
    elif context["db_path"].exists():
        raise InputError(
            "database already exists; pass --reset to rebuild the catalog",
            {"path": str(context["db_path"])},
        )
    try:
        db.open()
        result = service.build_base()
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_publish(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        if args.all:
            specs = service.source.all_event_snapshots()
            if not specs:
                raise InputError("events manifest contains no snapshots")
            target = specs[-1].snapshot_id
        else:
            if not args.snapshot:
                raise InputError("publish requires --snapshot or --all")
            target = args.snapshot
        result = service.publish(target)
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_page(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        page_size = args.page_size
        if page_size is None and args.cursor is None:
            page_size = int(context["config_data"].get("default_page_size", 4))
        result = service.page(
            snapshot_id=args.snapshot,
            prefix=args.prefix,
            page_size=page_size,
            cursor_token=args.cursor,
            existing_session_id=args.session,
        )
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_scan(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        result = service.scan(snapshot_id=args.snapshot, prefix=args.prefix)
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_entries(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    from .model import Scope

    try:
        snapshot_id = args.snapshot or db.current_snapshot()
        if snapshot_id is None:
            raise InputError("no current snapshot; build the catalog first")
        snapshot = db.require_snapshot(snapshot_id)
        try:
            scope = Scope.parse(args.prefix)
        except ValueError as exc:
            raise InputError("index prefix is invalid", {"prefix": args.prefix}) from exc
        entries = db.list_entries(snapshot_id, scope)
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "snapshot": service._snapshot_public(snapshot),
            "scope": scope.public(),
            "item_count": len(entries),
            "items": [entry.public() for entry in entries],
        }
    finally:
        db.close()


def cmd_diff(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        result = service.diff(
            from_snapshot=args.from_snapshot,
            to_snapshot=args.to_snapshot,
            prefix=args.prefix,
            cursor_token=args.cursor,
        )
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_reconcile(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        result = service.reconcile(snapshot_id=args.snapshot, prefix=args.prefix)
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_resume(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        if not args.drain:
            result = service.resume(
                session_id=args.session,
                check_full_integrity=not args.no_full_integrity,
            )
            result["database"] = str(context["db_path"])
            return result
        pages: list[dict[str, Any]] = []
        rebuilds: list[dict[str, Any]] = []
        first_iteration = True
        while True:
            result = service.resume(
                session_id=args.session,
                check_full_integrity=first_iteration and not args.no_full_integrity,
            )
            first_iteration = False
            if result.get("completed") and "items" not in result:
                break
            if result.get("rebuild"):
                rebuilds.append(result["rebuild"])
            pages.append(
                {
                    "page_no": result["page_no"],
                    "items": result["items"],
                    "next_cursor": result["next_cursor"],
                    "stats": result["stats"],
                    "status": result["status"],
                }
            )
            if result["status"] == "completed":
                break
            if len(pages) >= args.max_pages:
                break
        session = db.require_session(args.session)
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "session_id": args.session,
            "pages": pages,
            "page_count": len(pages),
            "session_status": session["status"],
            "seen_count": session["seen_count"],
            "rebuilds": rebuilds,
        }
    finally:
        db.close()


def cmd_walk(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    stop = {"requested": False, "signal": None}

    def handler(signum: int, frame: Any) -> None:
        stop["requested"] = True
        stop["signal"] = signum

    previous_handlers = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[signum] = signal.signal(signum, handler)
    pages: list[dict[str, Any]] = []
    session_id: str | None = None
    cursor: str | None = None
    seen_ids: list[str] = []
    output_handle = None
    try:
        if args.out:
            output_path = _resolve(args.out)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_handle = output_path.open("a", encoding="utf-8")
        page_size = args.page_size or int(context["config_data"].get("default_page_size", 4))
        while not stop["requested"]:
            result = service.page(
                snapshot_id=args.snapshot if session_id is None and cursor is None else None,
                prefix=args.prefix if session_id is None and cursor is None else None,
                page_size=page_size if session_id is None and cursor is None else None,
                cursor_token=cursor,
            )
            session_id = result["session_id"]
            page_record = {
                "session_id": session_id,
                "page_no": result["page_no"],
                "snapshot_id": result["snapshot"]["snapshot_id"],
                "items": result["items"],
                "next_cursor": result["next_cursor"],
                "stats": result["stats"],
                "status": result["status"],
            }
            pages.append(page_record)
            for item in result["items"]:
                seen_ids.append(str(item["object_id"]))
            if output_handle is not None:
                output_handle.write(json.dumps(page_record, ensure_ascii=False) + "\n")
                output_handle.flush()
            cursor = result["next_cursor"]
            if result["status"] == "completed":
                break
            if args.max_pages and len(pages) >= args.max_pages:
                break
            if args.delay_ms > 0:
                time.sleep(args.delay_ms / 1000.0)
        session = db.require_session(session_id) if session_id is not None else None
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "session_id": session_id,
            "pages": pages,
            "page_count": len(pages),
            "seen_count": len(seen_ids),
            "unique_object_count": len(set(seen_ids)),
            "duplicate_objects": len(seen_ids) - len(set(seen_ids)),
            "session_status": None if session is None else session["status"],
            "next_cursor": cursor,
            "interrupted": stop["requested"],
            "signal": stop["signal"],
            "session_stats": service.db.session_stats(session_id) if session_id else None,
        }
    finally:
        if output_handle is not None:
            output_handle.close()
        for signum, handler_value in previous_handlers.items():
            signal.signal(signum, handler_value)
        db.close()


def cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        result = service.status()
        result["database"] = str(context["db_path"])
        return result
    finally:
        db.close()


def cmd_cache(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    try:
        if args.cache_action == "clear":
            count = db.clear_cache(args.snapshot)
            return {
                "ok": True,
                "database": str(context["db_path"]),
                "cleared_entries": count,
                "snapshot_id": args.snapshot,
                "cache": db.cache_status(args.snapshot),
            }
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "cache": db.cache_status(args.snapshot),
        }
    finally:
        db.close()


def cmd_run_config(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args)
    from .model import Scope

    try:
        requests = context["config_data"].get("traversals", [])
        if not isinstance(requests, list):
            raise InputError("config traversals must be an array")
        if args.request:
            requests = [item for item in requests if isinstance(item, dict) and item.get("id") == args.request]
            if not requests:
                raise InputError("requested traversal is not in config", {"request": args.request})
        results: list[dict[str, Any]] = []
        for request in requests:
            if not isinstance(request, dict):
                raise InputError("traversal request must be an object")
            request_id = str(request.get("id", "unnamed"))
            snapshot_id = request.get("snapshot") or db.current_snapshot()
            if snapshot_id is None:
                raise InputError("no snapshot available for traversal", {"request": request_id})
            prefix = request.get("prefix", "")
            kind = request.get("kind", "page")
            try:
                scope = Scope.parse(prefix)
            except ValueError as exc:
                raise InputError(
                    "traversal prefix is invalid",
                    {"request": request_id, "prefix": prefix},
                ) from exc
            expected_count = db.entry_count(str(snapshot_id), scope)
            if kind == "scan":
                result = service.scan(snapshot_id=str(snapshot_id), prefix=prefix)
                ids = [item["object_id"] for item in result["items"]]
                results.append(
                    {
                        "id": request_id,
                        "kind": "scan",
                        "snapshot_id": snapshot_id,
                        "prefix": prefix,
                        "expected_count": expected_count,
                        "returned_count": len(ids),
                        "unique_count": len(set(ids)),
                        "complete": len(ids) == expected_count == len(set(ids)),
                        "operation_id": result["operation_id"],
                        "stats": result["stats"],
                    }
                )
            elif kind == "page":
                page_size = request.get("page_size")
                if not isinstance(page_size, int) or isinstance(page_size, bool) or page_size <= 0:
                    raise InputError(
                        "page traversal requires a positive page_size",
                        {"request": request_id, "page_size": page_size},
                    )
                first = service.page(
                    snapshot_id=str(snapshot_id),
                    prefix=prefix,
                    page_size=page_size,
                    cursor_token=None,
                )
                page_count = 1
                ids = [item["object_id"] for item in first["items"]]
                cursor = first["next_cursor"]
                while cursor is not None:
                    page = service.page(
                        snapshot_id=None,
                        prefix=None,
                        page_size=None,
                        cursor_token=cursor,
                    )
                    page_count += 1
                    ids.extend(item["object_id"] for item in page["items"])
                    cursor = page["next_cursor"]
                results.append(
                    {
                        "id": request_id,
                        "kind": "page",
                        "snapshot_id": snapshot_id,
                        "prefix": prefix,
                        "page_size": page_size,
                        "expected_count": expected_count,
                        "returned_count": len(ids),
                        "unique_count": len(set(ids)),
                        "page_count": page_count,
                        "complete": len(ids) == expected_count == len(set(ids)),
                        "session_id": first["session_id"],
                        "session_stats": service.db.session_stats(first["session_id"]),
                    }
                )
            else:
                raise InputError(
                    "unsupported traversal kind",
                    {"request": request_id, "kind": kind},
                )
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "config": str(context["config"]),
            "request_count": len(results),
            "all_complete": all(result["complete"] for result in results),
            "results": results,
        }
    finally:
        db.close()


def cmd_demo(args: argparse.Namespace) -> dict[str, Any]:
    db, service, context = _context(args, require_db=False)
    if db.conn is not None:
        db.close()
    _remove_database(context["db_path"])
    checks: dict[str, bool] = {}
    try:
        db.open()
        built = service.build_base()
        base_id = service.source.base_snapshot_id
        service.publish("snap-0002")
        service.publish("snap-0003")

        old_scope = "A支"
        from .model import Scope

        old_expected = db.entry_count(base_id, Scope.parse(old_scope))
        first = service.page(
            snapshot_id=base_id,
            prefix=old_scope,
            page_size=3,
            cursor_token=None,
        )
        first_cursor = first["next_cursor"]
        service.publish("snap-0002")
        service.publish("snap-0003")
        old_collected: list[dict[str, Any]] = list(first["items"])
        cursor = first_cursor
        while cursor is not None:
            page = service.page(
                snapshot_id=None,
                prefix=None,
                page_size=None,
                cursor_token=cursor,
            )
            old_collected.extend(page["items"])
            cursor = page["next_cursor"]
        old_ids = [item["object_id"] for item in old_collected]
        old_unique = set(old_ids)
        checks["old_snapshot_page_union_complete"] = len(old_ids) == old_expected == len(old_unique)

        adjacent = service.scan(snapshot_id=base_id, prefix="A支二号")
        check_scope = Scope.parse("A支二号")
        expected_adjacent = db.entry_count(base_id, check_scope)
        adjacent_ids = [item["object_id"] for item in adjacent["items"]]
        checks["prefix_boundary_excludes_adjacent_branch"] = (
            len(old_unique) == old_expected
            and len(adjacent_ids) == expected_adjacent
            and len(old_unique | set(adjacent_ids)) == old_expected + expected_adjacent
        )
        checks["snapshot_old_versions_unchanged"] = any(
            item["page_id"] == "page-A-007" and item["version"] == 1 for item in old_collected
        )
        checks["new_snapshot_has_replacement_version"] = any(
            item["page_id"] == "page-A-007" and item["version"] == 2
            for item in service.scan(snapshot_id="snap-0002", prefix="A支")["items"]
        )

        diff = service.diff(
            from_snapshot=base_id,
            to_snapshot="snap-0003",
            prefix="A支",
            cursor_token=first_cursor,
        )
        checks["diff_marks_affected_pages"] = (
            diff["affected_page_count"] > 0
            and any(item["after_cursor"] for item in diff["differences"])
            and "A支二号" not in diff["affected_branches"]
        )

        reconcile_old = service.reconcile(snapshot_id=base_id, prefix="A支")
        reconcile_new = service.reconcile(snapshot_id="snap-0003", prefix="A支")
        checks["independent_reconcile_old"] = reconcile_old["version_consistent"]
        checks["independent_reconcile_new"] = reconcile_new["version_consistent"]

        cache_scan = service.scan(snapshot_id=base_id, prefix="A支")
        checks["cache_hits_after_repeat_scan"] = (
            cache_scan["stats"]["totals"]["cache_hits"] == old_expected
            and cache_scan["stats"]["totals"]["source_reads"] == 0
        )
        session_id = first["session_id"]
        session_pages = db.session_pages(session_id)
        persisted_ids = []
        for page_record in session_pages:
            persisted_ids.extend(
                item["object_id"] for item in json.loads(page_record["items_json"])
            )
        checks["persistent_session_pages_complete"] = (
            len(persisted_ids) == old_expected
            and len(set(persisted_ids)) == old_expected
        )

        restart_expected = db.entry_count(base_id, Scope.parse("B支"))
        restart_first = service.page(
            snapshot_id=base_id,
            prefix="B支",
            page_size=2,
            cursor_token=None,
        )
        restart_session = restart_first["session_id"]
        restart_ids = [item["object_id"] for item in restart_first["items"]]
        db.close()
        db = CatalogDB(context["db_path"]).open()
        service = CatalogService(db, service.source)
        while True:
            resumed_page = service.resume(session_id=restart_session, check_full_integrity=True)
            restart_ids.extend(item["object_id"] for item in resumed_page["items"])
            if resumed_page["status"] == "completed":
                break
        checks["sqlite_reopen_resume_complete"] = (
            len(restart_ids) == restart_expected
            and len(set(restart_ids)) == restart_expected
        )
        return {
            "ok": True,
            "database": str(context["db_path"]),
            "seed": service.source.base.seed,
            "snapshots": [snapshot["snapshot_id"] for snapshot in [db.require_snapshot(sid) for sid in db.snapshot_ids()]],
            "base_rejected_count": built["rejected_count"],
            "base_rejected": built["rejected"],
            "old_branch": {
                "branch": old_scope,
                "expected_entries": old_expected,
                "returned_entries": len(old_ids),
                "unique_entries": len(old_unique),
                "session_id": session_id,
                "first_cursor": first_cursor,
            },
            "new_event_branch_diff": diff["branch_diff"],
            "affected_branches": diff["affected_branches"],
            "reconcile": {
                "old": {
                    "consistent": reconcile_old["version_consistent"],
                    "expected_count": reconcile_old["expected_count"],
                    "indexed_count": reconcile_old["indexed_count"],
                    "differences": reconcile_old["differences"],
                },
                "new": {
                    "consistent": reconcile_new["version_consistent"],
                    "expected_count": reconcile_new["expected_count"],
                    "indexed_count": reconcile_new["indexed_count"],
                    "differences": reconcile_new["differences"],
                },
            },
            "cache_stats_after_repeat_scan": cache_scan["stats"],
            "checks": checks,
            "all_checks_passed": all(checks.values()),
        }
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=str(DEFAULT_CONFIG), help="traversal config JSON")
    common.add_argument("--db", help="SQLite database path override")
    common.add_argument("--pages", help="page manifest path override")
    common.add_argument("--events", help="event manifest path override")
    common.add_argument("--object-store", help="object shard directory override")

    parser = argparse.ArgumentParser(
        prog="catalog.py",
        description="Snapshot-isolated hierarchical index for genealogy page scans",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", parents=[common], help="build the base snapshot")
    build.add_argument("--reset", action="store_true", help="delete and recreate the database")
    build.set_defaults(func=cmd_build)

    publish = subparsers.add_parser("publish", parents=[common], help="publish immutable event snapshots")
    publish.add_argument("--snapshot", help="target snapshot id")
    publish.add_argument("--all", action="store_true", help="publish all event snapshots")
    publish.set_defaults(func=cmd_publish)

    page = subparsers.add_parser("page", parents=[common], help="read one stable cursor page")
    page.add_argument("--snapshot")
    page.add_argument("--prefix", default=None)
    page.add_argument("--page-size", type=int)
    page.add_argument("--cursor")
    page.add_argument("--session")
    page.set_defaults(func=cmd_page)

    scan = subparsers.add_parser("scan", parents=[common], help="scan a branch/lineage prefix")
    scan.add_argument("--snapshot")
    scan.add_argument("--prefix", default=None)
    scan.set_defaults(func=cmd_scan)

    entries = subparsers.add_parser(
        "entries",
        aliases=["index"],
        parents=[common],
        help="list hierarchical index entries without reading object shards",
    )
    entries.add_argument("--snapshot")
    entries.add_argument("--prefix", default=None)
    entries.set_defaults(func=cmd_entries)

    diff = subparsers.add_parser("diff", parents=[common], help="compare two immutable snapshots")
    diff.add_argument("--from", dest="from_snapshot", required=True)
    diff.add_argument("--to", dest="to_snapshot", required=True)
    diff.add_argument("--prefix", default=None)
    diff.add_argument("--cursor")
    diff.set_defaults(func=cmd_diff)

    reconcile = subparsers.add_parser("reconcile", parents=[common], help="compare index to direct source list")
    reconcile.add_argument("--snapshot")
    reconcile.add_argument("--prefix", default=None)
    reconcile.set_defaults(func=cmd_reconcile)

    resume = subparsers.add_parser("resume", parents=[common], help="resume a persisted traversal session")
    resume.add_argument("--session", required=True)
    resume.add_argument("--drain", action="store_true")
    resume.add_argument("--max-pages", type=int, default=100000)
    resume.add_argument("--no-full-integrity", action="store_true")
    resume.set_defaults(func=cmd_resume)

    walk = subparsers.add_parser("walk", parents=[common], help="walk a traversal with signal-safe checkpoints")
    walk.add_argument("--snapshot")
    walk.add_argument("--prefix", default=None)
    walk.add_argument("--page-size", type=int)
    walk.add_argument("--delay-ms", type=int, default=0)
    walk.add_argument("--max-pages", type=int)
    walk.add_argument("--out", help="append each committed page as JSONL")
    walk.set_defaults(func=cmd_walk)

    status = subparsers.add_parser("status", parents=[common], help="show snapshots, sessions and cache")
    status.set_defaults(func=cmd_status)

    cache = subparsers.add_parser("cache", parents=[common], help="inspect or clear object cache")
    cache.add_argument("cache_action", choices=["status", "clear"])
    cache.add_argument("--snapshot")
    cache.set_defaults(func=cmd_cache)

    run_config = subparsers.add_parser(
        "run-config",
        parents=[common],
        help="execute all traversal requests from the config",
    )
    run_config.add_argument("--request", help="execute only one request id")
    run_config.set_defaults(func=cmd_run_config)

    demo = subparsers.add_parser("demo", parents=[common], help="run deterministic end-to-end acceptance")
    demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except CatalogError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        return {
            "E_INPUT": 2,
            "E_CURSOR": 3,
            "E_REBUILD": 4,
            "E_SOURCE": 5,
        }.get(exc.code, 1)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print(
            json.dumps(
                {"ok": False, "code": "E_INTERRUPTED", "message": "operation interrupted"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 130


if __name__ == "__main__":
    sys.exit(main())
