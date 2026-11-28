#!/usr/bin/env python3
"""Command-line entry point for the jewelry simulation kernel."""

import argparse
import json
import os
import sys

from jewelsim.domain import (
    apply_instruction_operations,
    dependency_closure,
    diff_payloads,
)
from jewelsim.errors import JewelError
from jewelsim.samplegen import generate_sample, write_sample_files
from jewelsim.server import run_server
from jewelsim.simulator import (
    compare_incremental_and_full,
    simulate,
    synthetic_scale_sample,
)
from jewelsim.store import Store
from jewelsim.util import deep_copy


def _json_print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _remove_database(path):
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass


def _ensure_generated(args):
    db_path = args.db
    if os.path.exists(db_path):
        try:
            store = Store(db_path)
            snapshots = store.list_snapshots()
            if snapshots:
                return store, snapshots[0]["snapshot_id"]
        except Exception:
            if not getattr(args, "force", False):
                raise
    if os.path.exists(db_path) and not getattr(args, "force", False):
        raise JewelError(
            "E_DATABASE_NOT_EMPTY",
            "database exists without a reusable base snapshot; use --force",
            status=409,
            details={"db": db_path},
        )
    if getattr(args, "force", False):
        _remove_database(db_path)
    payload = generate_sample(
        args.seed,
        gem_count=args.gems,
        circle_count=args.circles,
        order_count=args.orders,
    )
    files = write_sample_files(payload, args.data_dir)
    store = Store(db_path)
    snapshot = store.create_base_snapshot(payload, label=f"seed-{args.seed}")
    return store, snapshot["snapshot_id"]


def command_generate(args):
    if os.path.exists(args.db) and not args.force:
        store = Store(args.db)
        if store.list_snapshots():
            raise JewelError(
                "E_DATABASE_NOT_EMPTY",
                "database already contains snapshots; use --force to regenerate",
                status=409,
                details={"db": args.db},
            )
    if args.force:
        _remove_database(args.db)
    payload = generate_sample(
        args.seed,
        gem_count=args.gems,
        circle_count=args.circles,
        order_count=args.orders,
    )
    files = write_sample_files(payload, args.data_dir)
    store = Store(args.db)
    snapshot = store.create_base_snapshot(payload, label=f"seed-{args.seed}")
    result = simulate(payload, snapshot_id=snapshot["snapshot_id"])
    saved = store.save_run(snapshot["snapshot_id"], result, mode="full")
    _json_print(
        {
            "ok": result["status"] == "ok",
            "seed": args.seed,
            "snapshot_id": snapshot["snapshot_id"],
            "payload_hash": snapshot["payload_hash"],
            "files": files,
            "counts": {
                "gems": len(payload["gems"]),
                "settings": len(payload["settings"]),
                "circles": len(payload["circles"]),
                "edges": len(payload["edges"]),
                "orders": len(payload["orders"]),
            },
            "initial_run_id": saved["run_id"],
            "status": result["status"],
            "summary": result["summary"],
        }
    )
    return 0 if result["status"] == "ok" else 2


