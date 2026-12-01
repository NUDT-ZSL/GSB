"""固定种子的确定性测试输入生成器（业务要求 6）。

默认参数会产出一个“雨季巡检”脚本化场景：7 台终端、7 个边缘站、5 个基站、
14 个上线事件、20 个锚点作业包（含重复声明/重复登记），并按种子追加随机填充实体。
所有逻辑时刻为整数 tick；生成结果不含任何运行时刻、绝对路径或随机全局状态，
因此同种子同参数在重复运行与不同工作目录下产出逐字节一致的文件。
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .model import DeterministicRng, ceil_div
from .store import write_json, sha256_file

GENERATOR_ID = "edgeops.generate"


def _rule(src: str, sb: int | None, sr: int | None, dst: str, db: int | None, dr: int | None) -> dict[str, Any]:
    return {
        "from_format": src,
        "from_sample_bits": sb,
        "from_sample_rate": sr,
        "to_format": dst,
        "to_sample_bits": db,
        "to_sample_rate": dr,
    }


def _route(bs_id: str, rank: int) -> dict[str, Any]:
    return {"base_station_id": bs_id, "route_rank": rank}


def anchor_terminals() -> list[dict[str, Any]]:
    return [
        {
            "terminal_id": "T-01", "name": "一号裂缝巡检终端", "model": "TrailTab-X1",
            "storage_free": 2048, "battery": 120, "battery_drain_per_tick": 1,
            "codecs": ["HEIC", "JPEG", "H265", "GPX", "CSV", "PCM_S16"],
            "base_stations": ["BS-01", "BS-02"],
        },
        {
            "terminal_id": "T-02", "name": "二号步道视频终端", "model": "TrailCam-V2",
            "storage_free": 4096, "battery": 100, "battery_drain_per_tick": 1,
            "codecs": ["H265", "H264", "GPX", "CSV", "JPEG"],
            "base_stations": ["BS-01", "BS-05"],
        },
        {
            "terminal_id": "T-03", "name": "三号测量记录终端", "model": "MeasurePad-M3",
            "storage_free": 1024, "battery": 90, "battery_drain_per_tick": 1,
            "codecs": ["CSV", "GPX", "PCM_S16", "JPEG"],
            "base_stations": ["BS-02", "BS-03"],
        },
        {
            "terminal_id": "T-04", "name": "四号RAW影像终端", "model": "FieldCamera-R4",
            "storage_free": 8192, "battery": 80, "battery_drain_per_tick": 1,
            "codecs": ["RAW", "HEIC", "JPEG"],
            "base_stations": ["BS-03"],
        },
        {
            "terminal_id": "T-05", "name": "五号北沟终端（低电量）", "model": "TrailTab-X1",
            "storage_free": 512, "battery": 20, "battery_drain_per_tick": 2,
            "codecs": ["JPEG", "HEIC", "GPX", "CSV"],
            "base_stations": ["BS-04"],
        },
        {
            "terminal_id": "T-06", "name": "六号雨期弱链终端", "model": "TrailTab-Lite",
            "storage_free": 2048, "battery": 100, "battery_drain_per_tick": 1,
            "codecs": ["JPEG", "CSV", "GPX", "HEIC"],
            "base_stations": ["BS-04"],
        },
        {
            "terminal_id": "T-07", "name": "七号西沟终端", "model": "TrailTab-X1",
            "storage_free": 1536, "battery": 80, "battery_drain_per_tick": 1,
            "codecs": ["HEIC", "JPEG"],
            "base_stations": ["BS-05"],
        },
    ]


def anchor_stations() -> list[dict[str, Any]]:
    full_rules = [
        _rule("HEIC", 12, None, "JPEG", 8, None),
        _rule("HEIC", 10, None, "JPEG", 8, None),
        _rule("RAW", 14, None, "JPEG", 8, None),
        _rule("RAW", 14, None, "HEIC", 12, None),
        _rule("H265", None, None, "H264", None, None),
        _rule("H264", None, None, "H265", None, None),
        _rule("PCM_S16", 16, 44100, "PCM_S24", 24, 48000),
        _rule("PCM_S24", 24, 48000, "PCM_S16", 16, 44100),
    ]
    common_precisions = [8, 10, 12, 14, 16, 24]
    common_rates = [44100, 48000]
    stations = [
        {
            "station_id": "EDGE-01", "name": "山脊中心边缘站（全能力）",
            "storage_capacity": 1600, "storage_used": 300, "transcode_units": 2,
            "service_windows": [[0, 2400]],
            "ingest_codecs": ["JPEG", "PNG", "HEIC", "RAW", "H264", "H265", "GPX", "CSV", "PCM_S16", "PCM_S24"],
            "transcode_rules": full_rules,
            "sample_precisions": common_precisions, "sample_rates": common_rates,
            "serves_base_stations": [_route("BS-01", 1), _route("BS-02", 1)],
            "revision": 1, "registered_at": 100,
        },
        {
            "station_id": "EDGE-02", "name": "东坡基站边缘站",
            "storage_capacity": 900, "storage_used": 700, "transcode_units": 1,
            "service_windows": [[0, 2400]],
            "ingest_codecs": ["JPEG", "HEIC", "H265", "H264", "GPX", "CSV", "PCM_S16"],
            "transcode_rules": [
                _rule("HEIC", 12, None, "JPEG", 8, None),
                _rule("H265", None, None, "H264", None, None),
                _rule("PCM_S16", 16, 44100, "PCM_S24", 24, 48000),
            ],
            "sample_precisions": [8, 12, 16, 24], "sample_rates": [44100, 48000],
            "serves_base_stations": [_route("BS-01", 2)],
            "revision": 1, "registered_at": 101,
        },
        {
            "station_id": "EDGE-03", "name": "西岭边缘站",
            "storage_capacity": 1200, "storage_used": 250, "transcode_units": 2,
            "service_windows": [[0, 2400]],
            "ingest_codecs": ["JPEG", "PNG", "HEIC", "RAW", "H264", "H265", "GPX", "CSV", "PCM_S16", "PCM_S24"],
            "transcode_rules": [
                _rule("HEIC", 12, None, "JPEG", 8, None),
                _rule("RAW", 14, None, "JPEG", 8, None),
                _rule("H265", None, None, "H264", None, None),
                _rule("PCM_S16", 16, 44100, "PCM_S24", 24, 48000),
            ],
            "sample_precisions": common_precisions, "sample_rates": common_rates,
            "serves_base_stations": [_route("BS-02", 2), _route("BS-03", 1)],
            "revision": 1, "registered_at": 102,
        },
        {
            "station_id": "EDGE-04", "name": "南坡部分能力转码站",
            "storage_capacity": 700, "storage_used": 100, "transcode_units": 1,
            "service_windows": [[0, 1500]],
            "ingest_codecs": ["JPEG", "HEIC", "H264", "GPX", "CSV"],
            "transcode_rules": [_rule("HEIC", 10, None, "JPEG", 8, None)],
            "sample_precisions": [8, 10], "sample_rates": [],
            "serves_base_stations": [_route("BS-03", 2)],
            "revision": 1, "registered_at": 103,
        },
        {
            "station_id": "EDGE-05", "name": "北沟临时小站",
            "storage_capacity": 520, "storage_used": 430, "transcode_units": 1,
            "service_windows": [[0, 2000]],
            "ingest_codecs": ["JPEG", "HEIC", "GPX", "CSV"],
            "transcode_rules": [_rule("HEIC", 12, None, "JPEG", 8, None)],
            "sample_precisions": [8, 12], "sample_rates": [],
            "serves_base_stations": [_route("BS-04", 1)],
            "revision": 1, "registered_at": 104,
        },
        {
            "station_id": "EDGE-06", "name": "西沟就近小容量站（首选）",
            "storage_capacity": 300, "storage_used": 260, "transcode_units": 1,
            "service_windows": [[0, 2400]],
            "ingest_codecs": ["JPEG", "HEIC"],
            "transcode_rules": [_rule("HEIC", 12, None, "JPEG", 8, None)],
            "sample_precisions": [8, 12], "sample_rates": [],
            "serves_base_stations": [_route("BS-05", 1)],
            "revision": 1, "registered_at": 105,
        },
        {
            "station_id": "EDGE-07", "name": "西沟备用大站",
            "storage_capacity": 1200, "storage_used": 100, "transcode_units": 2,
            "service_windows": [[0, 2400]],
            "ingest_codecs": ["JPEG", "PNG", "HEIC", "RAW", "H264", "H265", "GPX", "CSV", "PCM_S16"],
            "transcode_rules": [
                _rule("HEIC", 12, None, "JPEG", 8, None),
                _rule("HEIC", 10, None, "JPEG", 8, None),
                _rule("RAW", 14, None, "JPEG", 8, None),
                _rule("H265", None, None, "H264", None, None),
            ],
            "sample_precisions": [8, 10, 12, 14, 16], "sample_rates": [44100, 48000],
            "serves_base_stations": [_route("BS-05", 2)],
            "revision": 1, "registered_at": 106,
        },
    ]
    return stations


def duplicate_station_registration() -> dict[str, Any]:
    """EDGE-01 的第二次登记：最新台账快照更新已用空间，能力集合由合并规则取并集。"""
    base = anchor_stations()[0]
    duplicate = dict(base)
    duplicate["storage_used"] = 320
    duplicate["registered_at"] = 130
    duplicate["revision"] = 2
    duplicate["ingest_codecs"] = ["JPEG", "HEIC"]
    duplicate["transcode_rules"] = [_rule("HEIC", 12, None, "JPEG", 8, None)]
    duplicate["serves_base_stations"] = [_route("BS-01", 1)]
    return duplicate


def anchor_events() -> list[dict[str, Any]]:
    return [
        {"event_id": "EV-T01-1", "terminal_id": "T-01", "base_station_id": "BS-01", "online_at": 120, "window_end": 136, "link_rate": 12},
        {"event_id": "EV-T01-2", "terminal_id": "T-01", "base_station_id": "BS-02", "online_at": 520, "window_end": 532, "link_rate": 10},
        {"event_id": "EV-T02-1", "terminal_id": "T-02", "base_station_id": "BS-01", "online_at": 150, "window_end": 162, "link_rate": 12},
        {"event_id": "EV-T02-2", "terminal_id": "T-02", "base_station_id": "BS-05", "online_at": 560, "window_end": 574, "link_rate": 14},
        {"event_id": "EV-T03-1", "terminal_id": "T-03", "base_station_id": "BS-02", "online_at": 180, "window_end": 192, "link_rate": 10},
        {"event_id": "EV-T03-2", "terminal_id": "T-03", "base_station_id": "BS-03", "online_at": 600, "window_end": 612, "link_rate": 12},
        {"event_id": "EV-T04-1", "terminal_id": "T-04", "base_station_id": "BS-03", "online_at": 210, "window_end": 220, "link_rate": 8},
        {"event_id": "EV-T04-2", "terminal_id": "T-04", "base_station_id": "BS-03", "online_at": 640, "window_end": 652, "link_rate": 8},
        {"event_id": "EV-T05-1", "terminal_id": "T-05", "base_station_id": "BS-04", "online_at": 240, "window_end": 252, "link_rate": 8},
        {"event_id": "EV-T05-2", "terminal_id": "T-05", "base_station_id": "BS-04", "online_at": 680, "window_end": 690, "link_rate": 8},
        {"event_id": "EV-T06-1", "terminal_id": "T-06", "base_station_id": "BS-04", "online_at": 260, "window_end": 264, "link_rate": 6},
        {"event_id": "EV-T06-2", "terminal_id": "T-06", "base_station_id": "BS-04", "online_at": 720, "window_end": 725, "link_rate": 6},
        {"event_id": "EV-T07-1", "terminal_id": "T-07", "base_station_id": "BS-05", "online_at": 300, "window_end": 312, "link_rate": 10},
        {"event_id": "EV-T07-2", "terminal_id": "T-07", "base_station_id": "BS-05", "online_at": 760, "window_end": 772, "link_rate": 10},
    ]


def _pkg(pid: str, terminal: str, title: str, kind: str, priority: int, size: int,
         deadline: int, tt: int, conversion: dict[str, Any] | None = None,
         staging_need: int | None = None, declared_at: int = 80, revision: int = 1) -> dict[str, Any]:
    record: dict[str, Any] = {
        "package_id": pid, "terminal_id": terminal, "title": title, "data_kind": kind,
        "priority": priority, "declared_at": declared_at, "revision": revision,
        "size": size, "staging_need": staging_need if staging_need is not None else size,
        "transcode_ticks": tt, "deadline": deadline,
    }
    if conversion is None:
        record.update({"source_format": "JPEG", "target_format": "JPEG"})
    else:
        record.update(conversion)
    return record


def anchor_packages() -> list[dict[str, Any]]:
    heic_to_jpeg_12_8 = {
        "source_format": "HEIC", "source_sample_bits": 12,
        "target_format": "JPEG", "target_sample_bits": 8,
    }
    raw_to_jpeg = {
        "source_format": "RAW", "source_sample_bits": 14,
        "target_format": "JPEG", "target_sample_bits": 8,
    }
    h265_to_h264 = {"source_format": "H265", "target_format": "H264"}
    pcm16_to_pcm24 = {
        "source_format": "PCM_S16", "source_sample_bits": 16, "source_sample_rate": 44100,
        "target_format": "PCM_S24", "target_sample_bits": 24, "target_sample_rate": 48000,
    }
    exotic_audio = {
        "source_format": "PCM_S24", "source_sample_bits": 24, "source_sample_rate": 96000,
        "target_format": "PCM_S16", "target_sample_bits": 16, "target_sample_rate": 44100,
    }
    return [
        _pkg("PKG-0001", "T-01", "高优先级边坡裂缝照片A", "crack_photo", 1, 96, 300, 24, heic_to_jpeg_12_8),
        _pkg("PKG-0002", "T-01", "高优先级边坡裂缝照片B", "crack_photo", 1, 72, 340, 18, heic_to_jpeg_12_8),
        # PKG-0003 的第一次声明（revision 1，截止 420）；文件中还会追加 revision 2 修订声明。
        _pkg("PKG-0003", "T-01", "边坡裂缝照片C（补报修订）", "crack_photo", 1, 48, 420, 12,
             heic_to_jpeg_12_8, declared_at=100, revision=1),
        _pkg("PKG-0004", "T-02", "步道滑坡隐患视频", "video", 1, 180, 480, 45, h265_to_h264),
        _pkg("PKG-0005", "T-02", "步道巡检轨迹GPX", "track", 2, 24, 520, 2, None),
        _pkg("PKG-0006", "T-03", "裂缝位移测量CSV", "measurement", 2, 64, 560, 4, None),
        _pkg("PKG-0007", "T-03", "泉点流量采样音频", "audio", 2, 36, 620, 6, pcm16_to_pcm24),
        _pkg("PKG-0008", "T-04", "危岩体RAW影像包", "raw_photo", 1, 200, 700, 40, raw_to_jpeg,
             staging_need=250),
        _pkg("PKG-0009", "T-05", "北沟裂缝照片（超小站余量）", "crack_photo", 2, 120, 900, 30,
             heic_to_jpeg_12_8),
        _pkg("PKG-0010", "T-03", "96kHz特殊采样转换（无站支持）", "audio", 3, 30, 800, 6, exotic_audio),
        _pkg("PKG-0011", "T-05", "北沟大型影像暂存包", "raw_photo", 2, 150, 1200, 30, heic_to_jpeg_12_8),
        _pkg("PKG-0012", "T-06", "雨期弱链终端照片（窗口过短）", "crack_photo", 1, 60, 900, 3, None),
        _pkg("PKG-0013", "T-05", "低电量终端照片（电量不足）", "crack_photo", 2, 88, 980, 10, None),
        _pkg("PKG-0014", "T-05", "北沟常规轨迹", "track", 3, 40, 700, 2, None),
        _pkg("PKG-0015", "T-05", "北沟测量记录", "measurement", 3, 30, 760, 2, None),
        _pkg("PKG-0016", "T-05", "北沟照片（排程后小站耗尽）", "crack_photo", 2, 25, 820, 8, heic_to_jpeg_12_8),
        _pkg("PKG-0017", "T-07", "西沟裂缝照片（首选站恰好填满）", "crack_photo", 1, 40, 500, 10, heic_to_jpeg_12_8),
        _pkg("PKG-0018", "T-07", "西沟第二批照片（存储回退）", "crack_photo", 1, 30, 560, 8, heic_to_jpeg_12_8),
        _pkg("PKG-0019", "T-07", "西沟第三批照片（回退累计）", "crack_photo", 2, 50, 640, 12, heic_to_jpeg_12_8),
        _pkg("PKG-0020", "T-07", "西沟晚截止大包（跨窗口回退）", "crack_photo", 2, 120, 1500, 20, heic_to_jpeg_12_8),
    ]


def revised_pkg_0003() -> dict[str, Any]:
    row = dict(anchor_packages()[2])
    row["revision"] = 2
    row["declared_at"] = 112
    row["deadline"] = 620
    row["title"] = "边坡裂缝照片C（修订截止时刻）"
    return row


_FILLER_TEMPLATES = [
    {"kind": "crack_photo", "src": "HEIC", "sb": 12, "dst": "JPEG", "db": 8, "div": 6, "lo": 30, "hi": 150, "terms": ["T-01", "T-04", "T-07"]},
    {"kind": "photo", "src": "JPEG", "sb": 8, "dst": "JPEG", "db": 8, "div": 24, "lo": 20, "hi": 120, "terms": ["T-01", "T-02", "T-03", "T-05", "T-07"]},
    {"kind": "video", "src": "H265", "sb": None, "dst": "H264", "db": None, "div": 4, "lo": 80, "hi": 240, "terms": ["T-02"]},
    {"kind": "track", "src": "GPX", "sb": None, "dst": "GPX", "db": None, "div": 20, "lo": 5, "hi": 40, "terms": ["T-02", "T-03"]},
    {"kind": "measurement", "src": "CSV", "sb": None, "dst": "CSV", "db": None, "div": 20, "lo": 10, "hi": 80, "terms": ["T-02", "T-03", "T-05", "T-06"]},
    {"kind": "audio", "src": "PCM_S16", "sb": 16, "sr": 44100, "dst": "PCM_S24", "db": 24, "dr": 48000, "div": 12, "lo": 20, "hi": 90, "terms": ["T-03"]},
    {"kind": "raw_photo", "src": "RAW", "sb": 14, "dst": "JPEG", "db": 8, "div": 5, "lo": 60, "hi": 180, "terms": ["T-04"]},
]


def _random_extra_terminal(index: int, rng: DeterministicRng, bs_ids: list[str]) -> dict[str, Any]:
    tid = f"T-{index:02d}"
    codec_pool = ["JPEG", "PNG", "HEIC", "H264", "H265", "GPX", "CSV", "PCM_S16"]
    return {
        "terminal_id": tid, "name": f"扩展巡检终端 {index}", "model": "TrailTab-E",
        "storage_free": rng.randint(512, 4096), "battery": rng.randint(50, 120),
        "battery_drain_per_tick": rng.choice([1, 1, 2]),
        "codecs": rng.shuffle(codec_pool)[: rng.randint(3, len(codec_pool))],
        "base_stations": rng.shuffle(bs_ids)[: rng.randint(1, min(3, len(bs_ids)))],
    }


def _random_extra_station(index: int, rng: DeterministicRng, bs_ids: list[str]) -> dict[str, Any]:
    sid = f"EDGE-{index:02d}"
    serving = rng.shuffle(bs_ids)[: rng.randint(1, min(2, len(bs_ids)))]
    routes = [_route(bs, rng.randint(1, 2)) for bs in sorted(serving)]
    has_heic = rng.choice([True, True, False])
    rules = [_rule("H265", None, None, "H264", None, None), _rule("HEIC", 12, None, "JPEG", 8, None)]
    ingest = ["JPEG", "GPX", "CSV"]
    if has_heic:
        ingest.append("HEIC")
    if rng.choice([True, False]):
        ingest += ["H264", "H265"]
    return {
        "station_id": sid, "name": f"扩展边缘站 {index}",
        "storage_capacity": rng.randint(600, 1800), "storage_used": rng.randint(50, 500),
        "transcode_units": rng.randint(1, 3),
        "service_windows": [[0, rng.choice([1800, 2400])]],
        "ingest_codecs": ingest,
        "transcode_rules": rules if has_heic else [rules[0]],
        "sample_precisions": [8, 12] if has_heic else [8],
        "sample_rates": [],
        "serves_base_stations": routes,
        "revision": 1, "registered_at": 200 + index,
    }


def _random_events_for_terminal(terminal: dict[str, Any], count: int, rng: DeterministicRng, start_cursor: int) -> list[dict[str, Any]]:
    events = []
    cursor = start_cursor
    for i in range(count):
        online = cursor + rng.randint(20, 90)
        length = rng.randint(4, 14)
        events.append({
            "event_id": f"EV-{terminal['terminal_id']}-X{i + 1}",
            "terminal_id": terminal["terminal_id"],
            "base_station_id": rng.choice(terminal["base_stations"]),
            "online_at": online, "window_end": online + length,
            "link_rate": rng.randint(6, 18),
        })
        cursor = online + rng.randint(120, 260)
    return events


def generate_dataset(
    out_dir: str | Path,
    seed: int = 20261202,
    n_terminals: int = 7,
    n_stations: int = 7,
    n_packages: int = 26,
    events_per_terminal: int = 2,
) -> dict[str, Any]:
    """生成整套确定性输入文件，返回生成清单（同时写入 generation_manifest.json）。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = DeterministicRng(seed)

    all_terminals = anchor_terminals()
    all_stations = anchor_stations()
    all_events = anchor_events()
    all_packages = anchor_packages()

    # 参数小于锚点规模时按 ID 前缀裁剪，并保持引用完整。
    kept_terminals = all_terminals[: max(1, min(n_terminals, len(all_terminals)))] if n_terminals < len(all_terminals) else list(all_terminals)
    kept_terminal_ids = {t["terminal_id"] for t in kept_terminals}
    if n_terminals > len(all_terminals):
        for extra_index in range(len(all_terminals) + 1, n_terminals + 1):
            kept_terminals.append(_random_extra_terminal(extra_index, rng, ["BS-01", "BS-02", "BS-03", "BS-04", "BS-05"]))
    terminal_ids = [t["terminal_id"] for t in kept_terminals]

    kept_stations = all_stations[: max(1, min(n_stations, len(all_stations)))] if n_stations < len(all_stations) else list(all_stations)
    if n_stations > len(all_stations):
        bs_ids = ["BS-01", "BS-02", "BS-03", "BS-04", "BS-05"]
        for extra_index in range(len(all_stations) + 1, n_stations + 1):
            kept_stations.append(_random_extra_station(extra_index, rng, bs_ids))

    packages = [p for p in all_packages if p["terminal_id"] in kept_terminal_ids]
    events = [e for e in all_events if e["terminal_id"] in kept_terminal_ids]

    # events_per_terminal > 2 时为锚点终端追加随机事件；额外终端按参数生成。
    extra_event_count = max(0, events_per_terminal - 2)
    event_cursor = 900
    for terminal in kept_terminals:
        is_anchor = terminal["terminal_id"] in {f"T-{i:02d}" for i in range(1, 8)}
        if not is_anchor:
            events.extend(_random_events_for_terminal(terminal, events_per_terminal, rng, event_cursor))
            event_cursor += 1200
        elif extra_event_count:
            events.extend(_random_events_for_terminal(terminal, extra_event_count, rng, event_cursor))
            event_cursor += 900

    # 填充作业包直到达到 n_packages 个唯一包。
    next_pid = len(all_packages) + 1
    compatible_terms = {t["terminal_id"]: t for t in kept_terminals}
    while len(packages) < n_packages:
        template = rng.choice(_FILLER_TEMPLATES)
        candidates = [tid for tid in template["terms"] if tid in compatible_terms]
        if not candidates:
            template = _FILLER_TEMPLATES[1]
            candidates = [t["terminal_id"] for t in kept_terminals]
        terminal_id = rng.choice(candidates)
        size = rng.randint(template["lo"], template["hi"])
        conversion = {
            "source_format": template["src"],
            "target_format": template["dst"],
        }
        if template.get("sb") is not None:
            conversion["source_sample_bits"] = template["sb"]
            conversion["target_sample_bits"] = template["db"]
        if "sr" in template:
            conversion["source_sample_rate"] = template["sr"]
            conversion["target_sample_rate"] = template["dr"]
        if template["src"] == template["dst"] and template.get("sb") == template.get("db"):
            conversion = {"source_format": template["src"], "target_format": template["dst"]}
        tt = max(1, ceil_div(size, template["div"]))
        deadline = rng.randint(650, 1900)
        pid = f"PKG-{next_pid:04d}"
        next_pid += 1
        packages.append(_pkg(
            pid, terminal_id, f"填充{template['kind']}资料 {pid}", template["kind"],
            rng.randint(2, 3), size, deadline, tt, conversion,
            staging_need=size + (rng.randint(0, max(1, size // 4)) if rng.choice([True, False]) else 0),
            declared_at=rng.randint(60, 200), revision=1,
        ))
    if n_packages < len(packages):
        packages = packages[:n_packages]

    # 注入去重演练记录：PKG-0003 修订声明、EDGE-01 重复登记（仅在对应实体保留时）。
    package_records = list(packages)
    if any(p["package_id"] == "PKG-0003" for p in packages):
        package_records.append(revised_pkg_0003())
    station_records = list(kept_stations)
    if any(s["station_id"] == "EDGE-01" for s in kept_stations):
        station_records.append(duplicate_station_registration())

    events.sort(key=lambda e: (e["online_at"], e["event_id"]))

    write_json(out / "packages.json", {
        "schema_version": "1.0", "kind": "edgeops.packages",
        "seed": seed, "package_count_unique": len(packages),
        "packages": package_records,
    })
    write_json(out / "terminals.json", {
        "schema_version": "1.0", "kind": "edgeops.terminals",
        "seed": seed, "terminal_count": len(kept_terminals),
        "terminals": kept_terminals,
    })
    write_json(out / "stations.json", {
        "schema_version": "1.0", "kind": "edgeops.stations",
        "seed": seed, "station_count_unique": len(kept_stations),
        "stations": station_records,
    })
    write_json(out / "events.json", {
        "schema_version": "1.0", "kind": "edgeops.events",
        "seed": seed, "event_count": len(events),
        "events": events,
    })

    hashes = {name: sha256_file(out / name) for name in
              ("packages.json", "terminals.json", "stations.json", "events.json")}
    manifest = {
        "schema_version": "1.0", "generator": GENERATOR_ID,
        "seed": seed,
        "parameters": {
            "n_terminals": n_terminals,
            "n_stations": n_stations,
            "n_packages": n_packages,
            "events_per_terminal": events_per_terminal,
        },
        "counts": {
            "terminal_records": len(kept_terminals),
            "station_records": len(station_records),
            "station_unique": len(kept_stations),
            "package_records": len(package_records),
            "package_unique": len(packages),
            "events": len(events),
        },
        "file_sha256": hashes,
        "reproducibility": "相同 seed 与参数在任意工作目录重复运行，四个 JSON 与本清单逐字节一致（文件内不含时间戳/绝对路径）。",
    }
    write_json(out / "generation_manifest.json", manifest)
    return manifest
