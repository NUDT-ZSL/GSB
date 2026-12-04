"""裁决内核：按逻辑时刻推进，串起解析、证书路由、连接池与瞬断转投。

同一逻辑时刻 ``t`` 内的微步顺序（内核与独立比对工具共同遵守的规范）：

1. ``complete``：到点的上行写入完成事件，按 ``assign_seq`` 升序逐条释放并发占用，
   每次释放后立即对该后端做 FIFO 队列接纳；
2. ``idle_close``：到达空闲超时边界的连接，按连接创建序号升序关闭并归还容量，
   每次关闭后立即接纳队列；边界时刻的关闭先于该时刻的到达请求，因此被关闭连接
   不会被同一时刻的请求复用（该请求只能用释放出的容量新建）；
3. ``outage_start``：瞬断开始，清扫该后端“已建立且尚未完成上行写入”的请求，
   按 ``(conn_id, attempt_no)`` 排序后做确定性加权转投，并改派其等待队列；
4. ``outage_end``：瞬断结束，恢复健康；
5. ``arrival``：该时刻的终端连接事件按 ``conn_id`` 升序处理，解析与路由结果
   已在前置 pass 中确定，此处只做池裁决（主后端恰在瞬断中时走到达即转投）。

复用选择策略固定为 ``least_active_then_oldest``：在所有 ``active < max_per_conn``
的已建连接中，选当前并发最小者，并列取创建序号最小者；无可用连接且未达
``max_connections`` 时新建，否则入 FIFO 等待队列。
"""

from __future__ import annotations

import hashlib
import heapq
from typing import Any

from .tls_codec import FAILURE_CATEGORY_ZH, parse_client_hello_hex
from .serialize import sha256_bytes

RANK_COMPLETE = 0
RANK_IDLE_CLOSE = 1
RANK_OUTAGE_START = 2
RANK_OUTAGE_END = 3
RANK_ARRIVAL = 4

REJECT_SNI_UNREGISTERED = "SNI_NOT_REGISTERED"
REJECT_CERT_NO_USABLE = "CERT_NO_USABLE"


def attempt_uid(conn_id: int, attempt_no: int) -> str:
    return f"C{conn_id:05d}#a{attempt_no}"


def deterministic_weighted_pick(
    seed_str: str,
    selection_key: str,
    candidate_ids: list[str],
    weights_by_backend: dict[str, int],
) -> tuple[str | None, int | None, dict[str, Any] | None]:
    """sha256 定点加权抽样：同一 key 永远得到同一目标，且可被独立实现复算。"""
    if not candidate_ids:
        return None, None, None
    weights = [(backend_id, int(weights_by_backend.get(backend_id, 0))) for backend_id in candidate_ids]
    total = sum(weight for _, weight in weights)
    if total <= 0:
        return candidate_ids[0], 0, {"draw_int": 0, "weight_total": 0, "weights": weights}
    digest = hashlib.sha256(f"{seed_str}\x1f{selection_key}".encode("utf-8")).digest()
    draw_int = int.from_bytes(digest[:8], "big")
    position = (draw_int * total) >> 64
    cumulative = 0
    for backend_id, weight in weights:
        cumulative += weight
        if position < cumulative:
            return (
                backend_id,
                position,
                {"draw_int": draw_int, "weight_total": total, "weights": weights},
            )
    return weights[-1][0], position, {"draw_int": draw_int, "weight_total": total, "weights": weights}


