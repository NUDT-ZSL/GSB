"""业务要求 1：装载三类输入并归一到统一资源目录。

输出：
- catalog：归一化后的会话需求、节点能力与链路事件；
- errors：带字段路径的装载错误清单；
- provenance：每个归一字段的来源声明（来源文件 + 字段路径 + 原始值）。
"""
from __future__ import annotations

import json
import os

KNOWN_CODECS = ["h264", "h265", "vp8", "vp9", "av1"]
RESOLUTION_TIERS = ["360p", "480p", "720p", "1080p", "4k"]
TIER_INDEX = {name: idx for idx, name in enumerate(RESOLUTION_TIERS)}
TIER_BITRATE_KBPS = {"360p": 800, "480p": 1200, "720p": 2500, "1080p": 5000, "4k": 15000}
MIN_TIER_BITRATE_KBPS = min(TIER_BITRATE_KBPS.values())

SESSIONS_FILE = "sessions.json"
NODES_FILE = "nodes.json"
LINK_EVENTS_FILE = "link_events.json"


def _err(errors, path, kind, message):
    errors.append({"path": path, "kind": kind, "message": message})


def _prov(file, path, raw):
    return {"source_file": file, "source_path": path, "raw": raw}


def _read_json(data_dir, name, errors):
    path = os.path.join(data_dir, name)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        _err(errors, name, "missing_file", "输入文件不存在: %s" % path)
    except json.JSONDecodeError as exc:
        _err(errors, name, "invalid_json", "JSON 解析失败: %s" % exc)
    return None


def _normalize_sessions(raw, errors, prov):
    sessions = []
    seen = set()
    for idx, item in enumerate(raw or []):
        base = "sessions[%d]" % idx
        sid = item.get("session_id")
        p = {}
        if not sid:
            _err(errors, base + ".session_id", "missing_field", "会话缺少 session_id，已跳过")
            continue
        if sid in seen:
            _err(errors, base + ".session_id", "duplicate_registration",
                 "会话 %s 重复登记，保留首次登记" % sid)
            continue
        seen.add(sid)
        ok = True
        codec = item.get("codec")
        p["codec"] = _prov(SESSIONS_FILE, base + ".codec", codec)
        if codec not in KNOWN_CODECS:
            _err(errors, base + ".codec", "unknown_codec",
                 "未知编解码 %r，已知集合: %s" % (codec, ",".join(KNOWN_CODECS)))
            ok = False
        tier = item.get("resolution_tier")
        p["resolution_tier"] = _prov(SESSIONS_FILE, base + ".resolution_tier", tier)
        if tier not in TIER_INDEX:
            _err(errors, base + ".resolution_tier", "unknown_resolution_tier",
                 "未知分辨率档位 %r" % (tier,))
            ok = False
        bitrate = item.get("bitrate_kbps")
        p["bitrate_kbps"] = _prov(SESSIONS_FILE, base + ".bitrate_kbps", bitrate)
        if bitrate is None:
            _err(errors, base + ".bitrate_kbps", "missing_bitrate", "会话缺失期望码率")
            ok = False
        elif not isinstance(bitrate, (int, float)) or bitrate <= 0:
            _err(errors, base + ".bitrate_kbps", "invalid_bitrate", "期望码率必须为正数")
            ok = False
        start = item.get("desired_start")
        end = item.get("desired_end")
        p["desired_start"] = _prov(SESSIONS_FILE, base + ".desired_start", start)
        p["desired_end"] = _prov(SESSIONS_FILE, base + ".desired_end", end)
        if start is None or end is None:
            _err(errors, base, "missing_interval", "会话缺失期望起止时刻")
            ok = False
        elif end <= start:
            _err(errors, base, "reversed_interval",
                 "时段区间端点颠倒: start=%s end=%s" % (start, end))
            ok = False
        enc = bool(item.get("encryption_required", False))
        p["encryption_required"] = _prov(
            SESSIONS_FILE, base + ".encryption_required", item.get("encryption_required", False))
        if not ok:
            continue
        sessions.append({
            "session_id": sid,
            "codec": codec,
            "resolution_tier": tier,
            "bitrate_kbps": int(bitrate),
            "encryption_required": enc,
            "desired_start": int(start),
            "desired_end": int(end),
        })
        prov.setdefault("sessions", {})[sid] = p
    return sessions


