#!/usr/bin/env python3
"""Independent acceptance verifier for the GSB kernel.

Self-contained: re-implements FNV-1a five-tuple hash and weighted interval
partition from the spec (does NOT import gsb_kernel), drives the real CLI via
subprocesses, opens the SQLite ledger directly, and checks the acceptance
criteria. Exit code 0 iff every check passes.
"""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
MAIN_SAMPLES = REPO / "samples"
OVERLOAD_DIR = MAIN_SAMPLES / "scenarios" / "overload"
FAULT_DIR = MAIN_SAMPLES / "scenarios" / "fault"
CANONICAL_DB = REPO / "gsb_ledger.db"

FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK64 = (1 << 64) - 1
SPACE = 1 << 64
SCALE = 1000
EPS = 1e-9


def ref_fnv1a64(data: bytes) -> int:
    value = FNV_OFFSET
    for byte in data:
        value ^= byte
        value = (value * FNV_PRIME) & MASK64
    return value


def ref_canonical(seed: int, proto: str, src_ip: str, src_port: int,
                  dst_ip: str, dst_port: int) -> str:
    return (
        "gsb-five-tuple-v1;"
        f"seed={int(seed)};proto={proto.strip().upper()};"
        f"src_ip={src_ip.strip()};src_port={int(src_port)};"
        f"dst_ip={dst_ip.strip()};dst_port={int(dst_port)}"
    )


def ref_hash(seed: int, flow: dict[str, Any]) -> int:
    canonical = ref_canonical(
        seed, flow["protocol"], flow["src_ip"], int(flow["src_port"]),
        flow["dst_ip"], int(flow["dst_port"]),
    )
    return ref_fnv1a64(canonical.encode("utf-8"))