def _run_for_snapshot(store, snapshot_id, mode):
    snapshot = store.get_snapshot(snapshot_id)
    if mode == "full" or not snapshot["parent_id"]:
        result = simulate(snapshot["payload"], snapshot_id=snapshot_id)
        saved = store.save_run(snapshot_id, result, mode="full")
        return {
            "ok": result["status"] == "ok",
            "snapshot_id": snapshot_id,
            "mode": "full",
            "run_id": saved["run_id"],
            "status": result["status"],
            "summary": result["summary"],
            "errors": result["errors"],
        }
    parent = store.get_snapshot(snapshot["parent_id"])
    parent_run = store.get_latest_run(parent["snapshot_id"], mode="full")
    if not parent_run:
        parent_result = simulate(parent["payload"], snapshot_id=parent["snapshot_id"])
        parent_saved = store.save_run(parent["snapshot_id"], parent_result, mode="full")
        parent_run = store.get_run(parent_saved["run_id"])
    comparison = compare_incremental_and_full(
        snapshot["payload"],
        parent["payload"],
        parent_run["result"],
        snapshot_id=snapshot_id,
    )
    full_saved = store.save_run(snapshot_id, comparison["full"], mode="full")
    incremental_saved = store.save_run(
        snapshot_id, comparison["incremental"], mode="incremental"
    )
    return {
        "ok": comparison["consistency"]["identical"]
        and comparison["full"]["status"] == "ok",
        "snapshot_id": snapshot_id,
        "mode": "compare",
        "status": comparison["full"]["status"],
        "summary": comparison["full"]["summary"],
        "consistency": comparison["consistency"],
        "dependency_closure": comparison["dependency_closure"],
        "incremental_recompute": comparison["incremental_recompute"],
        "full_recompute": comparison["full_recompute"],
        "run_ids": {
            "full": full_saved["run_id"],
            "incremental": incremental_saved["run_id"],
        },
        "errors": comparison["full"]["errors"],
    }