def build_parse_records(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 (arrival_t, conn_id) 升序逐条解析 ClientHello。"""
    ordered = sorted(events, key=lambda event: (event["arrival_t"], event["conn_id"]))
    records: list[dict[str, Any]] = []
    for event in ordered:
        parsed = parse_client_hello_hex(event["clienthello_hex"])
        raw_bytes = bytes.fromhex(event["clienthello_hex"].strip())
        records.append(
            {
                "conn_id": event["conn_id"],
                "conn_ref": f"C-{event['conn_id']:05d}",
                "arrival_t": event["arrival_t"],
                "raw_sha256": sha256_bytes(raw_bytes),
                "raw_hex_length": len(raw_bytes),
                "status": "ok" if parsed["ok"] else "failed",
                "failure_code": parsed["failure_code"],
                "failure_category_zh": FAILURE_CATEGORY_ZH.get(parsed["failure_code"], "未知畸形"),
                "error_offset": parsed["error_offset"],
                "failure_detail": parsed["failure_reason"],
                "sni": parsed["sni"],
                "sni_name_offset": parsed.get("sni_name_offset"),
                "alpn": parsed["alpn"],
                "protocol_version": parsed["protocol_version"],
                "protocol_version_code": parsed["protocol_version_code"],
                "legacy_version_hex": parsed["legacy_version_hex"],
                "supported_versions": parsed["supported_versions"],
                "extensions_seen": parsed["extensions_seen"],
            }
        )
    return records


def _cert_is_usable(cert: dict[str, Any], t: int) -> bool:
    return bool(cert.get("enabled")) and int(cert["not_before_t"]) <= t < int(cert["not_after_t"])


def build_route_records(
    parse_records: list[dict[str, Any]], mapping: dict[str, Any]
) -> list[dict[str, Any]]:
    """依据映射表与逻辑时刻选择唯一证书条目并裁决后端。"""
    service_index = {service["service"].lower(): service for service in mapping["services"]}
    records: list[dict[str, Any]] = []
    for parsed in parse_records:
        base = {
            "conn_id": parsed["conn_id"],
            "conn_ref": parsed["conn_ref"],
            "arrival_t": parsed["arrival_t"],
            "sni": parsed["sni"],
            "sni_normalized": parsed["sni"].lower() if parsed["sni"] else None,
        }
        if parsed["status"] != "ok":
            records.append(
                {
                    **base,
                    "decision": "not_routed",
                    "rejection_code": None,
                    "rejection_category_zh": "解析失败，不进入路由",
                    "basis": f"ClientHello 解析失败：{parsed['failure_code']} @offset={parsed['error_offset']}",
                    "service": None,
                    "backend_id": None,
                    "cert_id": None,
                    "cert_fingerprint": None,
                    "issuer_batch": None,
                    "cert_valid_window": None,
                    "candidate_count": 0,
                }
            )
            continue

        normalized = parsed["sni"].lower()
        service_entry = service_index.get(normalized)
        if service_entry is None:
            records.append(
                {
                    **base,
                    "decision": "rejected",
                    "rejection_code": REJECT_SNI_UNREGISTERED,
                    "rejection_category_zh": "服务名完全未登记",
                    "basis": f"SNI={parsed['sni']!r} 在服务名→证书/后端映射表中没有任何登记项",
                    "service": parsed["sni"],
                    "backend_id": None,
                    "cert_id": None,
                    "cert_fingerprint": None,
                    "issuer_batch": None,
                    "cert_valid_window": None,
                    "candidate_count": 0,
                }
            )
            continue

        t = parsed["arrival_t"]
        candidates = [cert for cert in service_entry["certificates"] if _cert_is_usable(cert, t)]
        if not candidates:
            cert_state = [
                {
                    "cert_id": cert["cert_id"],
                    "batch": cert["issuer_batch"],
                    "enabled": bool(cert["enabled"]),
                    "window": [int(cert["not_before_t"]), int(cert["not_after_t"])],
                    "usable_at_t": _cert_is_usable(cert, t),
                }
                for cert in service_entry["certificates"]
            ]
            records.append(
                {
                    **base,
                    "decision": "rejected",
                    "rejection_code": REJECT_CERT_NO_USABLE,
                    "rejection_category_zh": "服务已登记但无可用证书条目",
                    "basis": (
                        f"服务 {normalized} 映射到 {service_entry['backend_id']}，"
                        f"但时刻 t={t} 没有同时满足 enabled=true 且 "
                        f"not_before_t<=t<not_after_t 的证书；证书条目状态={cert_state}"
                    ),
                    "service": normalized,
                    "backend_id": service_entry["backend_id"],
                    "cert_id": None,
                    "cert_fingerprint": None,
                    "issuer_batch": None,
                    "cert_valid_window": None,
                    "candidate_count": 0,
                    "certificate_states": cert_state,
                }
            )
            continue

        selected = sorted(
            candidates,
            key=lambda cert: (int(cert["not_before_t"]), cert["fingerprint"]),
            reverse=True,
        )[0]
        records.append(
            {
                **base,
                "decision": "routed",
                "rejection_code": None,
                "rejection_category_zh": None,
                "basis": (
                    f"时刻 t={t} 命中 {len(candidates)} 张可用证书，"
                    f"按最新 not_before_t/指纹唯一选中 {selected['cert_id']}"
                ),
                "service": normalized,
                "backend_id": service_entry["backend_id"],
                "cert_id": selected["cert_id"],
                "cert_fingerprint": selected["fingerprint"],
                "issuer_batch": selected["issuer_batch"],
                "cert_valid_window": [
                    int(selected["not_before_t"]),
                    int(selected["not_after_t"]),
                ],
                "candidate_count": len(candidates),
            }
        )
    return records


class Adjudicator:
    def __init__(
        self,
        events: list[dict[str, Any]],
        mapping: dict[str, Any],
        health: dict[str, Any],
        params: dict[str, int],
        seed: str | int,
        parse_records: list[dict[str, Any]] | None = None,
        route_records: list[dict[str, Any]] | None = None,
    ):
        self.seed_str = str(seed)
        self.events = sorted(events, key=lambda event: (event["arrival_t"], event["conn_id"]))
        self.events_by_id = {event["conn_id"]: event for event in self.events}
        self.mapping = mapping
        self.health = health
        self.M = int(params["max_connections"])
        self.C = int(params["max_per_connection"])
        self.T = int(params["idle_timeout_ms"])
        if self.M < 1 or self.C < 1 or self.T < 0:
            raise ValueError("连接池参数非法：max_connections>=1, max_per_connection>=1, idle_timeout_ms>=0")

        self.parse_records = parse_records or build_parse_records(events)
        self.route_records = route_records or build_route_records(self.parse_records, mapping)
        self.routes_by_conn = {row["conn_id"]: row for row in self.route_records}
        self.outage_by_id = {outage["outage_id"]: outage for outage in health.get("outages", [])}

        self.bstate: dict[str, dict[str, Any]] = {}
        for backend in health["backends"]:
            bid = backend["backend_id"]
            self.bstate[bid] = {
                "spec": backend,
                "open": {},
                "all_conns": [],
                "queue": [],
                "next_ordinal": 0,
                "reuse_total": 0,
                "opens": 0,
                "idle_reclaims": 0,
                "outage_closes": 0,
                "cap_touches": 0,
                "max_queue_wait": 0,
                "peak_open": 0,
                "peak_concurrency": 0,
                "outage_refs": 0,
                "active_outage_ids": [],
            }

        self.heap: list[tuple[Any, ...]] = []
        self.ledger: list[dict[str, Any]] = []
        self.transfers: list[dict[str, Any]] = []
        self.transfer_by_id: dict[str, dict[str, Any]] = {}
        self.traces: dict[int, dict[str, Any]] = {}
        self.attempt_loc: dict[str, dict[str, str]] = {}
        self.attempt_att: dict[str, dict[str, Any]] = {}
        self.conn_backend: dict[str, str] = {}

        self.lseq = 0
        self.push_seq = 0
        self.assign_seq = 0
        self.queue_seq = 0
        self.xfer_seq = 0
        self.conn_global_seq = 0
        self.max_t = 0
        self.max_open_observed = 0
        self.max_concurrency_observed = 0

        for parse_row in self.parse_records:
            cid = parse_row["conn_id"]
            self.traces[cid] = {
                "conn_id": cid,
                "conn_ref": parse_row["conn_ref"],
                "arrival_t": parse_row["arrival_t"],
                "raw_sha256": parse_row["raw_sha256"],
                "parse": parse_row,
                "route": self.routes_by_conn.get(cid),
                "pool_path": [],
                "transfer_chain": [],
                "attempt_counter": 0,
                "final_status": None,
                "final_ownership": None,
            }

    # ------------------------------------------------------------------ utils

    def emit(self, kind: str, t: int, **fields: Any) -> dict[str, Any]:
        self.lseq += 1
        row: dict[str, Any] = {"lseq": self.lseq, "t": t, "kind": kind}
        row.update(fields)
        self.ledger.append(row)
        return row

    def schedule(self, t: int, rank: int, tie: int, kind: str, payload: Any) -> None:
        self.push_seq += 1
        heapq.heappush(self.heap, (t, rank, tie, self.push_seq, kind, payload))

    def snapshot(self, bs: dict[str, Any], t: int) -> dict[str, Any]:
        conns = list(bs["open"].values())
        total_concurrency = sum(len(conn["active"]) for conn in conns)
        return {
            "logical_t": t,
            "policy": "least_active_then_oldest",
            "max_connections": self.M,
            "max_per_connection": self.C,
            "idle_timeout_ms": self.T,
            "established_conns": len(conns),
            "idle_conns": sum(1 for conn in conns if not conn["active"]),
            "busy_conns": sum(1 for conn in conns if conn["active"]),
            "total_concurrency": total_concurrency,
            "queue_depth": len(bs["queue"]),
            "peak_established_conns_so_far": bs["peak_open"],
            "peak_total_concurrency_so_far": bs["peak_concurrency"],
        }

    def candidate_rows(self, bs: dict[str, Any], t: int) -> list[dict[str, Any]]:
        rows = []
        for conn in sorted(bs["open"].values(), key=lambda item: (item["ordinal"], item["global_seq"])):
            active = len(conn["active"])
            rows.append(
                {
                    "conn_uid": conn["uid"],
                    "conn_ordinal": conn["ordinal"],
                    "active": active,
                    "cap": self.C,
                    "eligible": active < self.C,
                    "idle_since_t": conn["idle_since"],
                    "idle_for_ms": (t - conn["idle_since"]) if conn["idle_since"] is not None else None,
                }
            )
        return rows

    def choose_candidate(self, bs: dict[str, Any]) -> dict[str, Any] | None:
        eligible = [conn for conn in bs["open"].values() if len(conn["active"]) < self.C]
        if not eligible:
            return None
        return sorted(eligible, key=lambda conn: (len(conn["active"]), conn["ordinal"]))[0]

    def create_conn(self, bs: dict[str, Any], t: int, cid: int, attempt_no: int) -> dict[str, Any]:
        bs["next_ordinal"] += 1
        ordinal = bs["next_ordinal"]
        self.conn_global_seq += 1
        bid = bs["spec"]["backend_id"]
        conn = {
            "uid": f"{bid}#conn-{ordinal:03d}",
            "ordinal": ordinal,
            "global_seq": self.conn_global_seq,
            "created_t": t,
            "created_by_conn_id": cid,
            "created_by_attempt": attempt_no,
            "closed": False,
            "closed_t": None,
            "close_reason": None,
            "active": {},
            "reuse_count": 0,
            "idle_since": None,
            "idle_deadline": None,
            "idle_periods": [],
        }
        bs["open"][conn["uid"]] = conn
        bs["all_conns"].append(conn)
        self.conn_backend[conn["uid"]] = bid
        bs["opens"] += 1
        bs["peak_open"] = max(bs["peak_open"], len(bs["open"]))
        self.max_open_observed = max(self.max_open_observed, len(bs["open"]))
        self.emit(
            "conn_open",
            t,
            backend_id=bid,
            conn_uid=conn["uid"],
            conn_ordinal=ordinal,
            created_t=t,
            created_by_conn_id=cid,
            created_by_attempt=attempt_no,
        )
        return conn

    def occupy(
        self,
        conn: dict[str, Any],
        bid: str,
        cid: int,
        attempt_no: int,
        hold_ms: int,
        t: int,
    ) -> str:
        self.assign_seq += 1
        uid = attempt_uid(cid, attempt_no)
        end_t = t + hold_ms
        conn["active"][uid] = {
            "conn_id": cid,
            "attempt_no": attempt_no,
            "assigned_t": t,
            "end_t": end_t,
            "assign_seq": self.assign_seq,
        }
        if conn.get("idle_since") is not None and conn["idle_periods"] and conn["idle_periods"][-1]["close_t"] is None:
            period = conn["idle_periods"][-1]
            period.update(close_t=t, idle_span_ms=t - conn["idle_since"], ended_by="reused")
        conn["idle_since"] = None
        conn["idle_deadline"] = None
        self.attempt_loc[uid] = {"backend_id": bid, "conn_uid": conn["uid"]}
        concurrency = len(conn["active"])
        bs = self.bstate[bid]
        bs["peak_concurrency"] = max(bs["peak_concurrency"], sum(len(item["active"]) for item in bs["open"].values()))
        self.max_concurrency_observed = max(
            self.max_concurrency_observed,
            max(len(item["active"]) for item in bs["open"].values()),
        )
        self.schedule(end_t, RANK_COMPLETE, self.assign_seq, "complete", uid)
        return uid

    # ------------------------------------------------------------- dispatch

    def _decision_row(
        self,
        *,
        t: int,
        attempt: dict[str, Any],
        snapshot: dict[str, Any],
        candidates: list[dict[str, Any]],
        enqueue_t: int | None,
        wait_ms: int | None,
    ) -> None:
        self.emit(
            "pool_decision",
            t,
            conn_id=attempt["conn_id"],
            attempt_no=attempt["attempt_no"],
            origin=attempt["origin"],
            transfer_id=attempt.get("transfer_id"),
            requested_backend=attempt["requested_backend"],
            backend_id=attempt["backend_id"],
            action=attempt["final_action"],
            conn_uid=attempt.get("conn_uid"),
            conn_ordinal=attempt.get("conn_ordinal"),
            reuse_count_after=attempt.get("reuse_count_after"),
            concurrency_before=attempt.get("concurrency_before"),
            concurrency_after=attempt.get("concurrency_after"),
            enqueue_t=enqueue_t,
            wait_ms=wait_ms,
            assign_seq=self.assign_seq,
            policy="least_active_then_oldest",
            snapshot_before=snapshot,
            candidates=candidates,
        )

    def dispatch(
        self,
        *,
        conn_id: int,
        attempt_no: int,
        hold_ms: int,
        t: int,
        backend_id: str,
        requested_backend: str,
        origin: str,
        transfer_id: str | None = None,
    ) -> dict[str, Any]:
        bs = self.bstate[backend_id]
        snapshot = self.snapshot(bs, t)
        candidates = self.candidate_rows(bs, t)
        chosen = self.choose_candidate(bs)
        trace = self.traces[conn_id]
        attempt: dict[str, Any] = {
            "conn_id": conn_id,
            "attempt_no": attempt_no,
            "origin": origin,
            "transfer_id": transfer_id,
            "requested_backend": requested_backend,
            "backend_id": backend_id,
            "dispatch_t": t,
            "enqueue_t": None,
            "admit_t": None,
            "wait_ms": 0,
            "hold_ms": hold_ms,
            "final_action": None,
            "conn_uid": None,
            "conn_ordinal": None,
            "conn_created_t": None,
            "reuse_count_after": None,
            "concurrency_before": None,
            "concurrency_after": None,
            "completed_t": None,
            "detached_t": None,
            "snapshot_before": snapshot,
            "candidates": candidates,
            "chosen_policy": "least_active_then_oldest",
        }

        if chosen is not None:
            concurrency_before = len(chosen["active"])
            uid = self.occupy(chosen, backend_id, conn_id, attempt_no, hold_ms, t)
            chosen["reuse_count"] += 1
            bs["reuse_total"] += 1
            attempt["final_action"] = "reuse"
            attempt.update(
                admit_t=t,
                wait_ms=0,
                conn_uid=chosen["uid"],
                conn_ordinal=chosen["ordinal"],
                conn_created_t=chosen["created_t"],
                reuse_count_after=chosen["reuse_count"],
                concurrency_before=concurrency_before,
                concurrency_after=len(chosen["active"]),
            )
            self.attempt_att[uid] = attempt
            self._decision_row(t=t, attempt=attempt, snapshot=snapshot, candidates=candidates,
                               enqueue_t=None, wait_ms=0)
        elif len(bs["open"]) < self.M:
            conn = self.create_conn(bs, t, conn_id, attempt_no)
            uid = self.occupy(conn, backend_id, conn_id, attempt_no, hold_ms, t)
            attempt["final_action"] = "create"
            attempt.update(
                admit_t=t,
                wait_ms=0,
                conn_uid=conn["uid"],
                conn_ordinal=conn["ordinal"],
                conn_created_t=conn["created_t"],
                reuse_count_after=0,
                concurrency_before=0,
                concurrency_after=len(conn["active"]),
            )
            self.attempt_att[uid] = attempt
            self._decision_row(t=t, attempt=attempt, snapshot=snapshot, candidates=candidates,
                               enqueue_t=None, wait_ms=0)
        else:
            self.queue_seq += 1
            item = {
                "conn_id": conn_id,
                "attempt_no": attempt_no,
                "hold_ms": hold_ms,
                "enqueue_t": t,
                "enqueue_seq": self.queue_seq,
                "origin": origin,
                "transfer_id": transfer_id,
                "requested_backend": requested_backend,
                "att": attempt,
            }
            bs["queue"].append(item)
            bs["cap_touches"] += 1
            attempt["final_action"] = "queued"
            attempt["enqueue_t"] = t
            attempt["queue_depth_after_enqueue"] = len(bs["queue"])
            self.emit(
                "request_enqueue",
                t,
                conn_id=conn_id,
                attempt_no=attempt_no,
                origin=origin,
                transfer_id=transfer_id,
                requested_backend=requested_backend,
                backend_id=backend_id,
                enqueue_seq=self.queue_seq,
                queue_depth=len(bs["queue"]),
                snapshot_before=snapshot,
                candidates=candidates,
            )

        trace["pool_path"].append(attempt)
        return attempt

    def drain(self, backend_id: str, t: int) -> None:
        bs = self.bstate[backend_id]
        while bs["queue"]:
            item = bs["queue"][0]
            snapshot = self.snapshot(bs, t)
            candidates = self.candidate_rows(bs, t)
            chosen = self.choose_candidate(bs)
            if chosen is None and len(bs["open"]) >= self.M:
                break

            bs["queue"].pop(0)
            wait_ms = t - item["enqueue_t"]
            attempt = item["att"]

            if chosen is not None:
                concurrency_before = len(chosen["active"])
                uid = self.occupy(chosen, backend_id, item["conn_id"], item["attempt_no"], item["hold_ms"], t)
                chosen["reuse_count"] += 1
                bs["reuse_total"] += 1
                action = "reuse"
                conn = chosen
                reuse_after = chosen["reuse_count"]
                concurrency_after = len(chosen["active"])
            else:
                conn = self.create_conn(bs, t, item["conn_id"], item["attempt_no"])
                uid = self.occupy(conn, backend_id, item["conn_id"], item["attempt_no"], item["hold_ms"], t)
                action = "create"
                reuse_after = 0
                concurrency_before = 0
                concurrency_after = len(conn["active"])

            attempt.update(
                final_action=action,
                backend_id=backend_id,
                admit_t=t,
                wait_ms=wait_ms,
                conn_uid=conn["uid"],
                conn_ordinal=conn["ordinal"],
                conn_created_t=conn["created_t"],
                reuse_count_after=reuse_after,
                concurrency_before=concurrency_before,
                concurrency_after=concurrency_after,
            )
            attempt["admission_snapshot"] = snapshot
            attempt["admission_candidates"] = candidates
            self.attempt_att[uid] = attempt
            bs["max_queue_wait"] = max(bs["max_queue_wait"], wait_ms)
            self._decision_row(
                t=t,
                attempt=attempt,
                snapshot=snapshot,
                candidates=candidates,
                enqueue_t=item["enqueue_t"],
                wait_ms=wait_ms,
            )

            if item.get("transfer_id"):
                transfer = self.transfer_by_id[item["transfer_id"]]
                transfer["admit_t"] = t
                transfer["xfer_wait_ms"] = wait_ms
                transfer["target_conn_uid"] = conn["uid"]
                transfer["pool_action"] = action

    def drain_all(self, t: int) -> None:
        for backend in self.health["backends"]:
            self.drain(backend["backend_id"], t)

    # ------------------------------------------------------------ lifecycle

    def on_complete(self, uid: str, t: int) -> None:
        location = self.attempt_loc.get(uid)
        if location is None:
            return
        bs = self.bstate[location["backend_id"]]
        conn = bs["open"].get(location["conn_uid"])
        if conn is None or uid not in conn["active"]:
            return
        entry = conn["active"].pop(uid)
        attempt = self.attempt_att.get(uid)
        if attempt is not None:
            attempt["completed_t"] = t
        self.emit(
            "request_complete",
            t,
            conn_id=entry["conn_id"],
            attempt_no=entry["attempt_no"],
            backend_id=location["backend_id"],
            conn_uid=conn["uid"],
            conn_ordinal=conn["ordinal"],
            assigned_t=entry["assigned_t"],
            end_t=entry["end_t"],
        )
        if not conn["active"]:
            conn["idle_since"] = t
            conn["idle_deadline"] = t + self.T
            conn["idle_periods"].append(
                {"idle_start_t": t, "close_t": None, "idle_span_ms": None, "ended_by": None}
            )
            self.schedule(t + self.T, RANK_IDLE_CLOSE, conn["global_seq"], "idle_close",
                          {"conn_uid": conn["uid"], "deadline": t + self.T})
        self.drain(location["backend_id"], t)

    def close_connection(self, bs: dict[str, Any], conn: dict[str, Any], t: int, reason: str) -> None:
        bid = bs["spec"]["backend_id"]
        period = None
        if conn["idle_periods"] and conn["idle_periods"][-1]["close_t"] is None:
            period = conn["idle_periods"][-1]
        idle_start = conn["idle_since"]
        idle_span = None
        if period is not None and idle_start is not None:
            idle_span = t - idle_start
            period.update(close_t=t, idle_span_ms=idle_span, ended_by=reason)
        conn["closed"] = True
        conn["closed_t"] = t
        conn["close_reason"] = reason
        bs["open"].pop(conn["uid"], None)
        if reason == "idle_timeout":
            bs["idle_reclaims"] += 1
        elif reason == "backend_outage":
            bs["outage_closes"] += 1
        self.emit(
            "conn_closed",
            t,
            backend_id=bid,
            conn_uid=conn["uid"],
            conn_ordinal=conn["ordinal"],
            created_t=conn["created_t"],
            closed_t=t,
            close_reason=reason,
            idle_start_t=idle_start,
            idle_end_t=t if idle_start is not None else None,
            idle_span_ms=idle_span,
            capacity_released=1,
            open_after=len(bs["open"]),
        )

    def on_idle_close(self, payload: dict[str, Any], t: int) -> None:
        conn_uid = payload["conn_uid"]
        bid = self.conn_backend.get(conn_uid)
        if bid is None:
            return
        bs = self.bstate[bid]
        conn = bs["open"].get(conn_uid)
        if conn is None or conn.get("closed"):
            return
        if conn["idle_deadline"] != t or conn["active"]:
            return
        self.close_connection(bs, conn, t, "idle_timeout")
        self.drain(bid, t)

    # ------------------------------------------------------------- failover

    def transfer_request(
        self,
        *,
        conn_id: int,
        from_backend: str,
        from_conn_uid: str | None,
        t: int,
        outage: dict[str, Any] | None,
        trigger: str,
        reason_code: str,
        reason_text: str,
        hold_ms: int,
        current_attempt_no: int,
    ) -> dict[str, Any]:
        self.xfer_seq += 1
        transfer_id = f"XFER-{self.xfer_seq:04d}"
        candidate_ids = [
            backend["backend_id"]
            for backend in self.health["backends"]
            if backend["backend_id"] != from_backend
            and self.bstate[backend["backend_id"]]["outage_refs"] == 0
        ]
        weights = {backend["backend_id"]: int(backend["weight"]) for backend in self.health["backends"]}
        outage_key = outage["outage_id"] if outage is not None else "arrival"
        selection_key = f"{outage_key}|{conn_id}|{current_attempt_no}|{trigger}"
        target, position, draw_info = deterministic_weighted_pick(
            self.seed_str, selection_key, candidate_ids, weights
        )
        transfer: dict[str, Any] = {
            "transfer_id": transfer_id,
            "t": t,
            "conn_id": conn_id,
            "conn_ref": f"C-{conn_id:05d}",
            "trigger": trigger,
            "outage_id": outage["outage_id"] if outage is not None else None,
            "source_backend": from_backend,
            "source_conn_uid": from_conn_uid,
            "reason_code": reason_code,
            "reason": reason_text,
            "healthy_candidates": candidate_ids,
            "weighted_choice": target,
            "pick_position": position,
            "pick_detail": draw_info,
            "status": "redirected" if target is not None else "unreachable",
            "target_backend": target,
            "new_attempt_no": None,
            "admit_t": None,
            "xfer_wait_ms": None,
            "target_conn_uid": None,
            "pool_action": None,
        }
        self.transfers.append(transfer)
        self.transfer_by_id[transfer_id] = transfer
        self.emit(
            "transfer",
            t,
            transfer_id=transfer_id,
            conn_id=conn_id,
            trigger=trigger,
            outage_id=transfer["outage_id"],
            source_backend=from_backend,
            source_conn_uid=from_conn_uid,
            reason_code=reason_code,
            status=transfer["status"],
            target_backend=target,
            pick_position=position,
            healthy_candidates=candidate_ids,
        )

        trace = self.traces[conn_id]
        trace["transfer_chain"].append(transfer)

        if target is None:
            trace["final_status"] = "unreachable"
            trace["final_ownership"] = {
                "status": "unreachable",
                "reason_code": reason_code,
                "at_t": t,
                "source_backend": from_backend,
                "transfer_id": transfer_id,
            }
            return transfer

        new_attempt_no = trace["attempt_counter"] + 1
        trace["attempt_counter"] = new_attempt_no
        transfer["new_attempt_no"] = new_attempt_no
        attempt = self.dispatch(
            conn_id=conn_id,
            attempt_no=new_attempt_no,
            hold_ms=hold_ms,
            t=t,
            backend_id=target,
            requested_backend=from_backend,
            origin="transfer",
            transfer_id=transfer_id,
        )
        if attempt["final_action"] in ("reuse", "create"):
            transfer["admit_t"] = attempt["admit_t"]
            transfer["xfer_wait_ms"] = attempt["wait_ms"]
            transfer["target_conn_uid"] = attempt["conn_uid"]
            transfer["pool_action"] = attempt["final_action"]
        return transfer

    def on_outage_start(self, outage: dict[str, Any], t: int) -> None:
        bid = outage["backend_id"]
        bs = self.bstate[bid]
        bs["outage_refs"] += 1
        bs["active_outage_ids"].append(outage["outage_id"])
        self.emit(
            "outage_mark",
            t,
            outage_id=outage["outage_id"],
            backend_id=bid,
            phase="start",
            start_t=outage["start_t"],
            end_t=outage["end_t"],
            cause=outage["cause"],
        )

        affected: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
        for conn in sorted(bs["open"].values(), key=lambda item: item["ordinal"]):
            for uid, entry in list(conn["active"].items()):
                affected.append((conn, uid, entry))
        affected.sort(key=lambda item: (item[2]["conn_id"], item[2]["attempt_no"]))

        for conn, uid, entry in affected:
            cid = entry["conn_id"]
            current_attempt_no = entry["attempt_no"]
            conn["active"].pop(uid, None)
            old_attempt = self.attempt_att.get(uid)
            if old_attempt is not None:
                old_attempt["detached_t"] = t
                old_attempt["final_action"] = "transferred_out"
            self.transfer_request(
                conn_id=cid,
                from_backend=bid,
                from_conn_uid=conn["uid"],
                t=t,
                outage=outage,
                trigger="outage_sweep",
                reason_code="BACKEND_OUTAGE_FLAP",
                reason_text=(
                    f"后端 {bid} 发生瞬断（{outage['cause']}，窗口 "
                    f"[{outage['start_t']},{outage['end_t']})）；连接 {conn['uid']} "
                    f"上连接 C-{cid:05d} 的上行写入尚未完成，按健康后端权重转投"
                ),
                hold_ms=self.events_by_id[cid]["upstream_hold_ms"],
                current_attempt_no=current_attempt_no,
            )

        queued_items = list(bs["queue"])
        bs["queue"].clear()
        for item in queued_items:
            item["att"]["final_action"] = "queued_aborted"
            item["att"]["aborted_t"] = t
            self.transfer_request(
                conn_id=item["conn_id"],
                from_backend=bid,
                from_conn_uid=None,
                t=t,
                outage=outage,
                trigger="outage_queue_redirect",
                reason_code="BACKEND_OUTAGE_QUEUE_REDIRECT",
                reason_text=(
                    f"后端 {bid} 瞬断时该请求仍在等待队列中（入队于 "
                    f"t={item['enqueue_t']}），一并按权重转投健康后端"
                ),
                hold_ms=item["hold_ms"],
                current_attempt_no=item["attempt_no"],
            )

        for conn in sorted(list(bs["open"].values()), key=lambda item: item["ordinal"]):
            self.close_connection(bs, conn, t, "backend_outage")

        self.drain_all(t)

    def on_outage_end(self, outage: dict[str, Any], t: int) -> None:
        bid = outage["backend_id"]
        bs = self.bstate[bid]
        bs["outage_refs"] = max(0, bs["outage_refs"] - 1)
        if outage["outage_id"] in bs["active_outage_ids"]:
            bs["active_outage_ids"].remove(outage["outage_id"])
        if bs["outage_refs"] == 0:
            bs["down"] = False
        self.emit(
            "outage_mark",
            t,
            outage_id=outage["outage_id"],
            backend_id=bid,
            phase="end",
            start_t=outage["start_t"],
            end_t=outage["end_t"],
            cause=outage["cause"],
        )

    def on_arrival(self, event: dict[str, Any], t: int) -> None:
        cid = event["conn_id"]
        route = self.routes_by_conn[cid]
        trace = self.traces[cid]
        if route["decision"] == "rejected":
            trace["final_status"] = f"rejected:{route['rejection_code']}"
            trace["final_ownership"] = {
                "status": "rejected",
                "rejection_code": route["rejection_code"],
                "basis": route["basis"],
                "at_t": t,
            }
            return
        if route["decision"] == "not_routed":
            trace["final_status"] = "parse_failed"
            trace["final_ownership"] = {"status": "parse_failed", "at_t": t}
            return

        bid = route["backend_id"]
        bs = self.bstate[bid]
        if bs["outage_refs"] > 0:
            active_outage_id = bs["active_outage_ids"][0]
            outage = self.outage_by_id.get(active_outage_id)
            self.transfer_request(
                conn_id=cid,
                from_backend=bid,
                from_conn_uid=None,
                t=t,
                outage=outage,
                trigger="arrival_outage",
                reason_code="PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL",
                reason_text=(
                    f"连接 C-{cid:05d} 到达时刻 t={t}，其映射主后端 {bid} "
                    f"正处于瞬断 {active_outage_id}，直接按权重转投健康后端"
                ),
                hold_ms=event["upstream_hold_ms"],
                current_attempt_no=0,
            )
            return

        trace["attempt_counter"] += 1
        initial_attempt_no = trace["attempt_counter"]
        self.dispatch(
            conn_id=cid,
            attempt_no=initial_attempt_no,
            hold_ms=event["upstream_hold_ms"],
            t=t,
            backend_id=bid,
            requested_backend=bid,
            origin="initial",
        )

    # ------------------------------------------------------------------ run

    def run(self) -> dict[str, Any]:
        for event in self.events:
            self.schedule(event["arrival_t"], RANK_ARRIVAL, event["conn_id"], "arrival", event)
        ordered_outages = sorted(self.health.get("outages", []), key=lambda item: (item["start_t"], item["outage_id"]))
        for index, outage in enumerate(ordered_outages):
            self.schedule(outage["start_t"], RANK_OUTAGE_START, index, "outage_start", outage)
            self.schedule(outage["end_t"], RANK_OUTAGE_END, index, "outage_end", outage)

        while self.heap:
            t, _rank, _tie, _push, kind, payload = heapq.heappop(self.heap)
            self.max_t = max(self.max_t, int(t))
            if kind == "complete":
                self.on_complete(payload, int(t))
            elif kind == "idle_close":
                self.on_idle_close(payload, int(t))
            elif kind == "outage_start":
                self.on_outage_start(payload, int(t))
            elif kind == "outage_end":
                self.on_outage_end(payload, int(t))
            elif kind == "arrival":
                self.on_arrival(payload, int(t))

        self.finalize()
        return self.build_result()

    def finalize(self) -> None:
        for bid, bs in self.bstate.items():
            for item in bs["queue"]:
                wait_so_far = self.max_t - item["enqueue_t"]
                attempt = item["att"]
                attempt["final_action"] = "queued_unresolved"
                attempt["wait_ms"] = wait_so_far
                bs["max_queue_wait"] = max(bs["max_queue_wait"], wait_so_far)

        for cid, trace in self.traces.items():
            if trace["final_status"] is not None:
                continue
            path = trace["pool_path"]
            if not path:
                trace["final_status"] = "no_pool_attempt"
                trace["final_ownership"] = {"status": "no_pool_attempt"}
                continue
            last = path[-1]
            if last.get("final_action") == "queued_unresolved":
                trace["final_status"] = "queued_unresolved"
                trace["final_ownership"] = {
                    "status": "queued_unresolved",
                    "backend_id": last["backend_id"],
                    "enqueue_t": last["enqueue_t"],
                }
            elif last.get("completed_t") is not None:
                trace["final_status"] = "routed_completed"
                trace["final_ownership"] = {
                    "status": "routed_completed",
                    "backend_id": last["backend_id"],
                    "conn_uid": last["conn_uid"],
                    "conn_ordinal": last["conn_ordinal"],
                    "action": last["final_action"],
                    "attempt_no": last["attempt_no"],
                }
            elif last.get("final_action") == "transferred_out":
                trace["final_status"] = "transferred"
            else:
                trace["final_status"] = f"unfinished:{last.get('final_action')}"

    # ------------------------------------------------------------- accounts

    def _diagnose_backend(self, account: dict[str, Any]) -> dict[str, Any]:
        codes: list[str] = []
        evidence: list[str] = []
        scores: dict[str, float] = {}

        cert_rej = account["cert_rejections_attributed"]
        mapped = account["mapped_events"]
        cert_ratio = (cert_rej / mapped) if mapped else 0.0
        if cert_rej > 0 and (cert_rej >= 2 or cert_ratio >= 0.08):
            codes.append("MAPPING_CERT_GAP")
            evidence.append(
                f"归属该后端的“服务已登记但无可用证书”拒绝 {cert_rej} 条"
                f"（占其映射事件 {cert_rej}/{mapped}={cert_ratio:.1%}），这些连接未进入连接池"
            )
            scores["MAPPING_CERT_GAP"] = cert_rej * 12 + cert_ratio * 60

        pressure = (
            account["cap_touch_count"] > 0
            or account["peak_open_conns"] >= self.M
            or account["max_queue_wait_ms"] >= 50
            or account["peak_total_concurrency"] >= self.M * self.C
        )
        low_reuse = (
            (account["reuse_rate"] is not None and account["reuse_rate"] < 0.70)
            or account["avg_reuse_per_connection"] < 2.0
        )
        if pressure and (account["cap_touch_count"] > 0 or account["max_queue_wait_ms"] >= 50 or low_reuse):
            codes.append("POOL_CAPACITY_INSUFFICIENT")
            evidence.append(
                f"并发触顶入队 {account['cap_touch_count']} 次，峰值连接 {account['peak_open_conns']}/{self.M}，"
                f"峰值并发 {account['peak_total_concurrency']}/{self.M * self.C}，"
                f"最长等待 {account['max_queue_wait_ms']}ms，复用率 "
                f"{account['reuse_rate'] if account['reuse_rate'] is not None else 'NA'}，"
                f"每连接平均复用 {account['avg_reuse_per_connection']:.2f} 次"
            )
            scores["POOL_CAPACITY_INSUFFICIENT"] = (
                account["cap_touch_count"] * 5
                + account["max_queue_wait_ms"] / 20.0
                + (10 if account["peak_open_conns"] >= self.M else 0)
                + (8 if low_reuse else 0)
            )

        xfer_wait = account["transfer_wait_max_ms"]
        if xfer_wait >= 40 or account["transfer_unreachable_out"] > 0:
            codes.append("OUTAGE_TRANSFER_WAIT")
            evidence.append(
                f"瞬断转投请求在该后端最长排队 {xfer_wait}ms（转入 {account['transfer_in_count']} 条），"
                f"本后端作为瞬断源转出 {account['transfer_redirected_out']} 条、不可达 {account['transfer_unreachable_out']} 条"
            )
            scores["OUTAGE_TRANSFER_WAIT"] = xfer_wait / 15.0 + account["transfer_unreachable_out"] * 25
        elif account["transfer_out_count"] > 0:
            evidence.append(
                f"本后端发生瞬断并转出 {account['transfer_redirected_out']} 条请求，转投后未在目标端形成显著等待"
            )

        if not codes:
            primary = "HEALTHY"
            text = (
                f"后端 {account['backend_id']} 推进期内无显著拒绝/触顶/转投等待："
                f"复用 {account['reuse_decisions']}/{account['assignments']} 次判定，"
                f"空闲回收 {account['connections_closed_idle_timeout']} 条连接，最长等待 "
                f"{account['max_queue_wait_ms']}ms。"
            )
        else:
            primary = max(codes, key=lambda code: scores.get(code, 0.0))
            name_zh = {
                "MAPPING_CERT_GAP": "映射/证书缺失导致拒绝偏多",
                "POOL_CAPACITY_INSUFFICIENT": "连接池容量不足导致复用偏低与排队",
                "OUTAGE_TRANSFER_WAIT": "瞬断转投导致等待偏高",
            }[primary]
            ordered = sorted(codes, key=lambda code: scores.get(code, 0.0), reverse=True)
            text = f"主导成因：{name_zh}（严重度评分 {scores[primary]:.1f}）。" + "；".join(evidence) + "。"
            if len(ordered) > 1:
                text += f" 全部信号（按强度）：{', '.join(ordered)}。"

        suggestions = {
            "MAPPING_CERT_GAP": "检查映射表证书批次的 enabled 标记与有效期窗口，补齐当前时刻可用证书，或修正未登记 SNI。",
            "POOL_CAPACITY_INSUFFICIENT": "尝试调大 --max-connections 或 --max-concurrency；若回收频繁导致新建潮，可适当调大 --idle-timeout。",
            "OUTAGE_TRANSFER_WAIT": "为健康后端提高静态 weight 或预留池容量，并缩短瞬断窗口/完善健康探测。",
            "HEALTHY": "维持当前映射与池参数，持续观察高峰时段指标。",
        }
        return {
            "diagnosis_codes": codes,
            "primary_diagnosis": primary,
            "diagnosis_text": text,
            "tuning_suggestion": suggestions[primary],
        }

    def build_result(self) -> dict[str, Any]:
        backend_accounts: list[dict[str, Any]] = []
        total_reuse = 0
        total_create = 0
        total_assignments = 0

        route_by_backend: dict[str, dict[str, int]] = {}
        for route in self.route_records:
            bid = route.get("backend_id")
            if not bid:
                continue
            bucket = route_by_backend.setdefault(bid, {"mapped_events": 0, "cert_rejections": 0})
            bucket["mapped_events"] += 1
            if route["rejection_code"] == REJECT_CERT_NO_USABLE:
                bucket["cert_rejections"] += 1

        for backend in self.health["backends"]:
            bid = backend["backend_id"]
            bs = self.bstate[bid]
            decisions = [row for row in self.ledger if row["kind"] == "pool_decision" and row["backend_id"] == bid]
            reuse = sum(1 for row in decisions if row["action"] == "reuse")
            create = sum(1 for row in decisions if row["action"] == "create")
            total_reuse += reuse
            total_create += create
            total_assignments += len(decisions)

            out_transfers = [item for item in self.transfers if item["source_backend"] == bid]
            in_transfers = [item for item in self.transfers if item["target_backend"] == bid and item["status"] == "redirected"]
            transfer_waits = [int(item["xfer_wait_ms"]) for item in self.transfers
                              if item["target_backend"] == bid and item["xfer_wait_ms"] is not None]
            routed_out = [item for item in out_transfers if item["status"] == "redirected"]

            account = {
                "backend_id": bid,
                "backend_name": backend.get("name"),
                "static_weight": int(backend["weight"]),
                "pool_params": {
                    "max_connections": self.M,
                    "max_per_connection": self.C,
                    "idle_timeout_ms": self.T,
                },
                "assignments": len(decisions),
                "reuse_decisions": reuse,
                "create_decisions": create,
                "reuse_count_on_connections": bs["reuse_total"],
                "reuse_rate": round(reuse / len(decisions), 6) if decisions else None,
                "connection_opens": bs["opens"],
                "connections_closed_idle_timeout": bs["idle_reclaims"],
                "connections_closed_backend_outage": bs["outage_closes"],
                "cap_touch_count": bs["cap_touches"],
                "max_queue_wait_ms": bs["max_queue_wait"],
                "peak_open_conns": bs["peak_open"],
                "peak_total_concurrency": bs["peak_concurrency"],
                "avg_reuse_per_connection": round(bs["reuse_total"] / bs["opens"], 3) if bs["opens"] else 0.0,
                "transfer_out_count": len(out_transfers),
                "transfer_redirected_out": len(routed_out),
                "transfer_unreachable_out": sum(1 for item in out_transfers if item["status"] == "unreachable"),
                "transfer_in_count": len(in_transfers),
                "transfer_wait_max_ms": max(transfer_waits) if transfer_waits else 0,
                "mapped_events": route_by_backend.get(bid, {}).get("mapped_events", 0),
                "cert_rejections_attributed": route_by_backend.get(bid, {}).get("cert_rejections", 0),
            }
            account["diagnosis"] = self._diagnose_backend(account)
            backend_accounts.append(account)

        parse_ok = sum(1 for row in self.parse_records if row["status"] == "ok")
        parse_failed = len(self.parse_records) - parse_ok
        rejected_unregistered = sum(1 for row in self.route_records if row["rejection_code"] == REJECT_SNI_UNREGISTERED)
        rejected_cert = sum(1 for row in self.route_records if row["rejection_code"] == REJECT_CERT_NO_USABLE)
        routed = sum(1 for row in self.route_records if row["decision"] == "routed")
        enqueues = sum(1 for row in self.ledger if row["kind"] == "request_enqueue")
        conn_opens = sum(1 for row in self.ledger if row["kind"] == "conn_open")
        idle_reclaims = sum(1 for row in self.ledger if row["kind"] == "conn_closed" and row["close_reason"] == "idle_timeout")
        outage_closes = sum(1 for row in self.ledger if row["kind"] == "conn_closed" and row["close_reason"] == "backend_outage")
        transfers_redirected = sum(1 for item in self.transfers if item["status"] == "redirected")
        transfers_unreachable = sum(1 for item in self.transfers if item["status"] == "unreachable")

        reuse_ledger = sum(1 for row in self.ledger if row["kind"] == "pool_decision" and row["action"] == "reuse")
        create_ledger = sum(1 for row in self.ledger if row["kind"] == "pool_decision" and row["action"] == "create")
        seq_ok = [row["lseq"] for row in self.ledger] == list(range(1, len(self.ledger) + 1))

        all_conns = []
        for bid, bs in self.bstate.items():
            for conn in bs["all_conns"]:
                all_conns.append(
                    {
                        "backend_id": bid,
                        "conn_uid": conn["uid"],
                        "conn_ordinal": conn["ordinal"],
                        "created_t": conn["created_t"],
                        "closed_t": conn["closed_t"],
                        "close_reason": conn["close_reason"],
                        "total_reuse_count": conn["reuse_count"],
                        "idle_periods": conn["idle_periods"],
                        "peak_active_observed": None,
                    }
                )
        all_conns.sort(key=lambda item: (item["backend_id"], item["conn_ordinal"]))

        summary = {
            "schema": "dockyard-gw-kernel/result/1.0",
            "seed": self.seed_str,
            "event_count": len(self.events),
            "pool_params": {
                "max_connections": self.M,
                "max_per_connection": self.C,
                "idle_timeout_ms": self.T,
                "time_unit": "ms",
            },
            "time_horizon_t": self.max_t,
            "counts": {
                "events": len(self.events),
                "parse_ok": parse_ok,
                "parse_failed": parse_failed,
                "route_routed": routed,
                "rejected_sni_not_registered": rejected_unregistered,
                "rejected_cert_no_usable": rejected_cert,
                "pool_assignments": total_assignments,
                "reuse_decisions": total_reuse,
                "create_decisions": total_create,
                "queue_enqueues": enqueues,
                "connection_opens": conn_opens,
                "connections_idle_reclaimed": idle_reclaims,
                "connections_closed_by_outage": outage_closes,
                "transfers_total": len(self.transfers),
                "transfers_redirected": transfers_redirected,
                "transfers_unreachable": transfers_unreachable,
            },
            "accounting_identities": {
                "sum_backend_reuse_counts": total_reuse,
                "ledger_reuse_decisions": reuse_ledger,
                "reuse_identity_ok": total_reuse == reuse_ledger == sum(
                    account["reuse_count_on_connections"] for account in backend_accounts
                ),
                "sum_backend_create_counts": total_create,
                "ledger_create_decisions": create_ledger,
                "create_identity_ok": total_create == create_ledger == conn_opens,
                "trace_count": len(self.traces),
                "event_count": len(self.events),
                "trace_identity_ok": len(self.traces) == len(self.events),
                "ledger_lseq_contiguous": seq_ok,
            },
            "invariants": {
                "max_open_observed": self.max_open_observed,
                "max_connections_limit": self.M,
                "open_cap_never_exceeded": self.max_open_observed <= self.M,
                "max_per_connection_concurrency_observed": self.max_concurrency_observed,
                "per_conn_cap_never_exceeded": self.max_concurrency_observed <= self.C,
            },
            "backend_accounts": backend_accounts,
            "global_diagnosis": self._global_diagnosis(backend_accounts, {
                "parse_failed": parse_failed,
                "rejected_unregistered": rejected_unregistered,
                "rejected_cert": rejected_cert,
                "transfers_unreachable": transfers_unreachable,
            }),
        }

        traces = [self.traces[cid] for cid in sorted(self.traces)]
        return {
            "parse_records": self.parse_records,
            "route_records": self.route_records,
            "ledger": self.ledger,
            "transfers": self.transfers,
            "traces": traces,
            "connections": all_conns,
            "backend_accounts": backend_accounts,
            "summary": summary,
        }

    def _global_diagnosis(self, accounts: list[dict[str, Any]], totals: dict[str, int]) -> str:
        mapping_backends = [a["backend_id"] for a in accounts if "MAPPING_CERT_GAP" in a["diagnosis"]["diagnosis_codes"]]
        pool_backends = [a["backend_id"] for a in accounts if "POOL_CAPACITY_INSUFFICIENT" in a["diagnosis"]["diagnosis_codes"]]
        xfer_backends = [a["backend_id"] for a in accounts if "OUTAGE_TRANSFER_WAIT" in a["diagnosis"]["diagnosis_codes"]]
        parts = [
            f"解析失败 {totals['parse_failed']} 条（畸形 ClientHello，需终端侧排查）",
            f"服务名未登记拒绝 {totals['rejected_unregistered']} 条（映射表缺 SNI）",
            f"有服务名但无可用证书拒绝 {totals['rejected_cert']} 条（证书批次/有效期/启用标记问题，涉及后端 {mapping_backends or '无'}）",
            f"池容量压力后端 {pool_backends or '无'}",
            f"瞬断转投等待后端 {xfer_backends or '无'}，不可达转投 {totals['transfers_unreachable']} 条",
        ]
        return "；".join(parts) + "。建议按后端诊断分别调整映射证书与池参数，并使用 tools/compare_runs.py 对比参数调整前后账目。"


def adjudicate(
    events: list[dict[str, Any]],
    mapping: dict[str, Any],
    health: dict[str, Any],
    params: dict[str, int],
    seed: str | int,
) -> dict[str, Any]:
    parse_records = build_parse_records(events)
    route_records = build_route_records(parse_records, mapping)
    kernel = Adjudicator(
        events, mapping, health, params, seed,
        parse_records=parse_records, route_records=route_records,
    )
    return kernel.run()