def ref_intervals(link_ids: list[str], weights: list[float]) -> list[tuple[int, int]]:
    fixed = [max(1, int(round(float(w) * SCALE))) for w in weights]
    total = sum(fixed)
    ends: list[int] = []
    cumulative = 0
    for index, weight in enumerate(fixed):
        cumulative += weight
        ends.append(SPACE if index == len(fixed) - 1 else (cumulative * SPACE) // total)
    starts = [0] + ends[:-1]
    return list(zip(starts, ends))


def ref_owner(intervals: list[tuple[int, int]], link_ids: list[str], hash_value: int) -> str:
    for link_id, (start, end) in zip(link_ids, intervals):
        if start <= hash_value < end:
            return link_id
    raise AssertionError(f"hash {hash_value} outside all intervals")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def list_records(doc: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if isinstance(doc, list):
        return doc
    for key in keys:
        if isinstance(doc.get(key), list):
            return doc[key]
    for value in doc.values():
        if isinstance(value, list):
            return value
    return []


def read_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def run_cli(db: Path, *args: str) -> tuple[int, dict[str, Any] | None, str]:
    cmd = [sys.executable, str(REPO / "main.py"), *args, "--json", "--db", str(db)]
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=120)
    payload = None
    if proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            pass
    return proc.returncode, payload, proc.stderr


class Checks:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        self.results.append((name, bool(condition), detail))
        flag = "PASS" if condition else "FAIL"
        print(f"  [{flag}] {name}" + (f" -- {detail}" if detail and not condition else ""))

    def summary(self) -> int:
        passed = sum(1 for _, ok, _ in self.results if ok)
        failed = len(self.results) - passed
        print(f"\nACCEPTANCE CHECKS: {passed} passed, {failed} failed, {len(self.results)} total")
        if failed:
            print("Failed checks:")
            for name, ok, detail in self.results:
                if not ok:
                    print(f"  - {name}: {detail}")
        return 0 if failed == 0 else 1


def phase_initial_reference(chk: Checks, workdir: Path) -> None:
    print("\n== Phase 1: independent hash/utilization cross-check of canonical ledger ==")
    rc, result, err = run_cli(CANONICAL_DB, "load", "--reset")
    chk.check("main load CLI exits 0", rc == 0, err[-500:])
    chk.check("main load reports 26 streams / 5 members",
              result is not None and result["counts"]["streams_loaded"] == 26
              and result["counts"]["members_loaded"] == 5,
              json.dumps(result and result["counts"], ensure_ascii=False))
    chk.check("main load records 6 validation issues with business codes",
              result is not None and result["counts"]["validation_issues"] == 6
              and len(result["validation_error_codes"]) == 6,
              json.dumps(result and result["validation_error_codes"], ensure_ascii=False))

    config = load_json(MAIN_SAMPLES / "config.json")
    seed = int(config["hash_seed"])
    raw_streams = list_records(load_json(MAIN_SAMPLES / "streams.json"), ("streams",))
    raw_members = list_records(load_json(MAIN_SAMPLES / "members.json"), ("members",))

    conn = read_db(CANONICAL_DB)
    db_stream_ids = {r["stream_id"] for r in conn.execute("SELECT stream_id FROM streams")}
    db_member_ids = {r["link_id"] for r in conn.execute("SELECT link_id FROM members")}

    valid_streams = [s for s in raw_streams if str(s.get("stream_id")) in db_stream_ids]
    valid_members = [m for m in raw_members if str(m.get("link_id")) in db_member_ids]
    chk.check("reference sees exactly the ledger-valid rows",
              len(valid_streams) == 26 and len(valid_members) == 5,
              f"streams={len(valid_streams)} members={len(valid_members)}")

    link_ids = [str(m["link_id"]) for m in valid_members]
    weights = [float(m.get("weight", 1.0)) for m in valid_members]
    capacities = {str(m["link_id"]): float(m["capacity_mbps"]) for m in valid_members}
    intervals = ref_intervals(link_ids, weights)

    initial_rows = {
        r["stream_id"]: r for r in conn.execute(
            "SELECT stream_id, hash_value, to_link_id FROM ownership_ledger WHERE stage='initial'"
        )
    }
    chk.check("ledger has one initial ownership row per stream",
              len(initial_rows) == len(valid_streams) == 26,
              f"rows={len(initial_rows)}")

    mismatches: list[str] = []
    ref_assignment: dict[str, str] = {}
    ref_hash_values: dict[str, int] = {}
    for flow in sorted(valid_streams, key=lambda s: str(s["stream_id"])):
        sid = str(flow["stream_id"])
        h = ref_hash(seed, flow)
        owner = ref_owner(intervals, link_ids, h)
        ref_hash_values[sid] = h
        ref_assignment[sid] = owner
        row = initial_rows.get(sid)
        if row is None:
            mismatches.append(f"{sid}: missing ledger row")
            continue
        if int(row["hash_value"]) != h:
            mismatches.append(f"{sid}: hash ledger={row['hash_value']} ref={h}")
        if row["to_link_id"] != owner:
            mismatches.append(f"{sid}: owner ledger={row['to_link_id']} ref={owner}")
    chk.check("per-flow hash + initial owner match independent reference",
              not mismatches, "; ".join(mismatches[:5]))

    demand: dict[str, float] = {lid: 0.0 for lid in link_ids}
    counts: dict[str, int] = {lid: 0 for lid in link_ids}
    for sid, owner in ref_assignment.items():
        flow = next(s for s in valid_streams if str(s["stream_id"]) == sid)
        demand[owner] += float(flow["bandwidth_mbps"])
        counts[owner] += 1

    metric_rows = {r["link_id"]: r for r in conn.execute(
        "SELECT * FROM member_metrics WHERE stage='initial'")}
    metric_mismatch: list[str] = []
    for lid in link_ids:
        row = metric_rows.get(lid)
        if row is None:
            metric_mismatch.append(f"{lid}: no metrics row")
            continue
        ref_util = demand[lid] / capacities[lid]
        if abs(row["demand_mbps"] - round(demand[lid], 9)) > 1e-6:
            metric_mismatch.append(f"{lid}: demand db={row['demand_mbps']} ref={demand[lid]}")
        if abs(row["utilization"] - ref_util) > 1e-9:
            metric_mismatch.append(f"{lid}: util db={row['utilization']} ref={ref_util}")
        if row["stream_count"] != counts[lid]:
            metric_mismatch.append(f"{lid}: count db={row['stream_count']} ref={counts[lid]}")
    chk.check("per-member utilization/demand/count match reference",
              not metric_mismatch, "; ".join(metric_mismatch[:5]))

    utils = [demand[lid] / capacities[lid] for lid in link_ids]
    avg_util = sum(utils) / len(utils)
    gap = max(utils) - avg_util
    mean_count = sum(counts.values()) / len(counts)
    std_count = (sum((counts[lid] - mean_count) ** 2 for lid in link_ids) / len(link_ids)) ** 0.5
    skew_row = conn.execute(
        "SELECT * FROM skew_summary WHERE stage='initial' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    skew_ok = skew_row is not None and abs(skew_row["util_gap_max_minus_avg"] - gap) < 1e-9 \
        and abs(skew_row["stream_count_std"] - std_count) < 1e-9
    chk.check("skew gap and count std match reference", skew_ok,
              f"ref gap={gap:.6f} std={std_count:.6f} db="
              f"{dict(skew_row) if skew_row else None}")
    conn.close()

    repro_db = workdir / "repro.db"
    rc2, _, err2 = run_cli(repro_db, "load", "--reset")
    chk.check("repeat load CLI exits 0", rc2 == 0, err2[-300:])
    conn2 = read_db(repro_db)
    repro_map = {
        r["stream_id"]: (int(r["hash_value"]), r["to_link_id"])
        for r in conn2.execute(
            "SELECT stream_id, hash_value, to_link_id FROM ownership_ledger WHERE stage='initial'")
    }
    conn2.close()
    canonical_map = {sid: (ref_hash_values[sid], ref_assignment[sid]) for sid in ref_assignment}
    chk.check("same seed/input reproduces identical per-flow ownership across runs",
              repro_map == canonical_map,
              f"differences={len(set(repro_map) ^ set(canonical_map))}")


def brute_min_migration(
    source: str,
    flows: list[dict[str, Any]],
    members: list[dict[str, Any]],
    assignment: dict[str, str],
    threshold: float,
) -> tuple[int, list[tuple[str, str]]] | None:
    """Independent exhaustive minimum-cardinality migration search."""
    cap = {str(m["link_id"]): float(m["capacity_mbps"]) for m in members}
    demand = {lid: 0.0 for lid in cap}
    for flow in flows:
        demand[assignment[str(flow["stream_id"])]] += float(flow["bandwidth_mbps"])
    src_flows = sorted(
        [f for f in flows if assignment[str(f["stream_id"])] == source],
        key=lambda f: str(f["stream_id"]),
    )
    src_util_before = demand[source] / cap[source]
    targets = [
        lid for lid in sorted(cap)
        if lid != source and demand[lid] / cap[lid] < src_util_before - EPS
    ]
    for k in range(1, len(src_flows) + 1):
        for combo in itertools.combinations(src_flows, k):
            for choice in itertools.product(targets, repeat=k):
                new_demand = dict(demand)
                moved: list[tuple[str, str]] = []
                ok = True
                added: dict[str, float] = {t: 0.0 for t in targets}
                for flow, target in zip(combo, choice):
                    bw = float(flow["bandwidth_mbps"])
                    if new_demand[target] + added[target] + bw > cap[target] + EPS:
                        ok = False
                        break
                    if new_demand[target] + added[target] + bw > threshold * cap[target] + EPS:
                        ok = False
                        break
                    added[target] += bw
                    moved.append((str(flow["stream_id"]), target))
                if not ok:
                    continue
                moved_sum = sum(float(f["bandwidth_mbps"]) for f in combo)
                if (demand[source] - moved_sum) / cap[source] >= threshold:
                    continue
                for target in {t for _, t in moved}:
                    if (demand[target] + added[target]) / cap[target] > threshold + EPS:
                        ok = False
                if not ok:
                    continue
                return k, moved
    return None


def phase_overload_scenario(chk: Checks, workdir: Path) -> None:
    print("\n== Phase 2: hand-built single-overloaded-member migration ==")
    db = workdir / "overload.db"
    common = ["--streams", str(OVERLOAD_DIR / "streams.json"),
              "--members", str(OVERLOAD_DIR / "members.json"),
              "--config", str(OVERLOAD_DIR / "config.json"),
              "--faults", str(MAIN_SAMPLES / "faults.json")]
    rc, loaded, err = run_cli(db, "load", "--reset", *common)
    chk.check("overload scenario load exits 0", rc == 0, err[-500:])
    chk.check("overload load payload present", loaded is not None, err[-300:])
    cfg = load_json(OVERLOAD_DIR / "config.json")
    threshold = float(cfg["overload_threshold"])
    streams = list_records(load_json(OVERLOAD_DIR / "streams.json"), ("streams",))
    members = list_records(load_json(OVERLOAD_DIR / "members.json"), ("members",))
    seed = int(cfg["hash_seed"])
    ids = [str(m["link_id"]) for m in members]
    intervals = ref_intervals(ids, [float(m.get("weight", 1)) for m in members])
    assignment = {str(s["stream_id"]): ref_owner(intervals, ids, ref_hash(seed, s)) for s in streams}
    source = "M-A"
    src_demand = sum(float(s["bandwidth_mbps"]) for s in streams
                     if assignment[str(s["stream_id"])] == source)
    src_util = src_demand / 100.0
    chk.check("fixture really overloads M-A", src_util > threshold,
              f"M-A util={src_util} T={threshold}")

    brute = brute_min_migration(source, streams, members, assignment, threshold)
    chk.check("independent brute force finds a minimum migration", brute is not None)
    brute_k = brute[0] if brute else None

    rc, migrated, err = run_cli(db, "migrate", *common)
    chk.check("overload migrate CLI exits 0", rc == 0, err[-500:])
    plan = next((p for p in (migrated or {}).get("plans", [])
                 if p["source_link_id"] == source), None)
    chk.check("ledger plan is feasible",
              plan is not None and plan["feasible"] is True,
              json.dumps(plan and plan.get("blocking"), ensure_ascii=False))
    chk.check("plan cardinality equals brute-force minimum (1)",
              plan is not None and plan["min_stream_count"] == brute_k == 1,
              f"plan={plan and plan['min_stream_count']} brute={brute_k}")

    conn = read_db(db)
    metric_rows = {r["link_id"]: r for r in conn.execute(
        "SELECT * FROM member_metrics WHERE stage='after_migration' ORDER BY link_id")}
    src_after = metric_rows[source]["utilization"]
    chk.check("source utilization strictly below threshold after migration",
              src_after < threshold, f"source after={src_after:.6f} T={threshold}")
    target_ok = all(r["utilization"] <= threshold + EPS
                    for lid, r in metric_rows.items() if lid != source)
    chk.check("every target stays at/below threshold", target_ok,
              json.dumps({lid: round(r["utilization"], 4) for lid, r in metric_rows.items()}))
    item_rows = conn.execute(
        "SELECT stream_id, to_link_id FROM migration_items mi "
        "JOIN migration_runs mr ON mr.migration_id=mi.migration_id "
        "WHERE mr.source_link_id=? ORDER BY mi.seq", (source,)).fetchall()
    plan_moves = {(m["stream_id"], m["to_link_id"])
                  for m in (plan or {}).get("migration_set", [])}
    db_moves = {(r["stream_id"], r["to_link_id"]) for r in item_rows}
    chk.check("migration_items table matches plan set", plan_moves == db_moves,
              f"plan={plan_moves} db={db_moves}")
    chk.check("moved set size is the provable minimum", len(db_moves) == brute_k,
              f"db moves={len(db_moves)} brute k={brute_k}")

    cap_high = float(cfg["shaping"]["loss_cap"]["1"])
    high_row = conn.execute(
        "SELECT * FROM shaping_stats WHERE stage='initial' AND link_id='M-A' AND priority=1"
    ).fetchone()
    chk.check("high-priority shaping row has positive integer token params",
              high_row is not None and high_row["token_rate_bps"] > 0
              and high_row["bucket_capacity_bytes"] > 0,
              dict(high_row) if high_row else "missing")
    chk.check("high-priority estimated drop rate <= configured upper bound",
              high_row is not None and high_row["drop_rate"] <= cap_high + 1e-12,
              f"drop={high_row and high_row['drop_rate']} cap={cap_high}")
    totals = conn.execute(
        "SELECT * FROM shaping_member_totals WHERE stage='initial'").fetchall()
    cap_ok = all(r["within_capacity"] == 1
                 and r["max_period_sent_bytes"] <= r["cap_per_period_bytes"] + 1e-6
                 for r in totals)
    chk.check("all members shaped per-period send <= capacity", cap_ok,
              json.dumps([(r["link_id"], round(r["max_period_sent_bytes"], 1),
                           round(r["cap_per_period_bytes"], 1)) for r in totals]))
    conn.close()


def phase_solo_infeasible(chk: Checks, workdir: Path) -> None:
    print("\n== Phase 2b: impossible single-link over-threshold sample ==")
    solo = workdir / "solo"
    solo.mkdir(exist_ok=True)
    (solo / "members.json").write_text(json.dumps({"members": [
        {"link_id": "Solo", "capacity_mbps": 100, "current_utilization": 0.9,
         "health": "healthy", "weight": 1}
    ]}, ensure_ascii=False), encoding="utf-8")
    streams = [{
        "stream_id": f"SO-{i:03d}", "src_ip": f"10.1.0.{i}", "src_port": 20000 + i,
        "dst_ip": "172.30.0.1", "dst_port": 9000, "protocol": "UDP",
        "priority": 2, "bandwidth_mbps": 20,
        "burst": {"frame_size_bytes": 1200, "burst_frames": 4},
    } for i in range(1, 7)]
    (solo / "streams.json").write_text(
        json.dumps({"streams": streams}, ensure_ascii=False), encoding="utf-8")
    (solo / "config.json").write_text(json.dumps({
        "hash_seed": 7, "overload_threshold": 0.85,
        "health_weight_factor": {"healthy": 1.0, "degraded": 0.5, "down": 0.0},
        "shaping": {"period_s": 0.1, "periods": 20, "substeps": 5,
                    "burst_cycle_periods": 5, "protected_share_high": 0.4,
                    "queue_limit_bytes": 1048576,
                    "loss_cap": {"1": 0.01, "2": 0.05, "3": 0.15},
                    "token_rate_mbps": {"1": None, "2": None, "3": None},
                    "bucket_capacity_bytes": {"1": None, "2": None, "3": None}},
    }, ensure_ascii=False), encoding="utf-8")
    db = solo / "solo.db"
    common = ["--streams", str(solo / "streams.json"), "--members", str(solo / "members.json"),
              "--config", str(solo / "config.json"), "--faults", str(solo / "no-faults.json")]
    rc, _, err = run_cli(db, "load", "--reset", *common)
    chk.check("solo load exits 0", rc == 0, err[-400:])
    rc, migrated, err = run_cli(db, "migrate", *common)
    chk.check("solo migrate exits 0 (infeasibility is a result, not crash)", rc == 0, err[-400:])
    plan = (migrated or {}).get("plans", [{}])[0]
    code = (plan.get("blocking") or {}).get("code")
    chk.check("solo overloaded member declared infeasible with blocking code",
              plan.get("feasible") is False and code == "NO_ELIGIBLE_TARGET"
              and bool(plan.get("reason")),
              f"feasible={plan.get('feasible')} code={code} reason={plan.get('reason')}")
    conn = read_db(db)
    row = conn.execute(
        "SELECT feasible, blocked_code, blocked_reason FROM migration_runs").fetchone()
    chk.check("infeasible conclusion persisted in migration_runs",
              row is not None and row["feasible"] == 0
              and row["blocked_code"] == "NO_ELIGIBLE_TARGET",
              dict(row) if row else "no row")
    conn.close()


def phase_fault_scenario(chk: Checks, workdir: Path) -> None:
    print("\n== Phase 3: hand-built member fault + recovery hold ==")
    db = workdir / "fault.db"
    common = ["--streams", str(FAULT_DIR / "streams.json"),
              "--members", str(FAULT_DIR / "members.json"),
              "--faults", str(FAULT_DIR / "faults.json"),
              "--config", str(FAULT_DIR / "config.json")]
    rc, _, err = run_cli(db, "load", "--reset", *common)
    chk.check("fault scenario load exits 0", rc == 0, err[-400:])

    cfg = load_json(FAULT_DIR / "config.json")
    seed = int(cfg["hash_seed"])
    streams = list_records(load_json(FAULT_DIR / "streams.json"), ("streams",))
    members = list_records(load_json(FAULT_DIR / "members.json"), ("members",))
    ids = [str(m["link_id"]) for m in members]
    intervals = ref_intervals(ids, [float(m.get("weight", 1)) for m in members])
    initial_assignment = {
        str(s["stream_id"]): ref_owner(intervals, ids, ref_hash(seed, s)) for s in streams}
    affected = sorted(sid for sid, owner in initial_assignment.items() if owner == "F-B")
    chk.check("fixture has exactly 3 flows on faulted F-B",
              affected == ["FL-004", "FL-005", "FL-006"], str(affected))

    rc, fault1, err = run_cli(db, "fault", "--event", "F-SYN-1", *common)
    chk.check("fault event F-SYN-1 CLI exits 0", rc == 0, err[-500:])
    er = next((e for e in (fault1 or {}).get("event_results", [])
               if e["event"]["event_id"] == "F-SYN-1"), None)
    chk.check("fault drill switches all 3 F-B flows",
              er is not None and er["switch_count"] == 3 and er["remapped"] == 3,
              json.dumps(er, ensure_ascii=False)[:400])

    avail = ["F-A", "F-C"]
    fault_intervals = ref_intervals(avail, [1.0, 1.0])
    expected: dict[str, str] = {}
    for flow in streams:
        sid = str(flow["stream_id"])
        if initial_assignment[sid] == "F-B":
            expected[sid] = ref_owner(fault_intervals, avail, ref_hash(seed, flow))

    conn = read_db(db)
    switch_rows = conn.execute(
        "SELECT stream_id, from_link_id, to_link_id, reason FROM fault_switches "
        "WHERE event_id='F-SYN-1'").fetchall()
    chk.check("fault_switches match independent health-weighted remap",
              len(switch_rows) == 3
              and {r["stream_id"]: r["to_link_id"] for r in switch_rows} == expected
              and all(r["from_link_id"] == "F-B" and "F-SYN-1" in (r["reason"] or "")
                      and "健康权重" in (r["reason"] or "") for r in switch_rows),
              f"db={[(r['stream_id'], r['to_link_id']) for r in switch_rows]} ref={expected}")
    fault_ol = {r["stream_id"]: (r["from_link_id"], r["to_link_id"], r["stage"])
                for r in conn.execute("SELECT * FROM ownership_ledger WHERE stage='fault'")}
    chk.check("ownership ledger records fault stage with before/after",
              all(fault_ol.get(sid) == ("F-B", to, "fault") for sid, to in expected.items()),
              str(fault_ol))
    map_after_fault = {r["stream_id"]: r["current_link_id"]
                       for r in conn.execute("SELECT * FROM current_assignments")}
    conn.close()
    chk.check("current assignments reflect remap",
              all(map_after_fault[sid] == to for sid, to in expected.items()))

    rc, fault2, err = run_cli(db, "fault", "--event", "F-SYN-2", *common)
    chk.check("recovery event F-SYN-2 CLI exits 0", rc == 0, err[-500:])
    rec = next((e for e in (fault2 or {}).get("event_results", [])
                if e["event"]["event_id"] == "F-SYN-2"), None)
    chk.check("recovery result reports pending_return and reverted=false",
              rec is not None and rec["return_state"] == "pending_return"
              and rec["reverted"] is False and set(rec["held_streams"]) == set(expected),
              json.dumps(rec, ensure_ascii=False)[:400])
    conn = read_db(db)
    map_after_recover = {r["stream_id"]: r["current_link_id"]
                         for r in conn.execute("SELECT * FROM current_assignments")}
    runtime = conn.execute(
        "SELECT return_state, runtime_health FROM member_runtime WHERE link_id='F-B'").fetchone()
    hold_count = conn.execute(
        "SELECT COUNT(*) c FROM ownership_ledger WHERE stage='recovery_hold'").fetchone()["c"]
    hold_reasons = [r["reason"] for r in conn.execute(
        "SELECT reason FROM ownership_ledger WHERE stage='recovery_hold'")]
    conn.close()
    chk.check("recovery does not move any flow back", map_after_recover == map_after_fault,
              f"changed={ {s: (map_after_fault.get(s), map_after_recover.get(s)) for s in expected} }")
    chk.check("recovered link marked pending_return in member_runtime",
              runtime is not None and runtime["return_state"] == "pending_return"
              and runtime["runtime_health"] == "healthy",
              dict(runtime) if runtime else "missing")
    chk.check("recovery_hold rows recorded with no-auto-revert reason",
              hold_count == 3 and all("不自动回抢" in reason for reason in hold_reasons),
              f"count={hold_count}")


def phase_main_pipeline(chk: Checks) -> None:
    print("\n== Phase 4: shipped main sample migrate + fault drill on canonical ledger ==")
    rc, migrated, err = run_cli(CANONICAL_DB, "migrate")
    chk.check("main migrate CLI exits 0", rc == 0, err[-500:])
    plan = next((p for p in (migrated or {}).get("plans", [])
                 if p["source_link_id"] == "L-01"), None)
    chk.check("main L-01 migration feasible with 2-stream minimum",
              plan is not None and plan["feasible"] and plan["min_stream_count"] == 2,
              json.dumps(plan and {"feasible": plan["feasible"], "k": plan["min_stream_count"],
                                   "reason": plan["reason"]}, ensure_ascii=False))

    config = load_json(MAIN_SAMPLES / "config.json")
    seed = int(config["hash_seed"])
    all_streams = list_records(load_json(MAIN_SAMPLES / "streams.json"), ("streams",))
    valid_streams = [s for s in all_streams if not str(s["stream_id"]).startswith("S-BAD")]
    raw_members = list_records(load_json(MAIN_SAMPLES / "members.json"), ("members",))
    members = [m for m in raw_members if str(m["link_id"]) in
               {"L-01", "L-02", "L-03", "L-04", "L-05"}]
    ids = [str(m["link_id"]) for m in members]
    intervals = ref_intervals(ids, [float(m.get("weight", 1)) for m in members])
    assignment = {str(s["stream_id"]): ref_owner(intervals, ids, ref_hash(seed, s))
                 for s in valid_streams}
    brute = brute_min_migration(
        "L-01", valid_streams, members, assignment, float(config["overload_threshold"]))
    chk.check("independent brute force confirms main minimum cardinality 2",
              brute is not None and brute[0] == 2, f"brute={brute and brute[0]}")

    rc, faulted, err = run_cli(CANONICAL_DB, "fault")
    chk.check("main fault CLI exits 0", rc == 0, err[-500:])
    f1 = next((e for e in (faulted or {}).get("event_results", [])
               if e["event"]["event_id"] == "F-EVT-001"), None)
    f2 = next((e for e in (faulted or {}).get("event_results", [])
               if e["event"]["event_id"] == "F-EVT-002"), None)
    chk.check("main F-EVT-001 remaps all 6 L-02 flows with reasons",
              f1 is not None and f1["switch_count"] == 6 and f1["remapped"] == 6
              and all(f["reason"] for f in f1["affected_flows"]),
              json.dumps(f1 and f1["switch_count"], ensure_ascii=False))
    chk.check("main F-EVT-002 marks L-02 pending return without revert",
              f2 is not None and f2["return_state"] == "pending_return"
              and f2["reverted"] is False and len(f2["held_streams"]) == 6,
              json.dumps(f2, ensure_ascii=False)[:300])
    conn = read_db(CANONICAL_DB)
    counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("ownership_ledger", "migration_runs", "migration_items",
                      "fault_switches", "fault_events", "shaping_stats")
    }
    conn.close()
    chk.check("canonical ledger contains all drill record types",
              counts["ownership_ledger"] >= 26 + 2 + 6 + 6
              and counts["migration_runs"] >= 1 and counts["migration_items"] == 2
              and counts["fault_switches"] == 6 and counts["fault_events"] == 2
              and counts["shaping_stats"] >= 15,
              json.dumps(counts))


def main() -> int:
    print(f"GSB independent acceptance verifier (repo={REPO})")
    print(f"python={sys.executable} cwd={os.getcwd()}")
    workdir = Path(tempfile.mkdtemp(prefix="gsb_verify_"))
    print(f"temp workdir={workdir}")
    chk = Checks()
    try:
        phase_initial_reference(chk, workdir)
        phase_overload_scenario(chk, workdir)
        phase_solo_infeasible(chk, workdir)
        phase_fault_scenario(chk, workdir)
        phase_main_pipeline(chk)
    except Exception as exc:  # noqa: BLE001 - report harness errors as failures
        import traceback
        traceback.print_exc()
        chk.check("verifier did not raise", False, repr(exc))
    return chk.summary()


if __name__ == "__main__":
    raise SystemExit(main())