def command_simulate(args):
    store = Store(args.db)
    response = _run_for_snapshot(store, args.snapshot, args.mode)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(response, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    _json_print(response)
    return 0 if response["ok"] else 2


def command_serve(args):
    if not os.path.exists(args.db):
        if args.generate_if_missing:
            generate_args = argparse.Namespace(
                seed=args.seed,
                db=args.db,
                data_dir=args.data_dir,
                gems=args.gems,
                circles=args.circles,
                orders=args.orders,
                force=False,
            )
            command_generate(generate_args)
        else:
            raise JewelError(
                "E_DATABASE_NOT_FOUND",
                "database does not exist; run generate first or pass --generate-if-missing",
                status=404,
                details={"db": args.db},
            )
    httpd = run_server(args.db, host=args.host, port=args.port)
    print(
        json.dumps(
            {
                "ok": True,
                "message": "jewelry simulation API listening",
                "host": args.host,
                "port": args.port,
                "db": args.db,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def _parse_sizes(value):
    sizes = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        size = int(item)
        if size < 2:
            raise ValueError("sizes must be >= 2")
        sizes.append(size)
    if not sizes:
        raise ValueError("at least one size is required")
    return sorted(set(sizes))


def _legal_metrics(result):
    reps = [item["final_reputation"] for item in result["final_circle_state"].values()]
    trusts = [item["final_trust"] for item in result["final_circle_state"].values()]
    residuals = []
    final_residuals = []
    nonconverged_orders = []
    for order in result["orders"]:
        propagation = order["delivery"]["reputation_propagation"]
        for round_item in propagation["rounds"]:
            residuals.append(round_item["next_residual"])
        if propagation["rounds"]:
            final_residuals.append(propagation["rounds"][-1]["next_residual"])
        if not propagation["converged"]:
            nonconverged_orders.append(order["order_id"])
    return {
        "status": result["status"],
        "finite_state": all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in reps + trusts
        ),
        "reputation_min": min(reps) if reps else None,
        "reputation_max": max(reps) if reps else None,
        "trust_min": min(trusts) if trusts else None,
        "trust_max": max(trusts) if trusts else None,
        "max_round_residual": max(residuals) if residuals else 0.0,
        "max_final_round_residual": (
            max(final_residuals) if final_residuals else 0.0
        ),
        "total_propagation_rounds": len(residuals),
        "nonconverged_orders": nonconverged_orders,
        "error_codes": sorted({item["code"] for item in result.get("errors", [])}),
    }


def command_benchmark(args):
    sizes = _parse_sizes(args.sizes)
    report = {
        "ok": True,
        "seed": args.seed,
        "sizes": sizes,
        "orders_per_circle": args.orders_per_circle,
        "scale_runs": [],
        "boundary_runs": [],
    }
    largest_payload = None
    for size in sizes:
        payload = synthetic_scale_sample(
            args.seed,
            circle_count=size,
            orders_per_circle=args.orders_per_circle,
        )
        largest_payload = payload
        result = simulate(payload, snapshot_id=f"scale-{size}")
        c00 = result["final_circle_state"].get("C-00")
        c00_order_ids = {
            order["order_id"]
            for order in payload["orders"]
            if order["customer_circle_id"] == "C-00"
        }
        report["scale_runs"].append(
            {
                "circle_count": size,
                "order_count": len(payload["orders"]),
                "c00_final_reputation": c00["final_reputation"] if c00 else None,
                "c00_final_trust": c00["final_trust"] if c00 else None,
                "c00_final_tier": c00["final_tier"]["tier_id"] if c00 else None,
                "c00_target_history": [
                    {
                        "order_id": item["order_id"],
                        "round": item["round"],
                        "delta": item["delta"],
                        "reputation": item["reputation"],
                        "trust": item["trust"],
                    }
                    for item in (c00["history"] if c00 else [])
                    if item["order_id"] in c00_order_ids
                    and abs(item["delta"]) > 1e-15
                ],
                "summary": result["summary"],
                "stability": _legal_metrics(result),
            }
        )
        report["ok"] = report["ok"] and result["status"] == "ok"

    if largest_payload is not None:
        for decay in (0.0, 0.5, 0.999999, 1.0):
            boundary_payload = deep_copy(largest_payload)
            boundary_payload["simulation"]["decay"] = decay
            boundary_payload["simulation"]["max_rounds"] = 256
            result = simulate(
                boundary_payload, snapshot_id=f"boundary-decay-{decay}"
            )
            report["boundary_runs"].append(
                {
                    "decay": decay,
                    "max_rounds": 256,
                    "status": result["status"],
                    "summary": result["summary"],
                    "stability": _legal_metrics(result),
                    "errors": result["errors"],
                }
            )
        for edge_weight in (0.0, 1.0):
            boundary_payload = deep_copy(largest_payload)
            boundary_payload["simulation"]["decay"] = 1.0
            boundary_payload["simulation"]["max_rounds"] = 256
            for edge in boundary_payload["edges"]:
                edge["weight"] = edge_weight
            result = simulate(
                boundary_payload,
                snapshot_id=f"boundary-edge-weight-{edge_weight}",
            )
            report["boundary_runs"].append(
                {
                    "edge_weight": edge_weight,
                    "decay": 1.0,
                    "max_rounds": 256,
                    "status": result["status"],
                    "summary": result["summary"],
                    "stability": _legal_metrics(result),
                    "errors": result["errors"],
                }
            )
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    _json_print(report)
    return 0 if report["ok"] else 2


def command_apply(args):
    store = Store(args.db)
    parent = store.get_snapshot(args.snapshot)
    with open(args.operations, "r", encoding="utf-8") as handle:
        operations = json.load(handle)
    if isinstance(operations, dict):
        operations = operations.get("operations", operations)
    payload = apply_instruction_operations(parent["payload"], operations)
    child = store.create_snapshot(payload, args.snapshot, label=args.label)
    diff = diff_payloads(parent["payload"], payload)
    closure = dependency_closure(parent["payload"], payload, diff)
    _json_print(
        {
            "ok": True,
            "snapshot": {
                "snapshot_id": child["snapshot_id"],
                "parent_id": child["parent_id"],
                "label": child["label"],
                "payload_hash": child["payload_hash"],
            },
            "diff": diff,
            "dependency_closure": closure,
        }
    )
    return 0


def command_diagnostics(args):
    store = Store(args.db)
    snapshot = store.get_snapshot(args.snapshot)
    latest = store.get_latest_run(args.snapshot, mode="full")
    if not latest:
        result = simulate(snapshot["payload"], snapshot_id=args.snapshot)
        saved = store.save_run(args.snapshot, result, mode="full")
        latest = store.get_run(saved["run_id"])
    payload = snapshot["payload"]
    if args.circle and args.circle not in {c["circle_id"] for c in payload["circles"]}:
        raise JewelError("E_UNKNOWN_CIRCLE", "unknown circle_id", details={"circle_id": args.circle})
    if args.order and args.order not in {o["order_id"] for o in payload["orders"]}:
        raise JewelError("E_UNKNOWN_ORDER", "unknown order_id", status=404, details={"order_id": args.order})
    result = latest["result"]
    orders = [o for o in result["orders"] if not args.order or o["order_id"] == args.order]
    if args.circle:
        for order in orders:
            order["interpretations"] = [
                item for item in order["interpretations"] if item["circle_id"] == args.circle
            ]
            order["delivery"]["reputation_propagation"]["path_contributions"] = [
                item
                for item in order["delivery"]["reputation_propagation"]["path_contributions"]
                if args.circle in item["path"]
            ]
    response = {
        "snapshot_id": args.snapshot,
        "run_id": latest["run_id"],
        "orders": orders,
        "circles": [
            value
            for key, value in result["final_circle_state"].items()
            if not args.circle or key == args.circle
        ],
    }
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(response, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    _json_print(response)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Deterministic jewelry setting, valuation, reputation, and negotiation simulator"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate samples and initialize SQLite")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--data-dir", default="data")
    generate.add_argument("--db", default="data/simulation.db")
    generate.add_argument("--gems", type=int, default=12)
    generate.add_argument("--circles", type=int, default=5)
    generate.add_argument("--orders", type=int, default=8)
    generate.add_argument("--force", action="store_true")
    generate.set_defaults(func=command_generate)

    simulate_parser = subparsers.add_parser("simulate", help="simulate a saved snapshot")
    simulate_parser.add_argument("--db", default="data/simulation.db")
    simulate_parser.add_argument("--snapshot", default="base")
    simulate_parser.add_argument("--mode", choices=("full", "compare"), default="compare")
    simulate_parser.add_argument("--out")
    simulate_parser.set_defaults(func=command_simulate)

    apply_parser = subparsers.add_parser("apply", help="apply an instruction operations JSON file")
    apply_parser.add_argument("--db", default="data/simulation.db")
    apply_parser.add_argument("--snapshot", default="base")
    apply_parser.add_argument("--operations", required=True)
    apply_parser.add_argument("--label", default="CLI instruction snapshot")
    apply_parser.set_defaults(func=command_apply)

    diagnostics = subparsers.add_parser("diagnostics", help="print diagnostics for a snapshot")
    diagnostics.add_argument("--db", default="data/simulation.db")
    diagnostics.add_argument("--snapshot", default="base")
    diagnostics.add_argument("--circle")
    diagnostics.add_argument("--order")
    diagnostics.add_argument("--out")
    diagnostics.set_defaults(func=command_diagnostics)

    serve = subparsers.add_parser("serve", help="serve the HTTP API on 127.0.0.1")
    serve.add_argument("--db", default="data/simulation.db")
    serve.add_argument("--data-dir", default="data")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--seed", type=int, default=42)
    serve.add_argument("--gems", type=int, default=12)
    serve.add_argument("--circles", type=int, default=5)
    serve.add_argument("--orders", type=int, default=8)
    serve.add_argument("--generate-if-missing", action="store_true")
    serve.set_defaults(func=command_serve)

    benchmark = subparsers.add_parser("benchmark", help="check scale and boundary stability")
    benchmark.add_argument("--seed", type=int, default=42)
    benchmark.add_argument("--sizes", default="5,8,12")
    benchmark.add_argument("--orders-per-circle", type=int, default=2)
    benchmark.add_argument("--out", default="data/benchmark.json")
    benchmark.set_defaults(func=command_benchmark)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except JewelError as exc:
        _json_print(exc.to_dict())
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
