"""固定种子的异构日志样本生成器（纯标准库，可离线复跑）。

生成内容覆盖：

* 8 台装置、两种字段布局、毫秒整数/带时区文本两种时间格式
* 同一事件的跨装置不同措辞、以及格式相近但语义不同的消息对
* 注入的已知异常段落（冷却系统附近的油温突变 + 邻近装置联动）
* 时间戳/设备/等级三类解析失败行

同时输出 injection_manifest.json，给出注入事件的已知答案用于验收。
"""

import json
import os
import random

from .config import BUCKET_MS, LAYOUT_TLE, device_by_id

BASE_TS_MS = 1_700_000_000_000

# 每个概念两套自然措辞，占位符在生成时填随机变量
WORDINGS = {
    "oil_temp_high": [
        "oil temperature high value <NUM> celsius on unit <NUM>",
        "oil temp overheated reached <NUM> celsius unit <NUM> sensor <HEX>",
    ],
    "oil_level_low": [
        "oil level low value <NUM> percent on unit <NUM>",
        "oil level dropping to <NUM> percent unit <NUM>",
    ],
    "oil_sensor_drift": [
        "oil temperature sensor drift detected value <NUM> on unit <NUM>",
        "oil temperature sensor drift value <NUM> celsius high on unit <NUM>",
    ],
    "sf6_pressure_low": [
        "sf6 pressure low value <NUM> mpa on unit <NUM>",
        "sf6 pressure dropping to <NUM> mpa unit <NUM>",
    ],
    "breaker_trip": [
        "breaker trip operation open unit <NUM> code <HEX>",
        "breaker tripped operation opened on unit <NUM> code <HEX>",
    ],
    "cooling_fan_fault": [
        "cooling fan fault abnormal speed <NUM> rpm unit <NUM>",
        "cooler fan failure stopped speed <NUM> rpm unit <NUM>",
    ],
    "routine_inspection": [
        "inspection routine periodic cycle scan from <IP> unit <NUM>",
        "inspection routine periodic cycle scan host <IP> unit <NUM>",
    ],
    "communication_loss": [
        "communication link heartbeat lost from <IP> unit <NUM>",
        "comm link heart-beat timeout disconnect <IP> unit <NUM>",
    ],
}

CONCEPT_DEVICES = {
    "oil_temp_high": ["D01", "D02", "D03", "D04"],
    "oil_level_low": ["D02", "D03"],
    "oil_sensor_drift": ["D02", "D03"],
    "sf6_pressure_low": ["D07"],
    "breaker_trip": ["D06"],
    "cooling_fan_fault": ["D04", "D05"],
    "routine_inspection": ["D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08"],
    "communication_loss": ["D08", "D03"],
}

DEFAULT_LEVEL = {
    "oil_temp_high": "WARN",
    "oil_level_low": "MINOR",
    "oil_sensor_drift": "WARN",
    "sf6_pressure_low": "MINOR",
    "breaker_trip": "MAJOR",
    "cooling_fan_fault": "WARN",
    "routine_inspection": "INFO",
    "communication_loss": "WARN",
}

# 用于模板分合边界人工核对的固定消息对（同概念应合、不同概念应分）
SCRIPTED_PAIRS = [
    ("D01", "oil_temp_high",
     "oil temperature high value 78 celsius on unit 2",
     "oil temp overheated reached 81 celsius unit 2 sensor 0xA1B2"),
    ("D02", "oil_level_low",
     "oil level low value 22 percent on unit 1",
     "oil level dropping to 19 percent unit 1"),
    ("D03", "oil_sensor_drift",
     "oil temperature sensor drift detected value 5 on unit 3",
     "oil temperature sensor drift value 6 celsius high on unit 3"),
    ("D08", "communication_loss",
     'communication link heartbeat lost from 10.10.2.8 unit 1',
     'comm link heart-beat timeout disconnect 10.10.2.9 unit 1'),
]

BAD_LINES = [
    "170000000000x | INFO | D01 | broken timestamp line",
    "2023-11-14T22:13:20Z | WARN | DEV-99-99 | unknown device line",
    "0000000000000003 | UNKNOWN | D03 | unknown level line",
    "only one field",
]


def _fill_message(rng, template):
    message = template
    while "<NUM>" in message:
        message = message.replace("<NUM>", str(rng.randint(1, 99)), 1)
    while "<HEX>" in message:
        message = message.replace("<HEX>", "0x" + "".join(
            rng.choice("0123456789ABCDEF") for _ in range(4)), 1)
    while "<IP>" in message:
        message = message.replace(
            "<IP>",
            f"10.{rng.randint(0, 9)}.{rng.randint(0, 9)}.{rng.randint(1, 254)}",
            1,
        )
    return message


def _render(rng, ts_ms, device_id, concept_id, message, level=None):
    device = device_by_id(device_id)
    severity = level or DEFAULT_LEVEL[concept_id]
    if device["layout"] == LAYOUT_TLE:
        device_alias = device["hex"]
        ts_text = _iso_text(ts_ms)
        return f"{ts_text} | {severity} | {device_alias} | {message}"
    device_alias = device["seg"]
    return f"{device_alias} | {message} | {severity} | {ts_ms}"


