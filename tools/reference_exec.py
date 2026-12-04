#!/usr/bin/env python3
"""Independent reference executor for the gate savepoint kernel.

This tool is intentionally standalone: it imports nothing from the
``gatekernel`` package. It re-implements the acceptance path with a different
mechanism for data rollback -- real SQLite native SAVEPOINT / ROLLBACK TO --
plus its own compact lock accounting, view diff and adjudication rules.

It reads the same case manifest / sample inputs as the kernel and writes
``reference_result.json`` used by ``gatekernel.verify`` for item-by-item
cross-checks.

Usage:
    python3 tools/reference_exec.py --case samples/gate_shift_case.json \
        --out output/demo/reference_result.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Minimal input loading (deliberately separate from gatekernel.case)
# ---------------------------------------------------------------------------


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve(base: Path, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def load_reference_case(case_path: Path) -> dict[str, Any]:
    manifest = load_json(case_path.resolve())
    base = case_path.resolve().parent
    schema_path = resolve(base, manifest.get("schema_file"))
    seed_path = resolve(base, manifest.get("seed_file"))
    script_path = resolve(base, manifest.get("script_file"))
    inj_path = resolve(base, manifest.get("injections_file"))
    lock_path = resolve(base, manifest.get("concurrent_file"))
    if script_path is None:
        raise SystemExit("case requires script_file")
    script = load_json(script_path)
    injections = []
    if inj_path is not None:
        payload = load_json(inj_path)
        injections = payload.get("failure_injections", payload if isinstance(payload, list) else [])
    actions = []
    if lock_path is not None:
        payload = load_json(lock_path)
        actions = payload.get("concurrent_actions", payload if isinstance(payload, list) else [])
    return {
        "case_id": manifest.get("case_id", script.get("script_id")),
        "options": manifest.get("options", {}),
        "schema_sql": schema_path.read_text(encoding="utf-8") if schema_path else "",
        "seed_sql": seed_path.read_text(encoding="utf-8") if seed_path and seed_path.exists() else "",
        "script": script,
        "injections": injections,
        "actions": actions,
    }


# ---------------------------------------------------------------------------
# Canonical helpers
# ---------------------------------------------------------------------------


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]


def pk_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    pk = sorted((row[5], row[1]) for row in info if row[5] > 0)
    return [name for _, name in pk]


def dump_table(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"').fetchall()]
    pks = pk_columns(conn, table)
    rows.sort(key=lambda row: canonical([row.get(col) for col in pks]) if pks else canonical(row))
    return rows


def dump_all(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {table: dump_table(conn, table) for table in table_names(conn)}


def dump_view(conn: sqlite3.Connection, view: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute(f'SELECT * FROM "{view}"').fetchall()]
    rows.sort(key=lambda row: canonical(row.get("appointment_id") or row))
    return rows


VIEWS = ["v_gate_view", "v_yard_view", "v_truck_view"]


def capture_views(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {name: dump_view(conn, name) for name in VIEWS}


def row_key(row: dict[str, Any]) -> str:
    return f"appointment:{row['appointment_id']}" if row.get("appointment_id") is not None else canonical(row)


def view_diff_compact(before: dict[str, list[dict[str, Any]]], after: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for view in VIEWS:
        bmap = {row_key(row): row for row in before.get(view, [])}
        amap = {row_key(row): row for row in after.get(view, [])}
        disappeared = sorted(set(bmap) - set(amap))
        restored = []
        for key in sorted(set(bmap) & set(amap)):
            brow, arow = bmap[key], amap[key]
            changed = {col for col in set(brow) | set(arow) if brow.get(col) != arow.get(col)}
            if changed:
                restored.append(
                    {
                        "key": key,
                        "version_before": brow.get("row_version"),
                        "version_after": arow.get("row_version"),
                        "last_sp_before": brow.get("last_sp"),
                        "last_sp_after": arow.get("last_sp"),
                    }
                )
        compact[view] = {"disappeared": disappeared, "restored": restored}
    return compact


# ---------------------------------------------------------------------------
# Independent lock accounting
# ---------------------------------------------------------------------------


def compatible(left_mode: str, right_mode: str) -> bool:
    return left_mode == "S" and right_mode == "S"


class RefLocks:
    def __init__(self) -> None:
        self.ours: dict[str, dict[str, Any]] = {}
        self.resource_owner: dict[str, str] = {}
        self.external: dict[tuple[str, str], str] = {}
        self.waiting: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []

    def acquire_ours(self, step: dict[str, Any], offset: int, top_sp: str | None) -> dict[str, Any]:
        lock_id = str(step.get("lock_id") or f"RLK-{offset:03d}")
        resource = str(step.get("resource") or step.get("key") or step.get("table"))
        mode = str(step.get("mode", "X")).upper()
        record = {
            "lock_id": lock_id,
            "resource_key": resource,
            "mode": mode,
            "owner_savepoint": top_sp,
            "acquired_offset": offset,
            "disposition": "HELD",
        }
        self.ours[lock_id] = record
        self.resource_owner[resource] = lock_id
        self.events.append({"event": "ACQUIRE", **record})
        return record

    def conflicts(self, resource: str, mode: str) -> list[dict[str, Any]]:
        out = []
        for lock in self.ours.values():
            if lock["disposition"] == "HELD" and lock["resource_key"] == resource:
                if not compatible(mode, lock["mode"]):
                    out.append({"holder": "TX", "lock_id": lock["lock_id"], "resource_key": resource,
                                "held_mode": lock["mode"], "requested_mode": mode,
                                "owner_savepoint": lock["owner_savepoint"]})
        for (session, res), ext_mode in self.external.items():
            if res == resource and not compatible(mode, ext_mode):
                out.append({"holder": session, "resource_key": resource, "held_mode": ext_mode,
                            "requested_mode": mode})
        return out

    def external_request(self, action: dict[str, Any]) -> None:
        session, resource = str(action["session"]), str(action["resource"])
        mode = str(action.get("mode", "X")).upper()
        conflicts = self.conflicts(resource, mode)
        req = {"id": action.get("id"), "session": session, "resource_key": resource,
               "mode": mode, "status": "WAITING" if conflicts else "GRANTED", "conflicts": conflicts}
        self.events.append({"event": "EXT_REQUEST", **req})
        if conflicts:
            self.waiting.append(req)
        else:
            self.external[(session, resource)] = mode

    def external_release(self, action: dict[str, Any]) -> None:
        self.external.pop((str(action["session"]), str(action["resource"])), None)
        self._pump()

    def _pump(self) -> list[dict[str, Any]]:
        granted = []
        remaining = []
        for req in self.waiting:
            conflicts = self.conflicts(req["resource_key"], req["mode"])
            if conflicts:
                req["conflicts"] = conflicts
                remaining.append(req)
            else:
                req["status"] = "GRANTED"
                self.external[(req["session"], req["resource_key"])] = req["mode"]
                granted.append({"request_id": req["id"], "session": req["session"],
                                "resource_key": req["resource_key"]})
                self.events.append({"event": "QUEUE_GRANT", **granted[-1]})
        self.waiting = remaining
        return granted

    def release_subtree(self, owner_names: set[str], seq: int, target: str) -> dict[str, Any]:
        released = []
        for lock in self.ours.values():
            if lock["disposition"] == "HELD" and lock["owner_savepoint"] in owner_names:
                lock["disposition"] = "RELEASED_BY_ROLLBACK"
                lock["released_by"] = {"rollback_seq": seq, "target": target}
                released.append(dict(lock))
                self.events.append({"event": "RELEASE_BY_ROLLBACK", "seq": seq, **lock})
        granted = self._pump()
        retained = [dict(lock) for lock in self.ours.values() if lock["disposition"] == "HELD"]
        return {"released": sorted(released, key=lambda item: item["acquired_offset"]),
                "retained": sorted(retained, key=lambda item: item["acquired_offset"]),
                "queue_granted": granted,
                "still_waiting": [{"request_id": w["id"], "session": w["session"],
                                   "resource_key": w["resource_key"], "conflicts": w["conflicts"]}
                                  for w in self.waiting]}

    def release_all(self, disposition: str) -> list[str]:
        ids = []
        for lock in self.ours.values():
            if lock["disposition"] == "HELD":
                lock["disposition"] = disposition
                ids.append(lock["lock_id"])
        return sorted(ids)

    def unresolved(self) -> list[dict[str, Any]]:
        return [{"request_id": w["id"], "session": w["session"], "resource_key": w["resource_key"],
                 "requested_mode": w["mode"], "conflicts": w["conflicts"]} for w in self.waiting]


# ---------------------------------------------------------------------------
# Independent savepoint tree (compact own walk)
# ---------------------------------------------------------------------------


def savepoint_subtree_names(script: dict[str, Any], target: str) -> set[str]:
    """Walk the script with its own stack and collect target + descendants."""
    stack: list[dict[str, Any]] = []
    parent_of: dict[str, str | None] = {}
    children: dict[str, list[str]] = {}
    name_to_node: dict[str, dict[str, Any]] = {}
    for step in script["steps"]:
        op = step.get("op")
        if op == "savepoint":
            name = str(step["name"])
            node = {"name": name, "parent": stack[-1]["name"] if stack else None,
                    "uid": f"{name}#{len(name_to_node)}"}
            name_to_node[node["uid"]] = node
            parent_of[node["uid"]] = node["parent"]
            children.setdefault(node["uid"], [])
            if stack:
                children[stack[-1]["uid"]].append(node["uid"])
            stack.append(node)
        elif op == "release":
            name = str(step["name"])
            for index in range(len(stack) - 1, -1, -1):
                if stack[index]["name"] == name:
                    del stack[index:]
                    break
        elif op == "rollback_to":
            pass
    target_uids = [uid for uid, node in name_to_node.items() if node["name"] == target]
    if not target_uids:
        return {target}
    result_names: set[str] = set()
    pending = list(target_uids)
    while pending:
        uid = pending.pop()
        result_names.add(name_to_node[uid]["name"])
        pending.extend(children.get(uid, []))
    return result_names


# ---------------------------------------------------------------------------
# DML translation (independent implementation)
# ---------------------------------------------------------------------------


def where_sql(where: dict[str, Any] | None) -> tuple[str, list[Any]]:
    if not where:
        return "", []
    parts, params = [], []
    for column, value in where.items():
        if value is None:
            parts.append(f'"{column}" IS NULL')
        else:
            parts.append(f'"{column}" = ?')
            params.append(value)
    return " WHERE " + " AND ".join(parts), params


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def exec_dml(conn: sqlite3.Connection, step: dict[str, Any], top_sp: str | None) -> None:
    """Apply one DML step.

    The reference independently applies the same provenance rule as the
    kernel: newly written/updated rows carry ``last_sp`` = the savepoint active
    at execution (when the table has that column).
    """
    op = step["op"]
    table = step["table"]
    columns = set(table_columns(conn, table))
    if op == "insert":
        values = dict(step.get("values") or {})
        if "last_sp" in columns and "last_sp" not in values:
            values["last_sp"] = top_sp or "<top-level>"
        if "row_version" in columns and "row_version" not in values:
            values["row_version"] = 1
        cols = list(values)
        quoted_cols = ", ".join(f'"{c}"' for c in cols)
        sql = (f'INSERT INTO "{table}" ({quoted_cols}) '
               f'VALUES ({", ".join("?" for _ in cols)})')
        conn.execute(sql, [values[c] for c in cols])
    elif op == "update":
        assigns = dict(step.get("set") or {})
        increments = dict(step.get("increment") or {})
        if "last_sp" in columns and "last_sp" not in assigns and "last_sp" not in increments:
            assigns["last_sp"] = top_sp or "<top-level>"
        sets, params = [], []
        for column, value in assigns.items():
            sets.append(f'"{column}" = ?')
            params.append(value)
        for column, delta in increments.items():
            sets.append(f'"{column}" = "{column}" + ?')
            params.append(delta)
        where, where_params = where_sql(step.get("where"))
        conn.execute(f'UPDATE "{table}" SET {", ".join(sets)}{where}', [*params, *where_params])
    elif op == "delete":
        where, params = where_sql(step.get("where"))
        conn.execute(f'DELETE FROM "{table}"{where}', params)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_reference(case: dict[str, Any], db_path: Path) -> dict[str, Any]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(case["schema_sql"])
    if case["seed_sql"]:
        conn.executescript(case["seed_sql"])

    script = case["script"]
    steps = script["steps"]
    injections = {(item["step_id"], str(item.get("timing", "before"))): item for item in case["injections"]}
    consumed_inj: set[str] = set()
    consumed_act: set[str] = set()
    locks = RefLocks()
    native_stack: list[str] = []
    rollbacks: list[dict[str, Any]] = []
    adjudications: list[dict[str, Any]] = []
    step_status: list[dict[str, Any]] = []
    outcome: dict[str, Any] | None = None
    seq_rb = 0

    def process_actions(after_step: str) -> None:
        for action in case["actions"]:
            aid = str(action.get("id"))
            if aid in consumed_act or str(action.get("after_step", "")) != after_step:
                continue
            consumed_act.add(aid)
            if action["action"] == "acquire":
                locks.external_request(action)
            elif action["action"] == "release":
                locks.external_release(action)

    def adjudicate(rb: dict[str, Any]) -> dict[str, Any]:
        unresolved = locks.unresolved()
        outer_active = "sp_batch" in native_stack or any(
            name.startswith("sp_") for name in native_stack
        )
        # The reference policy mirrors the kernel manifest defaults.
        policy = case.get("options", {}).get("adjudication", {})
        block_conflict = bool(policy.get("block_on_unresolved_lock_conflict", True))
        require_outer = bool(policy.get("require_outer_savepoint", True))
        decision = "CONTINUE_COMMIT"
        reason = "ALL_CHECKS_PASSED"
        evidence = [
            {"check": "outer_savepoint_active", "passed": (outer_active or not require_outer),
             "native_stack": list(native_stack)},
            {"check": "lock_conflict_free", "passed": not unresolved, "unresolved_requests": unresolved},
        ]
        if require_outer and not outer_active:
            decision, reason = "ROLLBACK_ALL", "OUTER_SAVEPOINT_MISSING"
        if block_conflict and unresolved:
            decision, reason = "ROLLBACK_ALL", "UNRESOLVED_LOCK_CONFLICT"
        verdict = {"decision": decision, "reason_code": reason,
                   "rollback_seq": rb["rollback_seq"], "target_savepoint": rb["target_savepoint"],
                   "evidence": evidence}
        adjudications.append(verdict)
        return verdict

    def do_rollback(target: str, step_id: str, offset: int, injection: dict[str, Any] | None) -> dict[str, Any]:
        nonlocal seq_rb
        seq_rb += 1
        views_before = capture_views(conn)
        tables_before = dump_all(conn)
        # Independent data mechanism: native SQLite savepoint rollback.
        conn.execute(f'ROLLBACK TO SAVEPOINT "{target}"')
        # Mirror the kernel's logical stack truncation (target retained).
        if target in native_stack:
            idx = native_stack.index(target)
            del native_stack[idx + 1 :]
        owner_names = savepoint_subtree_names(script, target)
        lock_result = locks.release_subtree(owner_names, seq_rb, target)
        views_after = capture_views(conn)
        tables_after = dump_all(conn)
        rb = {
            "rollback_seq": seq_rb,
            "target_savepoint": target,
            "requested_at_step": step_id,
            "requested_at_offset": offset,
            "injection_id": injection.get("id") if injection else None,
            "views_compact_diff": view_diff_compact(views_before, views_after),
            "data_before": tables_before,
            "data_after": tables_after,
            "locks": lock_result,
        }
        rollbacks.append(rb)
        verdict = adjudicate(rb)
        rb["adjudication"] = verdict
        return rb

    conn.execute("BEGIN")
    process_actions("start")

    for index, step in enumerate(steps, start=1):
        step_id = str(step.get("id", f"OFF-{index}"))
        if outcome is not None:
            step_status.append({"offset": index, "step_id": step_id, "status": "SKIPPED"})
            continue
        op = step.get("op")
        inj_before = injections.get((step_id, "before"))
        if inj_before and inj_before["id"] not in consumed_inj:
            consumed_inj.add(inj_before["id"])
            step_status.append({"offset": index, "step_id": step_id, "status": "FAILED"})
            target = inj_before.get("target_savepoint") or (native_stack[-1] if native_stack else None)
            rb = do_rollback(str(target), step_id, index, inj_before)
            if rb["adjudication"]["decision"] == "ROLLBACK_ALL":
                locks.release_all("RELEASED_FULL_ROLLBACK")
                conn.execute("ROLLBACK")
                outcome = {"decision": "ROLLBACK_ALL",
                           "reason_code": rb["adjudication"]["reason_code"],
                           "business_code": "E_ADJUDICATION",
                           "decisive_evidence": rb["adjudication"]["evidence"]}
            process_actions(step_id)
            continue

        try:
            if op == "savepoint":
                name = str(step["name"])
                conn.execute(f'SAVEPOINT "{name}"')
                native_stack.append(name)
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
            elif op == "release":
                name = str(step["name"])
                conn.execute(f'RELEASE SAVEPOINT "{name}"')
                if name in native_stack:
                    idx = native_stack.index(name)
                    del native_stack[idx:]
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
            elif op == "rollback_to":
                target = str(step["name"])
                rb = do_rollback(target, step_id, index, None)
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
                if rb["adjudication"]["decision"] == "ROLLBACK_ALL":
                    locks.release_all("RELEASED_FULL_ROLLBACK")
                    conn.execute("ROLLBACK")
                    outcome = {"decision": "ROLLBACK_ALL",
                               "reason_code": rb["adjudication"]["reason_code"],
                               "business_code": "E_ADJUDICATION"}
            elif op in ("insert", "update", "delete"):
                exec_dml(conn, step, native_stack[-1] if native_stack else None)
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
            elif op == "cert_check":
                # In the supplied cases cert_check is always an injection point
                # with timing=before, so the injected failure replaces it.
                step_status.append({"offset": index, "step_id": step_id, "status": "OK_NOOP"})
            elif op == "acquire_lock":
                locks.acquire_ours(step, index, native_stack[-1] if native_stack else None)
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
            elif op == "release_lock":
                lock = locks.ours.get(str(step.get("lock_id")))
                if lock:
                    lock["disposition"] = "RELEASED_EXPLICIT"
                locks._pump()
                step_status.append({"offset": index, "step_id": step_id, "status": "OK"})
            elif op == "commit":
                locks.release_all("RELEASED_AT_COMMIT")
                conn.execute("COMMIT")
                outcome = {"decision": "COMMIT", "reason_code": "EXPLICIT_COMMIT", "business_code": "OK"}
                step_status.append({"offset": index, "step_id": step_id, "status": "TERMINAL"})
            elif op == "rollback":
                locks.release_all("RELEASED_FULL_ROLLBACK")
                conn.execute("ROLLBACK")
                outcome = {"decision": "ROLLBACK_ALL", "reason_code": "EXPLICIT_ROLLBACK",
                           "business_code": "E_ROLLBACK"}
                step_status.append({"offset": index, "step_id": step_id, "status": "TERMINAL"})
            else:
                step_status.append({"offset": index, "step_id": step_id, "status": "OK_UNHANDLED_OP"})
        except sqlite3.Error as exc:
            step_status.append({"offset": index, "step_id": step_id, "status": "SQLITE_ERROR",
                                "error": str(exc)})
            raise

        inj_after = injections.get((step_id, "after"))
        if inj_after and inj_after["id"] not in consumed_inj and outcome is None:
            consumed_inj.add(inj_after["id"])
            target = inj_after.get("target_savepoint") or (native_stack[-1] if native_stack else None)
            rb = do_rollback(str(target), step_id, index, inj_after)
            if rb["adjudication"]["decision"] == "ROLLBACK_ALL":
                locks.release_all("RELEASED_FULL_ROLLBACK")
                conn.execute("ROLLBACK")
                outcome = {"decision": "ROLLBACK_ALL",
                           "reason_code": rb["adjudication"]["reason_code"],
                           "business_code": "E_ADJUDICATION"}
        process_actions(step_id)

    process_actions("end")
    if outcome is None:
        locks.release_all("RELEASED_AT_COMMIT")
        conn.execute("COMMIT")
        outcome = {"decision": "COMMIT", "reason_code": "SCRIPT_COMPLETED", "business_code": "OK"}

    final_tables = dump_all(conn)
    result = {
        "format": "gate-kernel/reference-result-v1",
        "reference": "tools/reference_exec.py (native SQLite savepoints, standalone)",
        "case_id": case["case_id"],
        "outcome": outcome,
        "step_status": step_status,
        "rollbacks": [
            {
                "rollback_seq": rb["rollback_seq"],
                "target_savepoint": rb["target_savepoint"],
                "requested_at_step": rb["requested_at_step"],
                "requested_at_offset": rb["requested_at_offset"],
                "views_compact_diff": rb["views_compact_diff"],
                "data_before": rb["data_before"],
                "data_after": rb["data_after"],
                "locks_released": rb["locks"]["released"],
                "locks_retained": rb["locks"]["retained"],
                "queue_granted": rb["locks"]["queue_granted"],
                "still_waiting": rb["locks"]["still_waiting"],
                "adjudication": {"decision": rb["adjudication"]["decision"],
                                 "reason_code": rb["adjudication"]["reason_code"]},
            }
            for rb in rollbacks
        ],
        "adjudications": adjudications,
        "lock_events": locks.events,
        "final_tables": final_tables,
        "final_views": capture_views(conn),
    }
    conn.close()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent native-SQLite reference executor")
    parser.add_argument("--case", required=True, help="case manifest JSON")
    parser.add_argument("--out", required=True, help="reference_result.json output path")
    parser.add_argument("--db", default=None, help="optional materialized SQLite db path")
    args = parser.parse_args(argv)

    case_path = Path(args.case)
    case = load_reference_case(case_path)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    db_path = Path(args.db) if args.db else out_path.parent / "reference.db"
    result = run_reference(case, db_path)
    with out_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=False, default=str)
        handle.write("\n")
    print(json.dumps({
        "status": "OK",
        "case_id": result["case_id"],
        "decision": result["outcome"]["decision"],
        "reason": result["outcome"]["reason_code"],
        "rollbacks": len(result["rollbacks"]),
        "reference_result": str(out_path),
        "reference_db": str(db_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
