"""原始记录装载与结构化校验。

校验探针标识、跳号、窗口、网段归属；所有错误记录带字段路径与原始行位，
并被隔离在健康判定之外。
"""
from __future__ import annotations

import ipaddress
import json
import os
from typing import Any


def _err(file: str, line_no: int, record_no: Any, field_path: str, code: str,
         message: str, raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "file": file,
        "line_no": line_no,
        "record_no": record_no,
        "field_path": field_path,
        "code": code,
        "message": message,
        "raw_record": raw,
    }


def load_and_validate(cfg: dict[str, Any], raw_dir: str) -> dict[str, Any]:
    probes = {p["probe_id"]: p for p in cfg["probes"]}
    target_hops = {h["hop"] for h in cfg["hops"]}
    subnets = {s["subnet"]: ipaddress.ip_network(s["subnet"]) for s in cfg["subnets"]}
    n_windows = int(cfg["window"]["n_windows"])
    errors: list[dict[str, Any]] = []

    samples: list[dict[str, Any]] = []
    heartbeats: list[dict[str, Any]] = []

    sample_file = os.path.join(raw_dir, "probe_samples.jsonl")
    with open(sample_file, encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(_err(os.path.basename(sample_file), line_no, None, "$",
                                   "MALFORMED_JSON", f"JSON 解析失败: {exc}", {"line": line}))
                continue
            rno = rec.get("record_no")
            rtype = rec.get("record_type")
            if rtype == "heartbeat":
                pid = rec.get("probe_id")
                if not pid:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "probe_id", "MISSING_PROBE_ID",
                                       "心跳记录缺少 probe_id", rec))
                    continue
                if pid not in probes:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "probe_id", "UNKNOWN_PROBE",
                                       f"探针 {pid} 不在探针对端配置中", rec))
                    continue
                window = rec.get("window")
                if not isinstance(window, int) or not (0 <= window < n_windows):
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "window", "WINDOW_OUT_OF_RANGE",
                                       f"窗口 {window} 越界，合法区间 [0,{n_windows - 1}]", rec))
                    continue
                heartbeats.append(rec)
                continue
            if rtype == "probe_sample":
                pid = rec.get("probe_id")
                if not pid:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "probe_id", "MISSING_PROBE_ID",
                                       "探测采样缺少 probe_id", rec))
                    continue
                if pid not in probes:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "probe_id", "UNKNOWN_PROBE",
                                       f"探针 {pid} 不在探针对端配置中", rec))
                    continue
                window = rec.get("window")
                if not isinstance(window, int) or not (0 <= window < n_windows):
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "window", "WINDOW_OUT_OF_RANGE",
                                       f"窗口 {window} 越界，合法区间 [0,{n_windows - 1}]", rec))
                    continue
                hop = rec.get("hop")
                if not isinstance(hop, int):
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "hop", "MISSING_HOP", "采样记录缺少整数跳号 hop", rec))
                    continue
                if hop not in target_hops:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "hop", "HOP_OUT_OF_RANGE",
                                       f"跳号 {hop} 不在目标跳清单 {sorted(target_hops)} 内", rec))
                    continue
                if hop not in probes[pid]["path"]:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "hop", "HOP_NOT_ON_PROBE_PATH",
                                       f"跳号 {hop} 不在探针 {pid} 的路径 {probes[pid]['path']} 上", rec))
                    continue
                if not isinstance(rec.get("attempts"), list) or not rec["attempts"]:
                    errors.append(_err(os.path.basename(sample_file), line_no, rno,
                                       "attempts", "MISSING_ATTEMPTS",
                                       "采样记录缺少非空 attempts 列表", rec))
                    continue
                samples.append(rec)
                continue
            errors.append(_err(os.path.basename(sample_file), line_no, rno,
                               "record_type", "UNKNOWN_RECORD_TYPE",
                               f"未知记录类型 {rtype}", rec))

    events: list[dict[str, Any]] = []
    event_file = os.path.join(raw_dir, "upgrade_events.jsonl")
    with open(event_file, encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(_err(os.path.basename(event_file), line_no, None, "$",
                                   "MALFORMED_JSON", f"JSON 解析失败: {exc}", {"line": line}))
                continue
            rno = rec.get("record_no")
            valid = True
            for field in ("device_id", "ip", "state"):
                if not rec.get(field):
                    errors.append(_err(os.path.basename(event_file), line_no, rno,
                                       field, "MISSING_FIELD", f"升级事件缺少字段 {field}", rec))
                    valid = False
            subnet = rec.get("subnet")
            if not subnet:
                errors.append(_err(os.path.basename(event_file), line_no, rno,
                                   "subnet", "MISSING_SUBNET", "升级事件缺少 subnet 字段", rec))
                valid = False
            elif subnet not in subnets:
                errors.append(_err(os.path.basename(event_file), line_no, rno,
                                   "subnet", "UNKNOWN_SUBNET",
                                   f"网段 {subnet} 不在配置网段清单 {sorted(subnets)} 内", rec))
                valid = False
            else:
                ip_text = rec.get("ip")
                if not isinstance(ip_text, str) or not ip_text:
                    raise ValueError("空 IP")
                try:
                    ip_obj = ipaddress.ip_address(ip_text)
                    if ip_obj not in subnets[subnet]:
                        errors.append(_err(os.path.basename(event_file), line_no, rno,
                                           "ip", "SUBNET_MISMATCH",
                                           f"IP {rec.get('ip')} 不属于其声明网段 {subnet}", rec))
                        valid = False
                except ValueError:
                    errors.append(_err(os.path.basename(event_file), line_no, rno,
                                       "ip", "INVALID_IP", f"非法 IP {rec.get('ip')}", rec))
                    valid = False
            window = rec.get("window")
            if not isinstance(window, int) or not (0 <= window < n_windows):
                errors.append(_err(os.path.basename(event_file), line_no, rno,
                                   "window", "WINDOW_OUT_OF_RANGE",
                                   f"窗口 {window} 越界，合法区间 [0,{n_windows - 1}]", rec))
                valid = False
            if valid:
                events.append(rec)

    # 逐探针跳序号清单（来自有效采样 + 路径配置）
    seen_hops: dict[str, set[int]] = {pid: set() for pid in probes}
    for rec in samples:
        seen_hops[rec["probe_id"]].add(rec["hop"])
    probe_hop_lists = {
        pid: {
            "subnet": probes[pid]["subnet"],
            "configured_path": list(probes[pid]["path"]),
            "observed_hops": sorted(seen_hops[pid]),
        }
        for pid in sorted(probes)
    }

    return {
        "samples": samples,
        "heartbeats": heartbeats,
        "events": events,
        "load_errors": errors,
        "probe_hop_lists": probe_hop_lists,
        "stats": {
            "valid_sample_records": len(samples),
            "valid_heartbeat_records": len(heartbeats),
            "valid_event_records": len(events),
            "error_records": len(errors),
        },
    }