def _normalize_nodes(raw, errors, prov):
    nodes = []
    seen = set()
    for idx, item in enumerate(raw or []):
        base = "nodes[%d]" % idx
        nid = item.get("node_id")
        p = {}
        if not nid:
            _err(errors, base + ".node_id", "missing_field", "节点缺少 node_id，已跳过")
            continue
        if nid in seen:
            _err(errors, base + ".node_id", "duplicate_registration",
                 "节点 %s 重复登记，保留首次登记" % nid)
            continue
        seen.add(nid)
        ok = True
        codecs = item.get("codecs") or []
        p["codecs"] = _prov(NODES_FILE, base + ".codecs", codecs)
        unknown = [c for c in codecs if c not in KNOWN_CODECS]
        if unknown:
            _err(errors, base + ".codecs", "unknown_codec",
                 "节点声明了未知编解码: %s" % ",".join(map(str, unknown)))
            ok = False
        max_tier = item.get("max_resolution_tier")
        p["max_resolution_tier"] = _prov(NODES_FILE, base + ".max_resolution_tier", max_tier)
        if max_tier not in TIER_INDEX:
            _err(errors, base + ".max_resolution_tier", "unknown_resolution_tier",
                 "未知分辨率档位 %r" % (max_tier,))
            ok = False
        uplink = item.get("uplink_bandwidth_kbps")
        p["uplink_bandwidth_kbps"] = _prov(NODES_FILE, base + ".uplink_bandwidth_kbps", uplink)
        if not isinstance(uplink, (int, float)) or uplink <= 0:
            _err(errors, base + ".uplink_bandwidth_kbps", "invalid_bandwidth",
                 "上行带宽必须为正数")
            ok = False
        max_sessions = item.get("max_sessions")
        p["max_sessions"] = _prov(NODES_FILE, base + ".max_sessions", max_sessions)
        if not isinstance(max_sessions, int) or max_sessions <= 0:
            _err(errors, base + ".max_sessions", "invalid_concurrency", "并发上限必须为正整数")
            ok = False
        windows = item.get("service_windows") or []
        p["service_windows"] = _prov(NODES_FILE, base + ".service_windows", windows)
        norm_windows = []
        if not windows:
            _err(errors, base + ".service_windows", "missing_service_window",
                 "节点未声明可服务时段")
            ok = False
        for widx, win in enumerate(windows):
            wpath = "%s.service_windows[%d]" % (base, widx)
            ws, we = win.get("start"), win.get("end")
            if ws is None or we is None:
                _err(errors, wpath, "missing_interval", "可服务时段缺失端点")
                ok = False
                continue
            if we <= ws:
                _err(errors, wpath, "reversed_interval",
                     "可服务时段端点颠倒: start=%s end=%s" % (ws, we))
                ok = False
                continue
            norm_windows.append({"start": int(ws), "end": int(we)})
        enc_supported = bool(item.get("encryption_supported", False))
        p["encryption_supported"] = _prov(
            NODES_FILE, base + ".encryption_supported", item.get("encryption_supported", False))
        hop = item.get("hop_distance", 1)
        p["hop_distance"] = _prov(NODES_FILE, base + ".hop_distance", hop)
        if not ok:
            continue
        nodes.append({
            "node_id": nid,
            "codecs": sorted(set(codecs)),
            "max_resolution_tier": max_tier,
            "uplink_bandwidth_kbps": int(uplink),
            "max_sessions": int(max_sessions),
            "encryption_supported": enc_supported,
            "hop_distance": int(hop),
            "service_windows": norm_windows,
        })
        prov.setdefault("nodes", {})[nid] = p
    return nodes


def _normalize_link_events(raw, errors, prov):
    events = []
    seen = set()
    for idx, item in enumerate(raw or []):
        base = "link_events[%d]" % idx
        t = item.get("time")
        bw = item.get("available_bandwidth_kbps")
        prov.setdefault("link_events", []).append({
            "time": _prov(LINK_EVENTS_FILE, base + ".time", t),
            "available_bandwidth_kbps": _prov(LINK_EVENTS_FILE, base + ".available_bandwidth_kbps", bw),
        })
        if t is None or bw is None:
            _err(errors, base, "missing_field", "链路事件缺失 time 或 available_bandwidth_kbps")
            continue
        if t in seen:
            _err(errors, base + ".time", "duplicate_registration",
                 "时刻 %s 的链路事件重复登记，保留首次" % t)
            continue
        if bw < 0:
            _err(errors, base + ".available_bandwidth_kbps", "invalid_bandwidth",
                 "可用带宽不能为负")
            continue
        seen.add(t)
        events.append({"time": int(t), "available_bandwidth_kbps": int(bw)})
    events.sort(key=lambda e: e["time"])
    return events


def load_catalog(data_dir):
    """读取三类输入，返回 (catalog, errors, provenance)。"""
    errors = []
    prov = {}
    raw_sessions = _read_json(data_dir, SESSIONS_FILE, errors)
    raw_nodes = _read_json(data_dir, NODES_FILE, errors)
    raw_events = _read_json(data_dir, LINK_EVENTS_FILE, errors)
    catalog = {
        "sessions": _normalize_sessions((raw_sessions or {}).get("sessions"), errors, prov),
        "nodes": _normalize_nodes((raw_nodes or {}).get("nodes"), errors, prov),
        "link_events": _normalize_link_events((raw_events or {}).get("events"), errors, prov),
    }
    return catalog, errors, prov