def _iso_text(ts_ms):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _make_record(rng, ts_ms, device_id, concept_id, wording_index, level=None,
                 tag=None):
    message = _fill_message(rng, WORDINGS[concept_id][wording_index])
    line = _render(rng, ts_ms, device_id, concept_id, message, level)
    return {
        "ts_ms": ts_ms,
        "device_id": device_id,
        "concept_id": concept_id,
        "wording_index": wording_index,
        "level": level or DEFAULT_LEVEL[concept_id],
        "message": message,
        "line": line,
        "tag": tag,
    }


def generate(seed, count, out_dir, burst_count=None):
    """生成样本日志与已知答案清单，返回输出文件路径。"""
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)
    burst_count = burst_count or max(6, count // 25)

    # 背景事件：约每 6 秒一条，概念与装置、措辞均随机
    background = []
    ts_cursor = BASE_TS_MS
    concepts = list(WORDINGS.keys())
    target_background = count - 12 - burst_count
    while len(background) < target_background:
        ts_cursor += rng.randint(3_000, 9_000)
        concept_id = rng.choices(
            concepts,
            weights=[10, 7, 4, 5, 4, 7, 18, 6],
            k=1,
        )[0]
        device_id = rng.choice(CONCEPT_DEVICES[concept_id])
        wording_index = rng.randint(0, 1)
        background.append(_make_record(
            rng, ts_cursor, device_id, concept_id, wording_index))

    # 注入异常段：D04 油温突变，D03/D05 邻近联动，全部落在 1 个时间桶内
    burst_center = BASE_TS_MS + int((count / max(1, target_background)) *
                                    (ts_cursor - BASE_TS_MS) * 0.6)
    burst_center = max(BASE_TS_MS + 2 * BUCKET_MS,
                       min(burst_center, ts_cursor - 3 * BUCKET_MS))
    burst_records = []
    burst_ts = burst_center
    for index in range(burst_count):
        # 控制在最大事件间隔内，保证注入事件可被同一条序列完整串起
        burst_ts += rng.randint(2_000, 4_000)
        if index % 3 == 2:
            device_id = rng.choice(["D03", "D05"])
            concept_id = (
                "cooling_fan_fault" if device_id == "D05" else "oil_temp_high"
            )
            level = "MAJOR"
        else:
            device_id = "D04"
            concept_id = "oil_temp_high"
            level = "MAJOR" if index % 4 == 0 else "WARN"
        burst_records.append(_make_record(
            rng, burst_ts, device_id, concept_id, rng.randint(0, 1),
            level=level, tag="injected_burst"))

    # 边界消息对：同概念双措辞（应合并）与格式相近语义不同（应拆分）
    scripted_records = []
    pair_ts = ts_cursor + BUCKET_MS
    for device_id, concept_id, first, second in SCRIPTED_PAIRS:
        for message in (first, second):
            pair_ts += 20_000
            line = _render(rng, pair_ts, device_id, concept_id, message)
            scripted_records.append({
                "ts_ms": pair_ts,
                "device_id": device_id,
                "concept_id": concept_id,
                "wording_index": 0,
                "level": DEFAULT_LEVEL[concept_id],
                "message": message,
                "line": line,
                "tag": "boundary_pair",
            })

    good_records = sorted(
        background + burst_records + scripted_records,
        key=lambda item: (item["ts_ms"], item["line"]),
    )[:count]

    # 4 条坏行固定在文件头部，行号可逐行定位
    lines = list(BAD_LINES)
    manifest_records = []
    for record in good_records:
        lines.append(record["line"])
    for index, record in enumerate(good_records, start=1):
        manifest_records.append({
            "line_no": len(BAD_LINES) + index,
            "ts_ms": record["ts_ms"],
            "device_id": record["device_id"],
            "concept_id": record["concept_id"],
            "tag": record["tag"] or "background",
        })

    log_path = os.path.join(out_dir, "sample.log")
    manifest_path = os.path.join(out_dir, "injection_manifest.json")
    with open(log_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")

    manifest = {
        "seed": seed,
        "requested_count": count,
        "good_line_count": len(good_records),
        "bad_line_count": len(BAD_LINES),
        "burst": {
            "device_id": "D04",
            "concept_id": "oil_temp_high",
            "bucket_index": burst_center // BUCKET_MS,
            "burst_count": burst_count,
            "event_lines": [item["line_no"] for item in manifest_records
                            if item["tag"] == "injected_burst"],
            "devices": sorted({item["device_id"] for item in burst_records}),
        },
        "boundary_pairs": [
            {"device_id": device_id, "concept_id": concept_id,
             "messages": [first, second]}
            for device_id, concept_id, first, second in SCRIPTED_PAIRS
        ],
        "expected_bad_lines": [
            {"line_no": index + 1, "field": field, "raw_line": line}
            for index, (line, field) in enumerate(zip(
                BAD_LINES,
                ["timestamp", "device", "level", "_line"],
            ))
        ],
        "records": manifest_records,
    }
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return log_path, manifest_path
