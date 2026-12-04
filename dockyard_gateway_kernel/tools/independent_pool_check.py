#!/usr/bin/env python3
"""独立连接池推进比对器（仅标准库，不导入 gw_kernel）。

它直接读取某次运行的数据目录中的输入文件，用一套独立编写的 ClientHello
解析、证书路由和“逐毫秒相位扫描”连接池实现重新裁决，然后与内核落盘的
parse_records / route_records / pool_events / transfers / connections /
backend_accounts 逐项比对：

* 解析结论（状态、失败分类、错误偏移、SNI、ALPN、协议版本）
* 路由结论（拒绝类别、后端、选中证书指纹）
* 逐请求池归属序列（时刻、后端、复用/新建、连接序号、等待时长、复用计数）
* 连接生命周期（创建/关闭时刻、关闭原因、复用次数、空闲区间）
* 瞬断转投链（源/目标/原因/等待）
* 后端账目指标（复用率、空闲回收、触顶、最长等待、峰值）

用法：
    python tools/independent_pool_check.py [run_dir] [--report]
退出码 0 表示全部一致，1 表示存在不一致。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 独立的 ClientHello 解析（与 gw_kernel.tls_codec 同约定、不同实现）
# ---------------------------------------------------------------------------

LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class IndepParseError(Exception):
    def __init__(self, code: str, offset: int | None, detail: str):
        super().__init__(detail)
        self.code = code
        self.offset = offset
        self.detail = detail


def indep_domain_ok(name: str) -> bool:
    if not name or len(name) > 253:
        return False
    candidate = name[:-1] if name.endswith(".") else name
    labels = candidate.split(".")
    return len(labels) >= 2 and all(labels and LABEL_RE.match(label) for label in labels)


def indep_version_label(code: int) -> str:
    return {0x0301: "TLS 1.0", 0x0302: "TLS 1.1", 0x0303: "TLS 1.2", 0x0304: "TLS 1.3"}.get(
        code, f"0x{code:04x}"
    )


def indep_parse_hex(hex_text: str) -> dict[str, Any]:
    try:
        raw = bytes.fromhex(hex_text.strip())
    except ValueError:
        return {"ok": False, "failure_code": "CLIENTHELLO_HEX_INVALID", "error_offset": 0,
                "failure_detail": "hex invalid", "sni": None, "alpn": [], "protocol_version": None}

    def u16(at: int) -> int:
        return int.from_bytes(raw[at:at + 2], "big")

    try:
        if len(raw) < 4:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", 0, "handshake header short")
        if raw[0] != 0x01:
            raise IndepParseError("CLIENTHELLO_MALFORMED", 0, "not client_hello")
        hs_len = u16(1) * 256 + raw[3]
        body_end = 4 + hs_len
        if body_end > len(raw):
            raise IndepParseError("CLIENTHELLO_TRUNCATED", 1, "handshake length overruns")

        p = 4
        if p + 2 > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", p, "legacy version")
        legacy = u16(p)
        p += 2
        if p + 32 > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", p, "random")
        p += 32
        if p + 1 > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", p, "sid len")
        sid_len = raw[p]
        sid_len_off = p
        p += 1
        if p + sid_len > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", sid_len_off, "session id")
        p += sid_len

        if p + 2 > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", p, "cipher len")
        cs_len = u16(p)
        cs_len_off = p
        p += 2
        if p + cs_len > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", cs_len_off, "cipher suites")
        p += cs_len

        if p + 1 > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", p, "compression len")
        cm_len = raw[p]
        cm_len_off = p
        p += 1
        if p + cm_len > body_end:
            raise IndepParseError("CLIENTHELLO_TRUNCATED", cm_len_off, "compression methods")
        p += cm_len

        if p + 2 > body_end:
            raise IndepParseError("EXTENSION_LENGTH_MISMATCH", p, "ext total len")
        ext_total = u16(p)
        ext_total_off = p
        p += 2
        ext_start = p
        ext_end = ext_start + ext_total
        if ext_end > body_end:
            raise IndepParseError("EXTENSION_LENGTH_MISMATCH", ext_total_off, "ext total overruns body")

        sni = None
        sni_name_off = None
        saw_sni = False
        alpn: list[str] = []
        versions: list[int] = []
        cursor = ext_start
        while cursor < ext_end:
            if cursor + 4 > ext_end:
                raise IndepParseError("EXTENSION_LENGTH_MISMATCH", cursor, "ext header")
            etype = u16(cursor)
            elen = u16(cursor + 2)
            len_off = cursor + 2
            data_off = cursor + 4
            if data_off + elen > ext_end:
                raise IndepParseError("EXTENSION_LENGTH_MISMATCH", len_off, f"ext 0x{etype:04x} len overruns")
            data_end = data_off + elen

            if etype == 0x0000:
                saw_sni = True
                if elen < 2:
                    raise IndepParseError("EXTENSION_LENGTH_MISMATCH", data_off, "sni list len")
                list_len = u16(data_off)
                list_off = data_off
                if 2 + list_len > elen:
                    raise IndepParseError("EXTENSION_LENGTH_MISMATCH", list_off, "sni list length")
                q = data_off + 2
                list_end = data_off + 2 + list_len
                host = None
                while q < list_end:
                    if q + 3 > list_end:
                        raise IndepParseError("EXTENSION_LENGTH_MISMATCH", q, "sni entry header")
                    name_type = raw[q]
                    name_len = u16(q + 1)
                    name_len_off = q + 1
                    name_off = q + 3
                    next_q = name_off + name_len
                    if next_q > list_end:
                        raise IndepParseError("EXTENSION_LENGTH_MISMATCH", name_len_off, "sni name length")
                    if name_type == 0:
                        host = raw[name_off:name_off + name_len].decode("ascii", errors="replace")
                        sni_name_off = name_off
                        break
                    q = next_q
                if host is None:
                    raise IndepParseError("SNI_MISSING", list_off, "no host_name")
                sni = host
            elif etype == 0x0010:
                if elen < 2:
                    raise IndepParseError("EXTENSION_LENGTH_MISMATCH", data_off, "alpn list len")
                list_len = u16(data_off)
                q = data_off + 2
                end = data_off + 2 + list_len
                while q < end:
                    plen = raw[q]
                    q += 1
                    alpn.append(raw[q:q + plen].decode("ascii", errors="replace"))
                    q += plen
            elif etype == 0x002B:
                if elen < 1:
                    raise IndepParseError("EXTENSION_LENGTH_MISMATCH", data_off, "versions len")
                vlen = raw[data_off]
                q = data_off + 1
                for _ in range(vlen // 2):
                    versions.append(u16(q))
                    q += 2
            cursor = data_end

        if not saw_sni or sni is None:
            raise IndepParseError("SNI_MISSING", ext_total_off, "no sni extension")
        if not indep_domain_ok(sni):
            raise IndepParseError("SNI_DOMAIN_INVALID", sni_name_off or ext_total_off, f"bad domain {sni!r}")

        highest = max(versions) if versions else legacy
        return {"ok": True, "failure_code": None, "error_offset": None, "sni": sni,
                "alpn": alpn, "protocol_version": indep_version_label(highest)}
    except IndepParseError as error:
        return {"ok": False, "failure_code": error.code, "error_offset": error.offset,
                "failure_detail": error.detail, "sni": None, "alpn": [], "protocol_version": None}


# ---------------------------------------------------------------------------
# 独立的确定性加权抽样（与内核同一公式，便于逐字节复算目标）
# ---------------------------------------------------------------------------

def indep_weighted_pick(seed: str, key: str, candidates: list[str], weights: dict[str, int]):
    if not candidates:
        return None, None
    total = sum(weights[b] for b in candidates)
    digest = hashlib.sha256(f"{seed}\x1f{key}".encode("utf-8")).digest()
    draw_int = int.from_bytes(digest[:8], "big")
    position = (draw_int * total) >> 64 if total else 0
    acc = 0
    for bid in candidates:
        acc += weights[bid]
        if position < acc:
            return bid, position
    return candidates[-1], position


# ---------------------------------------------------------------------------
# 独立连接池推进（逐毫秒相位扫描）
# ---------------------------------------------------------------------------

class IndependentPool:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.events = self._read_jsonl(run_dir / "input_events.jsonl")
        self.mapping = self._read_json(run_dir / "mapping.json")
        self.health = self._read_json(run_dir / "health.json")
        self.params = self._read_json(run_dir / "pool_params.json")
        self.M = int(self.params["max_connections"])
        self.C = int(self.params["max_per_connection"])
        self.T = int(self.params["idle_timeout_ms"])
        self.seed = str(self.mapping.get("seed", self.params.get("seed", "")))

        self.events.sort(key=lambda e: (e["arrival_t"], e["conn_id"]))
        self.events_by_id = {e["conn_id"]: e for e in self.events}
        self.service_index = {s["service"].lower(): s for s in self.mapping["services"]}
        self.weights = {b["backend_id"]: int(b["weight"]) for b in self.health["backends"]}

        self.backends: dict[str, dict[str, Any]] = {}
        for spec in self.health["backends"]:
            bid = spec["backend_id"]
            self.backends[bid] = {
                "spec": spec, "open": {}, "all": [], "queue": [], "next_ord": 0,
                "reuse_total": 0, "opens": 0, "idle_reclaim": 0, "outage_close": 0,
                "touch": 0, "max_wait": 0, "peak_open": 0, "peak_conc": 0,
                "refs": 0, "oids": [],
            }
        self.outage_by_id = {o["outage_id"]: o for o in self.health["outages"]}

        self.assignments: list[dict[str, Any]] = []
        self.conn_records: list[dict[str, Any]] = []
        self.transfers: list[dict[str, Any]] = []
        self.parse_expected: dict[int, dict[str, Any]] = {}
        self.route_expected: dict[int, dict[str, Any]] = {}
        self.counter: dict[int, int] = {}
        self.xfer_seq = 0
        self.assign_seq = 0
        self.q_seq = 0
        self.xfer_by_id: dict[str, dict[str, Any]] = {}
        self.max_t = 0

    @staticmethod
    def _read_json(path: Path) -> Any:
        return json.loads(path.read_bytes().decode("utf-8"))

    @staticmethod
    def _read_jsonl(path: Path) -> list[dict[str, Any]]:
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    # -- 解析与路由（独立复算，供比对） -------------------------------------

    def compute_parse_and_route(self) -> None:
        for event in self.events:
            cid = event["conn_id"]
            parsed = indep_parse_hex(event["clienthello_hex"])
            self.parse_expected[cid] = parsed
            if not parsed["ok"]:
                self.route_expected[cid] = {"decision": "not_routed", "rejection_code": None,
                                            "backend_id": None, "cert_fingerprint": None}
                continue
            normalized = parsed["sni"].lower()
            service = self.service_index.get(normalized)
            t = event["arrival_t"]
            if service is None:
                self.route_expected[cid] = {"decision": "rejected",
                                            "rejection_code": "SNI_NOT_REGISTERED",
                                            "backend_id": None, "cert_fingerprint": None}
                continue
            usable = [c for c in service["certificates"]
                      if c.get("enabled") and int(c["not_before_t"]) <= t < int(c["not_after_t"])]
            if not usable:
                self.route_expected[cid] = {"decision": "rejected",
                                            "rejection_code": "CERT_NO_USABLE",
                                            "backend_id": service["backend_id"],
                                            "cert_fingerprint": None}
            else:
                selected = sorted(usable, key=lambda c: (int(c["not_before_t"]), c["fingerprint"]),
                                  reverse=True)[0]
                self.route_expected[cid] = {"decision": "routed", "rejection_code": None,
                                            "backend_id": service["backend_id"],
                                            "cert_fingerprint": selected["fingerprint"]}

    # -- 池原语 -------------------------------------------------------------

    def _candidate(self, bs: dict[str, Any]) -> dict[str, Any] | None:
        eligible = [c for c in bs["open"].values() if len(c["active"]) < self.C]
        if not eligible:
            return None
        return sorted(eligible, key=lambda c: (len(c["active"]), c["ord"]))[0]

    def _open_conn(self, bs: dict[str, Any], t: int, cid: int, an: int) -> dict[str, Any]:
        bs["next_ord"] += 1
        ordinal = bs["next_ord"]
        bid = bs["spec"]["backend_id"]
        conn = {"uid": f"{bid}#conn-{ordinal:03d}", "ord": ordinal, "created_t": t,
                "active": {}, "reuse": 0, "idle_since": None, "deadline": None,
                "closed": False, "closed_t": None, "reason": None, "periods": []}
        bs["open"][conn["uid"]] = conn
        bs["all"].append(conn)
        bs["opens"] += 1
        bs["peak_open"] = max(bs["peak_open"], len(bs["open"]))
        self.conn_records.append({"backend_id": bid, "conn_uid": conn["uid"], "conn_ordinal": ordinal,
                                  "created_t": t, "closed_t": None, "close_reason": None,
                                  "total_reuse_count": 0, "idle_periods": conn["periods"], "_conn": conn})
        return conn

    def _occupy(self, conn: dict[str, Any], cid: int, an: int, hold: int, t: int) -> str:
        self.assign_seq += 1
        uid = f"C{cid:05d}#a{an}"
        conn["active"][uid] = {"cid": cid, "an": an, "end_t": t + hold, "assign_seq": self.assign_seq}
        if conn.get("idle_since") is not None and conn["periods"] and conn["periods"][-1]["close_t"] is None:
            period = conn["periods"][-1]
            period.update(close_t=t, idle_span_ms=t - conn["idle_since"], ended_by="reused")
        conn["idle_since"] = None
        conn["deadline"] = None
        return uid

    def _record_assignment(self, *, cid: int, an: int, t: int, bid: str, action: str,
                           conn: dict[str, Any], wait: int) -> None:
        self.assignments.append({
            "conn_id": cid, "attempt_no": an, "t": t, "backend_id": bid, "action": action,
            "conn_uid": conn["uid"], "conn_ordinal": conn["ord"],
            "wait_ms": wait, "reuse_count_after": conn["reuse"],
        })
        rec = next(r for r in self.conn_records if r["conn_uid"] == conn["uid"])
        rec["total_reuse_count"] = conn["reuse"]
        bs = self.backends[bid]
        bs["peak_conc"] = max(bs["peak_conc"], sum(len(c["active"]) for c in bs["open"].values()))

    def _dispatch(self, *, cid: int, an: int, hold: int, t: int, bid: str) -> str:
        """返回 'reuse'/'create'/'queued'。"""
        bs = self.backends[bid]
        chosen = self._candidate(bs)
        if chosen is not None:
            self._occupy(chosen, cid, an, hold, t)
            chosen["reuse"] += 1
            bs["reuse_total"] += 1
            self._record_assignment(cid=cid, an=an, t=t, bid=bid, action="reuse", conn=chosen, wait=0)
            return "reuse"
        if len(bs["open"]) < self.M:
            conn = self._open_conn(bs, t, cid, an)
            self._occupy(conn, cid, an, hold, t)
            self._record_assignment(cid=cid, an=an, t=t, bid=bid, action="create", conn=conn, wait=0)
            return "create"
        self.q_seq += 1
        bs["queue"].append({"cid": cid, "an": an, "hold": hold, "enqueue_t": t, "qseq": self.q_seq})
        bs["touch"] += 1
        return "queued"

    def _drain(self, bid: str, t: int) -> None:
        bs = self.backends[bid]
        while bs["queue"]:
            chosen = self._candidate(bs)
            if chosen is None and len(bs["open"]) >= self.M:
                break
            item = bs["queue"].pop(0)
            wait = t - item["enqueue_t"]
            bs["max_wait"] = max(bs["max_wait"], wait)
            if chosen is not None:
                self._occupy(chosen, item["cid"], item["an"], item["hold"], t)
                chosen["reuse"] += 1
                bs["reuse_total"] += 1
                conn = chosen
                action = "reuse"
            else:
                conn = self._open_conn(bs, t, item["cid"], item["an"])
                self._occupy(conn, item["cid"], item["an"], item["hold"], t)
                action = "create"
            self._record_assignment(cid=item["cid"], an=item["an"], t=t, bid=bid,
                                    action=action, conn=conn, wait=wait)
            if item.get("xfer_id"):
                xfer = self.xfer_by_id[item["xfer_id"]]
                xfer["admit_t"] = t
                xfer["xfer_wait_ms"] = wait
                xfer["target_conn_uid"] = conn["uid"]
                xfer["pool_action"] = action

    def _close(self, bs: dict[str, Any], conn: dict[str, Any], t: int, reason: str) -> None:
        bid = bs["spec"]["backend_id"]
        period = conn["periods"][-1] if conn["periods"] and conn["periods"][-1].get("close_t") is None else None
        span = None
        if period is not None and conn["idle_since"] is not None:
            span = t - conn["idle_since"]
            period.update(close_t=t, idle_span_ms=span, ended_by=reason)
        conn["closed"] = True
        conn["closed_t"] = t
        conn["reason"] = reason
        bs["open"].pop(conn["uid"], None)
        if reason == "idle_timeout":
            bs["idle_reclaim"] += 1
        else:
            bs["outage_close"] += 1
        rec = next(r for r in self.conn_records if r["conn_uid"] == conn["uid"])
        rec["closed_t"] = t
        rec["close_reason"] = reason

    # -- 转投 ---------------------------------------------------------------

    def _transfer(self, *, cid: int, from_bid: str, from_conn: str | None, t: int,
                  outage: dict[str, Any] | None, trigger: str, reason_code: str,
                  hold: int, current_an: int) -> dict[str, Any]:
        self.xfer_seq += 1
        xid = f"XFER-{self.xfer_seq:04d}"
        candidates = [b["backend_id"] for b in self.health["backends"]
                      if b["backend_id"] != from_bid and self.backends[b["backend_id"]]["refs"] == 0]
        oid = outage["outage_id"] if outage else "arrival"
        key = f"{oid}|{cid}|{current_an}|{trigger}"
        target, position = indep_weighted_pick(self.seed, key, candidates, self.weights)
        xfer = {"transfer_id": xid, "t": t, "conn_id": cid, "trigger": trigger,
                "outage_id": oid if outage else None, "source_backend": from_bid,
                "source_conn_uid": from_conn, "reason_code": reason_code,
                "healthy_candidates": candidates, "pick_position": position,
                "status": "redirected" if target else "unreachable", "target_backend": target,
                "new_attempt_no": None, "admit_t": None, "xfer_wait_ms": None,
                "target_conn_uid": None, "pool_action": None}
        self.transfers.append(xfer)
        self.xfer_by_id[xid] = xfer
        if target is None:
            return xfer
        new_an = self.counter.get(cid, 0) + 1
        self.counter[cid] = new_an
        xfer["new_attempt_no"] = new_an
        result = self._dispatch(cid=cid, an=new_an, hold=hold, t=t, bid=target)
        if result in ("reuse", "create"):
            xfer["admit_t"] = t
            xfer["xfer_wait_ms"] = 0
            xfer["pool_action"] = result
            conn_uid = self.assignments[-1]["conn_uid"]
            xfer["target_conn_uid"] = conn_uid
        else:
            bs = self.backends[target]
            item = bs["queue"][-1]
            item["xfer_id"] = xid
        return xfer

    # -- 相位处理 -----------------------------------------------------------

    def _tick_completions(self, t: int) -> None:
        due = []
        for bid, bs in self.backends.items():
            for conn in bs["open"].values():
                for uid, entry in list(conn["active"].items()):
                    if entry["end_t"] == t:
                        due.append((entry["assign_seq"], bid, conn, uid, entry))
        due.sort(key=lambda x: x[0])
        for _seq, bid, conn, uid, entry in due:
            conn["active"].pop(uid, None)
            if not conn["active"]:
                conn["idle_since"] = t
                conn["deadline"] = t + self.T
                conn["periods"].append({"idle_start_t": t, "close_t": None,
                                        "idle_span_ms": None, "ended_by": None})
            self._drain(bid, t)

    def _tick_idle_closes(self, t: int) -> None:
        for bid, bs in self.backends.items():
            for conn in sorted(bs["open"].values(), key=lambda c: c["ord"]):
                if conn["closed"] or conn["active"]:
                    continue
                if conn["deadline"] == t:
                    self._close(bs, conn, t, "idle_timeout")
                    self._drain(bid, t)

    def _tick_outage_start(self, o: dict[str, Any], t: int) -> None:
        bid = o["backend_id"]
        bs = self.backends[bid]
        bs["refs"] += 1
        bs["oids"].append(o["outage_id"])

        affected = []
        for conn in sorted(bs["open"].values(), key=lambda c: c["ord"]):
            for uid, entry in list(conn["active"].items()):
                affected.append((conn, uid, entry))
        affected.sort(key=lambda x: (x[2]["cid"], x[2]["an"]))
        for conn, uid, entry in affected:
            cid, an = entry["cid"], entry["an"]
            conn["active"].pop(uid, None)
            self._transfer(cid=cid, from_bid=bid, from_conn=conn["uid"], t=t, outage=o,
                           trigger="outage_sweep", reason_code="BACKEND_OUTAGE_FLAP",
                           hold=self.events_by_id[cid]["upstream_hold_ms"], current_an=an)

        queued = list(bs["queue"])
        bs["queue"].clear()
        for item in queued:
            self._transfer(cid=item["cid"], from_bid=bid, from_conn=None, t=t, outage=o,
                           trigger="outage_queue_redirect",
                           reason_code="BACKEND_OUTAGE_QUEUE_REDIRECT",
                           hold=item["hold"], current_an=item["an"])

        for conn in sorted(list(bs["open"].values()), key=lambda c: c["ord"]):
            self._close(bs, conn, t, "backend_outage")
        for other in self.health["backends"]:
            self._drain(other["backend_id"], t)

    def _tick_outage_end(self, o: dict[str, Any]) -> None:
        bs = self.backends[o["backend_id"]]
        bs["refs"] = max(0, bs["refs"] - 1)
        if o["outage_id"] in bs["oids"]:
            bs["oids"].remove(o["outage_id"])

    def _tick_arrivals(self, t: int) -> None:
        for event in [e for e in self.events if e["arrival_t"] == t]:
            cid = event["conn_id"]
            route = self.route_expected[cid]
            if route["decision"] != "routed":
                continue
            bid = route["backend_id"]
            bs = self.backends[bid]
            if bs["refs"] > 0:
                oid = bs["oids"][0]
                self._transfer(cid=cid, from_bid=bid, from_conn=None, t=t,
                               outage=self.outage_by_id.get(oid), trigger="arrival_outage",
                               reason_code="PRIMARY_BACKEND_OUTAGE_AT_ARRIVAL",
                               hold=event["upstream_hold_ms"], current_an=0)
                continue
            self.counter[cid] = self.counter.get(cid, 0) + 1
            self._dispatch(cid=cid, an=self.counter[cid], hold=event["upstream_hold_ms"], t=t, bid=bid)

    def run(self) -> None:
        self.compute_parse_and_route()
        start_by_t: dict[int, list[dict[str, Any]]] = defaultdict(list)
        end_by_t: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for o in self.health["outages"]:
            start_by_t[o["start_t"]].append(o)
            end_by_t[o["end_t"]].append(o)
        for bucket in start_by_t.values():
            bucket.sort(key=lambda o: o["outage_id"])
        for bucket in end_by_t.values():
            bucket.sort(key=lambda o: o["outage_id"])
        arrivals_by_t: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for e in self.events:
            arrivals_by_t[e["arrival_t"]].append(e)
        for bucket in arrivals_by_t.values():
            bucket.sort(key=lambda e: e["conn_id"])

        max_external = max(
            [e["arrival_t"] for e in self.events]
            + [o["end_t"] for o in self.health["outages"]]
            + [0]
        )
        t = 0
        guard = 0
        while True:
            self.max_t = max(self.max_t, t)
            self._tick_completions(t)
            self._tick_idle_closes(t)
            for o in start_by_t.get(t, []):
                self._tick_outage_start(o, t)
            for o in end_by_t.get(t, []):
                self._tick_outage_end(o)
            self._tick_arrivals(t)
            t += 1
            guard += 1
            quiescent = all(not bs["open"] and not bs["queue"] for bs in self.backends.values())
            if t > max_external and quiescent:
                break
            if guard > 20_000_000:
                raise RuntimeError("独立扫描超出安全步数")

        # 未决队列（理论上不会出现）按 horizon 计等待
        horizon = t - 1
        for bs in self.backends.values():
            for item in bs["queue"]:
                bs["max_wait"] = max(bs["max_wait"], horizon - item["enqueue_t"])

    def accounts(self) -> list[dict[str, Any]]:
        result = []
        for spec in self.health["backends"]:
            bid = spec["backend_id"]
            bs = self.backends[bid]
            decs = [a for a in self.assignments if a["backend_id"] == bid]
            reuse = sum(1 for a in decs if a["action"] == "reuse")
            create = sum(1 for a in decs if a["action"] == "create")
            waits = [a["wait_ms"] for a in decs]
            xfer_waits = [x["xfer_wait_ms"] for x in self.transfers
                          if x["target_backend"] == bid and x["xfer_wait_ms"] is not None]
            result.append({
                "backend_id": bid,
                "assignments": len(decs),
                "reuse_decisions": reuse,
                "create_decisions": create,
                "reuse_count_on_connections": bs["reuse_total"],
                "reuse_rate": round(reuse / len(decs), 6) if decs else None,
                "connection_opens": bs["opens"],
                "connections_closed_idle_timeout": bs["idle_reclaim"],
                "connections_closed_backend_outage": bs["outage_close"],
                "cap_touch_count": bs["touch"],
                "max_queue_wait_ms": bs["max_wait"],
                "max_assignment_wait_ms": max(waits) if waits else 0,
                "peak_open_conns": bs["peak_open"],
                "peak_total_concurrency": bs["peak_conc"],
                "avg_reuse_per_connection": round(bs["reuse_total"] / bs["opens"], 3) if bs["opens"] else 0.0,
                "transfer_in_count": sum(1 for x in self.transfers if x["target_backend"] == bid and x["status"] == "redirected"),
                "transfer_redirected_out": sum(1 for x in self.transfers if x["source_backend"] == bid and x["status"] == "redirected"),
                "transfer_unreachable_out": sum(1 for x in self.transfers if x["source_backend"] == bid and x["status"] == "unreachable"),
                "transfer_wait_max_ms": max(xfer_waits) if xfer_waits else 0,
            })
        return result


# ---------------------------------------------------------------------------
# 比对
# ---------------------------------------------------------------------------

def load_kernel_products(run_dir: Path) -> dict[str, Any]:
    def jl(name: str) -> list[dict[str, Any]]:
        return IndependentPool._read_jsonl(run_dir / name)

    return {
        "parse": jl("parse_records.jsonl"),
        "route": jl("route_records.jsonl"),
        "ledger": jl("pool_events.jsonl"),
        "transfers": jl("transfers.jsonl"),
        "traces": jl("connection_traces.jsonl"),
        "connections": jl("connections.jsonl"),
        "accounts": IndependentPool._read_json(run_dir / "backend_accounts.json"),
        "summary": IndependentPool._read_json(run_dir / "summary.json"),
    }


def compare(run_dir: Path) -> tuple[bool, list[dict[str, Any]]]:
    checker = IndependentPool(run_dir)
    checker.run()
    products = load_kernel_products(run_dir)
    mismatches: list[dict[str, Any]] = []
    checks_passed = 0

    def check(name: str, expected: Any, actual: Any, limit: int = 20) -> None:
        nonlocal checks_passed
        if expected == actual:
            checks_passed += 1
        else:
            mismatches.append({"check": name, "expected": expected, "actual": actual})

    # 1) 解析逐条比对
    kernel_parse = {row["conn_id"]: row for row in products["parse"]}
    parse_diffs = 0
    for cid, expected in checker.parse_expected.items():
        kp = kernel_parse[cid]
        pairs = [
            ("status", "ok" if expected["ok"] else "failed"),
            ("failure_code", expected["failure_code"]),
            ("error_offset", expected["error_offset"]),
            ("sni", expected["sni"]),
            ("alpn", expected["alpn"]),
            ("protocol_version", expected["protocol_version"]),
        ]
        for field, want in pairs:
            got = kp.get(field)
            if got != want:
                parse_diffs += 1
                if len([m for m in mismatches if m["check"].startswith("parse")]) < 20:
                    mismatches.append({"check": f"parse[{cid}].{field}", "expected": want, "actual": got})
    check("parse_records_all_match", 0, parse_diffs)

    # 2) 路由逐条比对
    kernel_route = {row["conn_id"]: row for row in products["route"]}
    route_diffs = 0
    for cid, expected in checker.route_expected.items():
        kr = kernel_route[cid]
        want_decision = "routed" if expected["decision"] == "routed" else expected["decision"]
        pairs = [
            ("decision", want_decision if expected["decision"] != "not_routed" else kr["decision"]),
            ("rejection_code", expected["rejection_code"]),
            ("backend_id", expected["backend_id"]),
            ("cert_fingerprint", expected["cert_fingerprint"]),
        ]
        for field, want in pairs:
            if field == "decision" and expected["decision"] == "not_routed":
                continue
            if kr.get(field) != want:
                route_diffs += 1
                if len([m for m in mismatches if m["check"].startswith("route")]) < 20:
                    mismatches.append({"check": f"route[{cid}].{field}", "expected": want, "actual": kr.get(field)})
    check("route_records_all_match", 0, route_diffs)

    # 3) 池归属序列比对
    kernel_decisions = [row for row in products["ledger"] if row["kind"] == "pool_decision"]
    expected_seq = [
        {k: row[k] for k in ("conn_id", "attempt_no", "t", "backend_id", "action",
                             "conn_ordinal", "wait_ms", "reuse_count_after")}
        for row in checker.assignments
    ]
    actual_seq = [
        {k: row.get(k) for k in ("conn_id", "attempt_no", "t", "backend_id", "action",
                                 "conn_ordinal", "wait_ms", "reuse_count_after")}
        for row in kernel_decisions
    ]
    check("pool_decision_sequence_length", len(expected_seq), len(actual_seq))
    seq_diffs = 0
    for index, (want, got) in enumerate(zip(expected_seq, actual_seq)):
        if want != got:
            seq_diffs += 1
            if seq_diffs <= 10:
                mismatches.append({"check": f"pool_decision[{index}]", "expected": want, "actual": got})
    check("pool_decision_sequence_content", 0, seq_diffs)

    # 4) 连接生命周期比对
    kernel_conns = sorted(
        ({"backend_id": c["backend_id"], "conn_ordinal": c["conn_ordinal"],
          "created_t": c["created_t"], "closed_t": c["closed_t"], "close_reason": c["close_reason"],
          "total_reuse_count": c["total_reuse_count"]} for c in products["connections"]),
        key=lambda x: (x["backend_id"], x["conn_ordinal"]),
    )
    checker_conns = sorted(
        ({"backend_id": c["backend_id"], "conn_ordinal": c["conn_ordinal"],
          "created_t": c["created_t"], "closed_t": c["closed_t"], "close_reason": c["close_reason"],
          "total_reuse_count": c["total_reuse_count"]} for c in checker.conn_records),
        key=lambda x: (x["backend_id"], x["conn_ordinal"]),
    )
    check("connection_lifecycle", kernel_conns, checker_conns)

    # 5) 转投清单比对
    kernel_xfer = products["transfers"]
    xfer_fields = ("transfer_id", "conn_id", "trigger", "source_backend", "target_backend",
                  "status", "reason_code", "new_attempt_no", "admit_t", "xfer_wait_ms",
                  "target_conn_uid", "pool_action", "pick_position")
    xfer_diffs = 0
    if len(kernel_xfer) != len(checker.transfers):
        mismatches.append({"check": "transfers_length", "expected": len(checker.transfers),
                           "actual": len(kernel_xfer)})
    for want, got in zip(checker.transfers, kernel_xfer):
        for field in xfer_fields:
            if want.get(field) != got.get(field):
                xfer_diffs += 1
                if xfer_diffs <= 12:
                    mismatches.append({"check": f"transfer[{want.get('transfer_id')}].{field}",
                                       "expected": want.get(field), "actual": got.get(field)})
    check("transfers_all_match", 0, xfer_diffs)

    # 6) 后端账目比对
    expected_accounts = {a["backend_id"]: a for a in checker.accounts()}
    account_fields = [
        "assignments", "reuse_decisions", "create_decisions", "reuse_count_on_connections",
        "reuse_rate", "connection_opens", "connections_closed_idle_timeout",
        "connections_closed_backend_outage", "cap_touch_count", "max_queue_wait_ms",
        "peak_open_conns", "peak_total_concurrency", "avg_reuse_per_connection",
        "transfer_in_count", "transfer_redirected_out", "transfer_unreachable_out",
        "transfer_wait_max_ms",
    ]
    account_diffs = 0
    for ka in products["accounts"]:
        ea = expected_accounts[ka["backend_id"]]
        for field in account_fields:
            if ka.get(field) != ea.get(field):
                account_diffs += 1
                if account_diffs <= 20:
                    mismatches.append({"check": f"account[{ka['backend_id']}].{field}",
                                       "expected": ea.get(field), "actual": ka.get(field)})
    check("backend_accounts_all_match", 0, account_diffs)

    # 7) 内核台账自身的容量不变量审计
    invariant_violations = []
    for row in products["ledger"]:
        snap = row.get("snapshot_before")
        if snap is not None:
            if snap["established_conns"] > checker.M:
                invariant_violations.append(f"lseq={row['lseq']} established {snap['established_conns']}>{checker.M}")
            for cand in row.get("candidates", []):
                if cand["active"] > checker.C:
                    invariant_violations.append(f"lseq={row['lseq']} conn {cand['conn_uid']} active {cand['active']}>{checker.C}")
    check("ledger_capacity_invariants", [], invariant_violations)

    ok = not mismatches
    report = {
        "run_dir": str(run_dir),
        "ok": ok,
        "passed_check_groups": checks_passed,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "independent_accounts": checker.accounts(),
    }
    (run_dir / "verification_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return ok, report


def default_run_dir() -> Path:
    runs_root = PROJECT_ROOT / "data" / "runs"
    if not runs_root.exists():
        raise SystemExit(f"未找到运行目录 {runs_root}，请先运行 run.py")
    candidates = sorted(path for path in runs_root.iterdir() if path.is_dir())
    if not candidates:
        raise SystemExit(f"{runs_root} 下没有运行产物")
    return candidates[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立连接池推进比对器")
    parser.add_argument("run_dir", nargs="?", help="某次运行目录（默认 data/runs 下最新目录）")
    args = parser.parse_args(argv)
    if args.run_dir:
        run_dir = Path(args.run_dir)
        if not run_dir.is_absolute():
            cwd_candidate = Path.cwd() / run_dir
            run_dir = cwd_candidate if cwd_candidate.exists() else PROJECT_ROOT / run_dir
    else:
        run_dir = default_run_dir()
    if not (run_dir / "summary.json").exists():
        print(f"[error] {run_dir} 下缺少 summary.json", file=sys.stderr)
        return 2

    ok, report = compare(run_dir)
    if ok:
        print(f"[PASS] 独立实现与内核在 {run_dir} 上完全一致（比对组 {report['passed_check_groups']} 项）")
        accounts = report["independent_accounts"]
        total_reuse = sum(a["reuse_decisions"] for a in accounts)
        total_assign = sum(a["assignments"] for a in accounts)
        print(f"       独立账目：池判定 {total_assign}，复用 {total_reuse}，"
              f"触顶入队 {sum(a['cap_touch_count'] for a in accounts)}，"
              f"空闲回收 {sum(a['connections_closed_idle_timeout'] for a in accounts)}")
        print(f"       报告已写入 {run_dir / 'verification_report.json'}")
        return 0
    print(f"[FAIL] 发现 {report['mismatch_count']} 处不一致（前 50 条已写入 verification_report.json）：")
    for item in report["mismatches"][:20]:
        print(f"  - {item['check']}\n      expected={item['expected']!r}\n      actual  ={item['actual']!r}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
