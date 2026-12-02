"""固定种子样本生成器：产出遥测记录与报警事件混合的样本集。

同一配置重复运行产出完全相同的记录序列（仅依赖 random.Random(seed)
与字典插入序，不依赖时钟、网络或环境）。
"""

import json
import random

ALARM_LEVELS = ["WARN", "CRIT", "FATAL"]
ALARM_CODES = ["TEMP_HIGH", "TEMP_LOW", "PRESS_SURGE", "PRESS_DROP", "FLAME_OUT"]


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def generate_samples(cfg):
    """按配置生成记录列表，返回 dict 列表。"""
    rng = random.Random(cfg["seed"])
    start = cfg["time_start"]
    span = cfg["time_span_seconds"]
    points = [
        "%s-P%02d" % (zone, i)
        for zone in cfg["zones"]
        for i in range(cfg["points_per_zone"])
    ]
    zone_of = {p: p.split("-P")[0] for p in points}

    centers = [rng.randrange(start, start + span) for _ in range(cfg["cluster_count"])]

    def next_ts():
        if rng.random() < cfg["timestamp_clustering"]:
            center = centers[rng.randrange(len(centers))]
            ts = int(rng.gauss(center, cfg["cluster_spread_seconds"]))
        else:
            ts = rng.randrange(start, start + span)
        return _clamp(ts, start, start + span - 1)

    used = set()

    def alloc_key(point):
        ts = next_ts()
        while (point, ts) in used:
            ts += 1
            if ts >= start + span:
                ts = start
        used.add((point, ts))
        return ts

    # 重复度：以 duplication 概率从小的取值池中取值，制造可压缩重复
    temp_pool = [1440 + 5 * i for i in range(9)]
    press_pool = [12 + i for i in range(6)]

    telemetry = []
    for _ in range(cfg["telemetry_count"]):
        point = points[rng.randrange(len(points))]
        ts = alloc_key(point)
        if rng.random() < cfg["duplication"]:
            temp = float(temp_pool[rng.randrange(len(temp_pool))])
            pressure = float(press_pool[rng.randrange(len(press_pool))])
        else:
            temp = round(rng.uniform(1380.0, 1520.0), 2)
            pressure = round(rng.uniform(8.0, 20.0), 2)
        telemetry.append({
            "type": "telemetry",
            "zone": zone_of[point],
            "point": point,
            "ts": ts,
            "temp_c": temp,
            "pressure_pa": pressure,
        })

    alarms = []
    for i in range(cfg["alarm_count"]):
        point = points[rng.randrange(len(points))]
        ts = alloc_key(point)
        msg = "测点%s报警#%d" % (point, i)
        if cfg.get("embed_delimiter"):
            # 嵌入分隔样字符（\n 与 |），JSON 序列化后原始字节中无裸换行
            msg += "|详情见工单\n第二行:班前已现兆头"
        alarms.append({
            "type": "alarm",
            "zone": zone_of[point],
            "point": point,
            "ts": ts,
            "level": ALARM_LEVELS[rng.randrange(len(ALARM_LEVELS))],
            "code": ALARM_CODES[rng.randrange(len(ALARM_CODES))],
            "msg": msg,
        })

    mix = cfg.get("alarm_mix", "interleaved")
    if mix == "interleaved":
        records = telemetry + alarms
        rng.shuffle(records)
    elif mix == "bursty":
        records = list(telemetry)
        remaining = list(alarms)
        pos = 0
        while remaining:
            burst = remaining[: rng.randrange(1, 5)]
            remaining = remaining[len(burst):]
            pos = rng.randrange(pos, len(records) + 1)
            records[pos:pos] = burst
            pos += len(burst)
    elif mix == "tail":
        records = telemetry + alarms
    else:
        raise ValueError("unknown alarm_mix: %s" % mix)
    return records


def record_key(record):
    """记录键：测点号@整数时间戳。"""
    return "%s@%d" % (record["point"], record["ts"])


def serialize_record(record):
    return json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")


def write_samples(records, path):
    with open(path, "wb") as fh:
        for rec in records:
            fh.write(serialize_record(rec) + b"\n")


def read_samples(path):
    records = []
    with open(path, "rb") as fh:
        for line in fh:
            line = line.rstrip(b"\n")
            if line:
                records.append(json.loads(line.decode("utf-8")))
    return records
