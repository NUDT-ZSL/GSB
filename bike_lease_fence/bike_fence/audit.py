"""独立核算基准与持久化比对。

本模块不导入 ``engine``，而是仅依据 ``ScenarioBundle``（种子生成的
声明与事件流）用另一套直接的过程式实现重新推进时间线、发放令牌、
复算裁决与归属版本，然后与 SQLite 中持久化的引擎产物逐行比对，
逐站点逐请求标注偏差来源（令牌发放 / 栅栏裁决），并输出单调性结论。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from .model import EventType, LeaseState, RejectReason, ScenarioBundle, Verdict
from .storage import Storage


@dataclass
class AuditReport:
    ok: bool
    findings: list[dict[str, Any]] = field(default_factory=list)
    request_checks: list[dict[str, Any]] = field(default_factory=list)
    site_monotonicity: list[dict[str, Any]] = field(default_factory=list)
    terminal_chains: list[dict[str, Any]] = field(default_factory=list)
    ledger_checks: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, str] = field(default_factory=dict)


def independent_replay(bundle: ScenarioBundle) -> dict[str, Any]:
    """从输入独立重放，返回每站点台账/版本/移交/裁决/计数真值。"""
    declarations = {d.terminal_id: d for d in bundle.declarations}
    events = sorted(bundle.events, key=lambda e: (e.time, e.seq))
    sites: dict[str, dict[str, Any]] = {}
    for site_id in bundle.site_ids():
        sites[site_id] = {
            "counter": 0,
            "lseq": 0,
            "ledger": [],
            "owner": None,
            "otoken": None,
            "over": None,
            "last_owner": None,
            "last_token": None,
            "last_ver": None,
            "last_exit": None,
            "next_ver": 1,
            "versions": [],
            "handovers": [],
            "leases": {},
            "active": {},
            "tstate": {},
            "episodes": {},
            "timers": [],
            "timer_epoch": {},
            "count": 0,
            "counts_by_seq": {},
            "verdicts": {},
        }

    def add_ledger(st: dict, token: int, kind: str, holder: str | None,
                   time: int, seq: int | None, reason: str) -> dict:
        st["lseq"] += 1
        row = {
            "ledger_order": st["lseq"], "token": token, "kind": kind,
            "holder_terminal": holder, "time": time, "event_seq": seq,
            "reason": reason,
        }
        st["ledger"].append(row)
        return row

    def alloc(st: dict, kind: str, holder: str | None, time: int,
              seq: int | None, reason: str) -> int:
        st["counter"] += 1
        return add_ledger(st, st["counter"], kind, holder, time, seq, reason)["token"]

    def marker(st: dict, token: int, kind: str, holder: str | None, time: int,
               seq: int | None, reason: str) -> int:
        return add_ledger(st, token, kind, holder, time, seq, reason)["token"]

    def schedule(st: dict, lease_id: str, expires_at: int) -> None:
        epoch = st["timer_epoch"].get(lease_id, 0) + 1
        st["timer_epoch"][lease_id] = epoch
        heapq.heappush(st["timers"], (expires_at, lease_id, epoch))

    def version_row(st: dict, version: int) -> dict:
        return next(v for v in st["versions"] if v["version"] == version)

    def expire_due(st: dict, now: int) -> None:
        while st["timers"] and st["timers"][0][0] <= now:
            expires_at, lease_id, epoch = heapq.heappop(st["timers"])
            lease = st["leases"].get(lease_id)
            if lease is None:
                continue
            if st["timer_epoch"].get(lease_id) != epoch:
                continue
            if lease["expires_at"] != expires_at or lease["state"] != LeaseState.ACTIVE:
                continue
            lease["state"] = LeaseState.EXPIRED
            st["tstate"][lease["term"]] = LeaseState.EXPIRED
            if st["owner"] == lease["term"] and st["over"] == lease["ver"]:
                version_row(st, lease["ver"])["superseded_at"] = now
                st["owner"] = None
                st["otoken"] = None
                st["over"] = None
                st["last_owner"] = lease["term"]
                st["last_token"] = lease["latest"]
                st["last_ver"] = lease["ver"]
                st["last_exit"] = LeaseState.EXPIRED

    def new_lease(st: dict, site_id: str, term: str, version: int, time: int,
                  seq: int, token: int) -> dict:
        ttl = declarations[term].lease_ttl
        episode = st["episodes"].get(term, 0) + 1
        st["episodes"][term] = episode
        lease_id = f"{site_id}-{term}-L{episode}"
        lease = {
            "lid": lease_id, "term": term, "ver": version,
            "state": LeaseState.ACTIVE, "granted": time,
            "expires_at": time + ttl, "ttl": ttl,
            "grant_token": token, "latest": token,
            "gseq": seq, "eseq": seq,
        }
        st["leases"][lease_id] = lease
        st["active"][term] = lease_id
        st["tstate"][term] = LeaseState.ACTIVE
        schedule(st, lease_id, lease["expires_at"])
        return lease

    def add_version(st: dict, term: str, version: int, token: int, time: int,
                    expires_at: int, source: str | None, reason: str,
                    seq: int) -> dict:
        row = {
            "version": version, "terminal_id": term, "token": token,
            "granted_at": time, "expires_at": expires_at,
            "superseded_at": None, "handover_from": source,
            "handover_reason": reason, "event_seq": seq,
            "latest_token": token, "latest_token_at": time,
        }
        st["versions"].append(row)
        return row

    def handover(site_id: str, ev: Any, frm: str, from_token: int,
                  from_version: int | None, reason: str) -> None:
        st = sites[site_id]
        to = ev.terminal_id
        now = ev.time
        marker(st, from_token, "FREEZE", frm, now, ev.seq, "FREEZE_OLD_TOKEN")
        if from_version is not None:
            old_version = version_row(st, from_version)
            if old_version["superseded_at"] is None:
                old_version["superseded_at"] = now
        old_lid = st["active"].get(frm)
        if old_lid and st["leases"][old_lid]["state"] == LeaseState.ACTIVE:
            if reason == "priority_preempt":
                st["leases"][old_lid]["state"] = LeaseState.REVOKED
                st["tstate"][frm] = LeaseState.REVOKED
            else:
                st["leases"][old_lid]["state"] = LeaseState.EXPIRED
                st["tstate"][frm] = LeaseState.EXPIRED
        max_issued = max(
            (r["token"] for r in st["ledger"]
             if r["kind"] in ("GRANT", "RENEW")),
            default=0,
        )
        barrier = alloc(st, "BARRIER", None, now, ev.seq, "HANDOVER_BARRIER")
        version = st["next_ver"]
        st["next_ver"] += 1
        new_token = alloc(st, "GRANT", to, now, ev.seq, "HANDOVER_GRANT")
        lease = new_lease(st, site_id, to, version, now, ev.seq, new_token)
        add_version(st, to, version, new_token, now, lease["expires_at"],
                    frm, reason, ev.seq)
        st["owner"] = to
        st["otoken"] = new_token
        st["over"] = version
        st["last_owner"] = to
        st["last_token"] = new_token
        st["last_ver"] = version
        st["last_exit"] = None
        st["handovers"].append({
            "site_id": site_id, "version": version, "time": now,
            "event_seq": ev.seq, "from_terminal": frm,
            "from_token": from_token, "from_version": from_version,
            "to_terminal": to, "to_token": new_token,
            "barrier_token": barrier, "max_issued_before": max_issued,
            "reason": reason,
        })

    def handle_apply(site_id: str, ev: Any) -> None:
        st = sites[site_id]
        term = ev.terminal_id
        declaration = declarations[term]
        active_lid = st["active"].get(term)
        if active_lid and st["leases"][active_lid]["state"] == LeaseState.ACTIVE:
            return
        if st["owner"] is not None:
            owner_priority = declarations[st["owner"]].priority
            if declaration.priority > owner_priority:
                handover(site_id, ev, st["owner"], st["otoken"], st["over"],
                         "priority_preempt")
            return
        if st["last_owner"] is not None and st["last_owner"] != term:
            suffix = st["last_exit"].lower() if st["last_exit"] else "unknown"
            handover(site_id, ev, st["last_owner"], st["last_token"],
                     st["last_ver"], f"takeover_after_{suffix}")
            return
        is_regrant = st["last_owner"] == term
        reason = "same_terminal_regrant" if is_regrant else "initial_grant"
        version = st["next_ver"]
        st["next_ver"] += 1
        token = alloc(st, "GRANT", term, ev.time, ev.seq, reason)
        lease = new_lease(st, site_id, term, version, ev.time, ev.seq, token)
        add_version(st, term, version, token, ev.time, lease["expires_at"],
                    None, reason, ev.seq)
        st["owner"] = term
        st["otoken"] = token
        st["over"] = version
        st["last_owner"] = term
        st["last_token"] = token
        st["last_ver"] = version
        st["last_exit"] = None

    def handle_renew(site_id: str, ev: Any) -> None:
        st = sites[site_id]
        term = ev.terminal_id
        active_lid = st["active"].get(term)
        lease = st["leases"].get(active_lid) if active_lid else None
        if not (lease and lease["state"] == LeaseState.ACTIVE
                and st["owner"] == term and st["over"] == lease["ver"]):
            return
        new_expires = ev.time + declarations[term].lease_ttl
        token = alloc(st, "RENEW", term, ev.time, ev.seq, "LEASE_RENEW")
        lease["expires_at"] = new_expires
        lease["latest"] = token
        lease["eseq"] = ev.seq
        schedule(st, lease["lid"], new_expires)
        st["otoken"] = token
        version_row(st, lease["ver"])["latest_token"] = token
        version_row(st, lease["ver"])["latest_token_at"] = ev.time

    def handle_release(site_id: str, ev: Any) -> None:
        st = sites[site_id]
        term = ev.terminal_id
        active_lid = st["active"].get(term)
        lease = st["leases"].get(active_lid) if active_lid else None
        if not (lease and lease["state"] == LeaseState.ACTIVE
                and st["owner"] == term):
            return
        lease["state"] = LeaseState.RELEASED
        st["tstate"][term] = LeaseState.RELEASED
        version_row(st, lease["ver"])["superseded_at"] = ev.time
        st["owner"] = None
        st["otoken"] = None
        st["over"] = None
        st["last_owner"] = term
        st["last_token"] = lease["latest"]
        st["last_ver"] = lease["ver"]
        st["last_exit"] = LeaseState.RELEASED

    def handle_write(site_id: str, ev: Any) -> None:
        st = sites[site_id]
        before = st["count"]
        if st["owner"] is None or st["otoken"] is None:
            verdict, reason, cur_owner, cur_token = (
                Verdict.REJECT, RejectReason.NO_OWNER, None, None)
            after = before
        elif ev.token is None or ev.token < st["otoken"]:
            verdict, reason = Verdict.REJECT, RejectReason.STALE_TOKEN
            cur_owner, cur_token = st["owner"], st["otoken"]
            after = before
        else:
            verdict, reason = Verdict.ALLOW, "FENCE_OK"
            cur_owner, cur_token = st["owner"], st["otoken"]
            if ev.etype == EventType.VEHICLE_WRITE:
                after = int(ev.payload.get("bike_count", before))
                st["count"] = after
            else:
                after = before
        st["counts_by_seq"][ev.seq] = after
        st["verdicts"][ev.seq] = {
            "request_seq": ev.seq, "site_id": site_id,
            "carried_token": ev.token, "verdict": verdict,
            "reason_code": reason, "current_owner": cur_owner,
            "current_token": cur_token, "count_after": after,
        }

    def dispatch(ev: Any) -> None:
        if ev.etype == EventType.LEASE_APPLY:
            handle_apply(ev.site_id, ev)
        elif ev.etype == EventType.LEASE_RENEW:
            handle_renew(ev.site_id, ev)
        elif ev.etype == EventType.LEASE_RELEASE:
            handle_release(ev.site_id, ev)
        elif ev.etype in (EventType.LINK_LOST, EventType.LINK_RECONNECT):
            st = sites[ev.site_id]
            st.setdefault("online", {})[ev.terminal_id] = (
                ev.etype == EventType.LINK_RECONNECT)
        elif ev.etype in (EventType.VEHICLE_WRITE, EventType.CONFIG_UPDATE):
            handle_write(ev.site_id, ev)

    index = 0
    while index < len(events) or any(st["timers"] for st in sites.values()):
        next_event_time = events[index].time if index < len(events) else None
        next_expiry = None
        for st in sites.values():
            if st["timers"] and (next_expiry is None
                                 or st["timers"][0][0] < next_expiry):
                next_expiry = st["timers"][0][0]
        candidates = [t for t in (next_event_time, next_expiry) if t is not None]
        if not candidates:
            break
        now = min(candidates)
        for st in sites.values():
            expire_due(st, now)
        while index < len(events) and events[index].time <= now:
            event = events[index]
            index += 1
            dispatch(event)

    return {"sites": sites, "events": events}


def _add_finding(findings: list[dict], site_id: str | None, scope: str,
                 ref_key: str, source: str, severity: str, message: str,
                 expected: Any = None, actual: Any = None) -> None:
    findings.append({
        "site_id": site_id, "scope": scope, "ref_key": ref_key,
        "source": source, "severity": severity, "message": message,
        "expected": None if expected is None else str(expected),
        "actual": None if actual is None else str(actual),
    })


def run_audit(bundle: ScenarioBundle, storage: Storage) -> AuditReport:
    """以独立重放结果为真值，比对 SQLite 持久化产物并生成核对报告。"""
    replay = independent_replay(bundle)
    expected_sites = replay["sites"]
    findings: list[dict[str, Any]] = []
    request_checks: list[dict[str, Any]] = []
    ledger_checks: list[dict[str, Any]] = []
    site_monotonicity: list[dict[str, Any]] = []
    terminal_chains: list[dict[str, Any]] = []

    # 1) 令牌台账逐行比对（含 FREEZE/BARRIER 标记）。
    ledger_match = True
    for site_id in bundle.site_ids():
        expected_rows = expected_sites[site_id]["ledger"]
        db_rows = storage.query(
            "SELECT * FROM token_ledger WHERE site_id=? ORDER BY ledger_order, id",
            (site_id,),
        )
        if len(expected_rows) != len(db_rows):
            ledger_match = False
            _add_finding(findings, site_id, "token_ledger", site_id,
                         "TOKEN_ISSUANCE", "ERROR",
                         f"台账行数不一致：独立核算 {len(expected_rows)} 行，"
                         f"持久化 {len(db_rows)} 行",
                         len(expected_rows), len(db_rows))
        for position, (expected_row, db_row) in enumerate(
                zip(expected_rows, db_rows), start=1):
            differences = []
            for expected_key, db_column in (
                ("token", "token"), ("kind", "kind"),
                ("holder_terminal", "holder_terminal"),
                ("time", "time"), ("event_seq", "event_seq"),
                ("reason", "reason"),
            ):
                if expected_row[expected_key] != db_row[db_column]:
                    differences.append(
                        f"{expected_key}: 期望 {expected_row[expected_key]!r} "
                        f"vs 持久化 {db_row[db_column]!r}"
                    )
            check = {
                "site_id": site_id, "ledger_order": position,
                "token": expected_row["token"], "kind": expected_row["kind"],
                "holder": expected_row["holder_terminal"],
                "match": not differences, "differences": differences,
            }
            ledger_checks.append(check)
            if differences:
                ledger_match = False
                _add_finding(findings, site_id, "token_ledger",
                             f"{site_id}#L{position}", "TOKEN_ISSUANCE",
                             "ERROR", "台账行不一致：" + "；".join(differences))

    # 2) 逐请求裁决比对，并标注偏差来源。
    db_adjudications = {
        row["request_seq"]: row
        for row in storage.query("SELECT * FROM adjudication")
    }
    requests_checked = 0
    token_deviations = 0
    fence_deviations = 0
    for event in bundle.events:
        if event.etype not in (EventType.VEHICLE_WRITE, EventType.CONFIG_UPDATE):
            continue
        requests_checked += 1
        expected = expected_sites[event.site_id]["verdicts"][event.seq]
        db_row = db_adjudications.get(event.seq)
        if db_row is None:
            fence_deviations += 1
            _add_finding(findings, event.site_id, "adjudication", event.seq,
                         "FENCE_ADJUDICATION", "ERROR",
                         "持久化缺少该请求的裁决记录")
            request_checks.append({
                "request_seq": event.seq, "site_id": event.site_id,
                "terminal_id": event.terminal_id, "carried_token": event.token,
                "expected_verdict": expected["verdict"],
                "persisted_verdict": None,
                "expected_current_token": expected["current_token"],
                "persisted_current_token": None,
                "source": "FENCE_ADJUDICATION", "match": False,
            })
            continue
        current_mismatch = db_row["current_token"] != expected["current_token"]
        owner_mismatch = db_row["current_owner"] != expected["current_owner"]
        verdict_mismatch = (
            db_row["verdict"] != expected["verdict"]
            or db_row["reason_code"] != expected["reason_code"]
        )
        if current_mismatch or owner_mismatch:
            source = "TOKEN_ISSUANCE"
            token_deviations += 1
        elif verdict_mismatch:
            source = "FENCE_ADJUDICATION"
            fence_deviations += 1
        else:
            source = "OK"
        match = source == "OK"
        request_checks.append({
            "request_seq": event.seq, "site_id": event.site_id,
            "terminal_id": event.terminal_id, "kind": event.etype,
            "carried_token": event.token,
            "expected_verdict": expected["verdict"],
            "persisted_verdict": db_row["verdict"],
            "expected_reason": expected["reason_code"],
            "persisted_reason": db_row["reason_code"],
            "expected_current_owner": expected["current_owner"],
            "persisted_current_owner": db_row["current_owner"],
            "expected_current_token": expected["current_token"],
            "persisted_current_token": db_row["current_token"],
            "source": source, "match": match,
        })
        if not match:
            _add_finding(
                findings, event.site_id, "adjudication", event.seq, source,
                "ERROR",
                f"请求 #{event.seq} 核对偏差（来源={source}）："
                f"独立核算 {expected['verdict']}/{expected['reason_code']}"
                f"(当前令牌 {expected['current_token']})，"
                f"持久化 {db_row['verdict']}/{db_row['reason_code']}"
                f"(当前令牌 {db_row['current_token']})",
                f"{expected['verdict']}:{expected['reason_code']}@{expected['current_token']}",
                f"{db_row['verdict']}:{db_row['reason_code']}@{db_row['current_token']}",
            )

    # 3) 归属版本比对（版本化，防止旧归属被覆盖后误读）。
    versions_match = True
    for site_id in bundle.site_ids():
        expected_versions = expected_sites[site_id]["versions"]
        db_versions = storage.ownership_versions(site_id)
        if len(expected_versions) != len(db_versions):
            versions_match = False
            _add_finding(findings, site_id, "ownership_version", site_id,
                         "TOKEN_ISSUANCE", "ERROR",
                         f"归属版本数不一致：核算 {len(expected_versions)} vs "
                         f"持久化 {len(db_versions)}")
        for expected_version, db_version in zip(expected_versions, db_versions):
            fields = [
                ("version", "version"), ("terminal_id", "terminal_id"),
                ("token", "token"), ("granted_at", "granted_at"),
                ("expires_at", "expires_at"),
                ("superseded_at", "superseded_at"),
                ("handover_from", "handover_from"),
                ("handover_reason", "handover_reason"),
            ]
            for expected_key, db_column in fields:
                if expected_version[expected_key] != db_version[db_column]:
                    versions_match = False
                    _add_finding(
                        findings, site_id, "ownership_version",
                        f"v{expected_version['version']}", "TOKEN_ISSUANCE",
                        "ERROR",
                        f"归属版本 v{expected_version['version']} 字段 "
                        f"{expected_key} 不一致：期望 "
                        f"{expected_version[expected_key]!r}，持久化 "
                        f"{db_version[db_column]!r}",
                    )

    # 4) 移交记录比对。
    handovers_match = True
    for site_id in bundle.site_ids():
        expected_handovers = expected_sites[site_id]["handovers"]
        db_handovers = storage.handovers(site_id)
        if len(expected_handovers) != len(db_handovers):
            handovers_match = False
            _add_finding(findings, site_id, "handover", site_id,
                         "TOKEN_ISSUANCE", "ERROR",
                         f"移交记录数不一致：核算 {len(expected_handovers)} vs "
                         f"持久化 {len(db_handovers)}")
        for expected_h, db_h in zip(expected_handovers, db_handovers):
            for key in ("version", "time", "from_terminal", "from_token",
                        "to_terminal", "to_token", "barrier_token",
                        "max_issued_before", "reason"):
                if expected_h[key] != db_h[key]:
                    handovers_match = False
                    _add_finding(
                        findings, site_id, "handover",
                        f"v{expected_h['version']}", "TOKEN_ISSUANCE", "ERROR",
                        f"移交 v{expected_h['version']} 字段 {key} 不一致："
                        f"期望 {expected_h[key]!r}，持久化 {db_h[key]!r}",
                    )

    # 5) 车辆数历史与最终站点车辆数比对。
    counts_match = True
    db_history = {
        row["request_seq"]: row
        for row in storage.query("SELECT * FROM vehicle_state_history")
    }
    for event in bundle.events:
        if event.etype != EventType.VEHICLE_WRITE:
            continue
        expected_after = expected_sites[event.site_id]["counts_by_seq"][event.seq]
        db_row = db_history.get(event.seq)
        if db_row is None or db_row["count_after"] != expected_after:
            counts_match = False
            _add_finding(
                findings, event.site_id, "vehicle_count", event.seq,
                "FENCE_ADJUDICATION", "ERROR",
                f"车辆数核算不一致：请求 #{event.seq} 后期望 {expected_after}，"
                f"持久化 {None if db_row is None else db_row['count_after']}",
                expected_after,
                None if db_row is None else db_row["count_after"],
            )
    db_states = {
        row["site_id"]: row["bike_count"]
        for row in storage.query("SELECT site_id, bike_count FROM vehicle_state")
    }
    for site_id in bundle.site_ids():
        expected_final = expected_sites[site_id]["count"]
        if db_states.get(site_id) != expected_final:
            counts_match = False
            _add_finding(findings, site_id, "vehicle_state", site_id,
                         "FENCE_ADJUDICATION", "ERROR",
                         f"站点最终车辆数不一致：期望 {expected_final}，"
                         f"持久化 {db_states.get(site_id)}",
                         expected_final, db_states.get(site_id))

    # 6) 令牌单调性核对（以独立真值为准，并复核持久化序列）。
    monotonicity_pass = True
    for site_id in bundle.site_ids():
        rows = expected_sites[site_id]["ledger"]
        issuance = [r for r in rows if r["kind"] in ("GRANT", "RENEW")]
        tokens = [r["token"] for r in issuance]
        strict_increase = all(left < right for left, right in zip(tokens, tokens[1:]))
        barrier_checks = []
        prior_max = 0
        for row in rows:
            if row["kind"] in ("GRANT", "RENEW"):
                prior_max = max(prior_max, row["token"])
            elif row["kind"] == "BARRIER":
                barrier_ok = row["token"] == prior_max + 1
                barrier_checks.append({
                    "barrier_token": row["token"],
                    "prior_max_issued": prior_max,
                    "equals_max_plus_one": barrier_ok,
                })
                if not barrier_ok:
                    monotonicity_pass = False
        persisted_tokens = [
            row["token"]
            for row in storage.query(
                "SELECT token FROM token_ledger WHERE site_id=? "
                "AND kind IN ('GRANT', 'RENEW') ORDER BY id",
                (site_id,),
            )
        ]
        persisted_strict = all(
            left < right for left, right in zip(persisted_tokens, persisted_tokens[1:])
        )
        site_pass = strict_increase and persisted_strict and all(
            check["equals_max_plus_one"] for check in barrier_checks
        )
        monotonicity_pass = monotonicity_pass and site_pass
        site_monotonicity.append({
            "site_id": site_id,
            "issue_tokens": tokens,
            "strict_increase": strict_increase,
            "persisted_tokens": persisted_tokens,
            "persisted_strict_increase": persisted_strict,
            "barrier_checks": barrier_checks,
            "pass": site_pass,
        })
        if not site_pass:
            _add_finding(findings, site_id, "monotonicity", site_id,
                         "TOKEN_ISSUANCE", "ERROR",
                         "令牌单调性核对未通过：发放序列或 BARRIER 提升不变量被破坏")

    chain_map: dict[str, list[int]] = {}
    chain_sites: dict[str, str] = {}
    for site_id in bundle.site_ids():
        for row in expected_sites[site_id]["ledger"]:
            if row["kind"] in ("GRANT", "RENEW") and row["holder_terminal"]:
                chain_map.setdefault(row["holder_terminal"], []).append(row["token"])
                chain_sites[row["holder_terminal"]] = site_id
    for terminal_id, tokens in sorted(chain_map.items()):
        strict = all(left < right for left, right in zip(tokens, tokens[1:]))
        terminal_chains.append({
            "site_id": chain_sites[terminal_id],
            "terminal_id": terminal_id,
            "token_sequence": tokens,
            "strict_increase": strict,
        })
        if not strict:
            monotonicity_pass = False
            _add_finding(findings, chain_sites[terminal_id],
                         "terminal_token_chain", terminal_id,
                         "TOKEN_ISSUANCE", "ERROR",
                         f"终端 {terminal_id} 持有的令牌序列非严格递增：{tokens}")

    # 7) 栅栏边界规则独立复核：ALLOW 当且仅当携带令牌 >= 当前令牌（有主时）。
    boundary_violations = 0
    for check in request_checks:
        if check["source"] != "OK":
            continue
        carried = check["carried_token"]
        current = check["expected_current_token"]
        expected_verdict = check["expected_verdict"]
        if current is None:
            rule_ok = expected_verdict == Verdict.REJECT
        else:
            rule_ok = (expected_verdict == Verdict.ALLOW) == (carried >= current)
        if not rule_ok:
            boundary_violations += 1
            monotonicity_pass = False
            _add_finding(findings, check["site_id"], "fence_boundary",
                         check["request_seq"], "FENCE_ADJUDICATION", "ERROR",
                         f"请求 #{check['request_seq']} 违反栅栏比较规则")

    ok = not findings and monotonicity_pass
    summary = {
        "audit_status": "PASS" if ok else "FAIL",
        "seed": str(bundle.seed),
        "requests_checked": str(requests_checked),
        "ledger_rows_expected": str(
            sum(len(st["ledger"]) for st in expected_sites.values())),
        "ledger_match": str(ledger_match),
        "adjudication_requests_checked": str(requests_checked),
        "token_issuance_deviations": str(token_deviations + sum(
            1 for f in findings if f["source"] == "TOKEN_ISSUANCE"
            and f["scope"] in ("token_ledger", "ownership_version", "handover",
                               "monotonicity", "terminal_token_chain"))),
        "fence_adjudication_deviations": str(fence_deviations + boundary_violations),
        "versions_match": str(versions_match),
        "handovers_match": str(handovers_match),
        "counts_match": str(counts_match),
        "monotonicity_pass": str(monotonicity_pass),
        "finding_count": str(len(findings)),
    }
    return AuditReport(
        ok=ok,
        findings=findings,
        request_checks=request_checks,
        site_monotonicity=site_monotonicity,
        terminal_chains=terminal_chains,
        ledger_checks=ledger_checks,
        summary=summary,
    )
