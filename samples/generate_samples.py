"""确定性样本生成器：固定种子生成三版本主题定义、订阅方读版本声明
与到达消息流。重复运行输出完全一致（仅标准库）。

用法：python3 samples/generate_samples.py
"""

import json
import os
import random

SEED = 20261129
HERE = os.path.dirname(os.path.abspath(__file__))
TOPIC_DIR = os.path.join(HERE, "topics")


def _write(name, obj):
    path = os.path.join(HERE, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def _write_topic(name, obj):
    path = os.path.join(TOPIC_DIR, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


# ---------------- 主题定义（人工构造的演进样本） ----------------

def vehicle_position_v1():
    return {
        "topic": "vehicle_position", "version": 1,
        "fields": [
            {"name": "vehicle_id", "type": "string", "required": True, "key": True},
            {"name": "lat", "type": "deg_fixed6", "required": True, "unit": "deg"},
            {"name": "lon", "type": "deg_fixed6", "required": True, "unit": "deg"},
            {"name": "speed_kmh", "type": "int32", "required": True},
            {"name": "status", "type": "enum", "required": True,
             "enum_values": ["STOPPED", "MOVING"]},
            {"name": "route_code", "type": "string", "required": False},
        ],
    }


def vehicle_position_v2():
    # 兼容演进：改名 + 显式单位换算 + 类型拓宽 + 枚举超集 + 声明丢弃可选字段
    return {
        "topic": "vehicle_position", "version": 2,
        "renames": {"speed_kmh": "speed"},
        "unit_conversions": {
            "lat": {"from": "deg_fixed6", "to": "microdeg_int"},
            "lon": {"from": "deg_fixed6", "to": "microdeg_int"},
        },
        "dropped": ["route_code"],
        "fields": [
            {"name": "vehicle_id", "type": "string", "required": True, "key": True},
            {"name": "lat", "type": "microdeg_int", "required": True, "unit": "microdeg"},
            {"name": "lon", "type": "microdeg_int", "required": True, "unit": "microdeg"},
            {"name": "speed", "type": "int64", "required": True},
            {"name": "status", "type": "enum", "required": True,
             "enum_values": ["STOPPED", "MOVING", "DOOR_OPEN"]},
            {"name": "occupancy", "type": "int32", "required": False},
        ],
    }


def vehicle_position_v3():
    # 破坏性演进：未声明删除必填字段 status，且新增必填字段 driver_id
    return {
        "topic": "vehicle_position", "version": 3,
        "fields": [
            {"name": "vehicle_id", "type": "string", "required": True, "key": True},
            {"name": "lat", "type": "microdeg_int", "required": True, "unit": "microdeg"},
            {"name": "lon", "type": "microdeg_int", "required": True, "unit": "microdeg"},
            {"name": "speed", "type": "int64", "required": True},
            {"name": "driver_id", "type": "string", "required": True},
            {"name": "occupancy", "type": "int32", "required": False},
        ],
    }


def signal_timing_v1():
    return {
        "topic": "signal_timing", "version": 1,
        "fields": [
            {"name": "signal_id", "type": "string", "required": True, "key": True},
            {"name": "junction", "type": "string", "required": True},
            {"name": "phase", "type": "enum", "required": True,
             "enum_values": ["RED", "YELLOW", "GREEN"]},
            {"name": "duration_ms", "type": "int32", "required": True},
        ],
    }


def signal_timing_v2():
    # 兼容演进：类型拓宽 + 枚举超集 + 新增可选字段
    return {
        "topic": "signal_timing", "version": 2,
        "fields": [
            {"name": "signal_id", "type": "string", "required": True, "key": True},
            {"name": "junction", "type": "string", "required": True},
            {"name": "phase", "type": "enum", "required": True,
             "enum_values": ["RED", "YELLOW", "GREEN", "FLASHING"]},
            {"name": "duration_ms", "type": "int64", "required": True},
            {"name": "cycle_index", "type": "int32", "required": False},
        ],
    }


def signal_timing_v3():
    # 兼容演进：声明改名 junction -> junction_id + 新增可选字段
    return {
        "topic": "signal_timing", "version": 3,
        "renames": {"junction": "junction_id"},
        "fields": [
            {"name": "signal_id", "type": "string", "required": True, "key": True},
            {"name": "junction_id", "type": "string", "required": True},
            {"name": "phase", "type": "enum", "required": True,
             "enum_values": ["RED", "YELLOW", "GREEN", "FLASHING"]},
            {"name": "duration_ms", "type": "int64", "required": True},
            {"name": "cycle_index", "type": "int32", "required": False},
            {"name": "pedestrian", "type": "bool", "required": False},
        ],
    }


# ---------------- 订阅方读版本声明（三种组合 + 两个配置错误样例） ----------------

def subscribers():
    return {
        "subscribers": [
            {"name": "bus_dispatch",
             "read_versions": {"vehicle_position": 1, "signal_timing": 3}},
            {"name": "roadside_signal",
             "read_versions": {"vehicle_position": 2, "signal_timing": 2}},
            {"name": "travel_info",
             "read_versions": {"vehicle_position": 2, "signal_timing": 1}},
            {"name": "legacy_portal",
             "read_versions": {"vehicle_position": 9, "signal_timing": 1}},
            {"name": "ghost_console",
             "read_versions": {"vehicle_position": None}},
        ],
    }


# ---------------- 到达消息流（种子确定性） ----------------

def messages():
    rng = random.Random(SEED)
    stream = []
    tick = [1000]

    def next_tick():
        tick[0] += rng.choice([1, 1, 2, 3])
        return tick[0]

    def msg(topic, version, key, fields):
        return {"topic": topic, "version": version, "key": key,
                "logical_time": next_tick(), "fields": fields}

    # 合法：v1 车辆位置（定点经纬度）
    stream.append(msg("vehicle_position", 1, "BUS-101", {
        "vehicle_id": "BUS-101", "lat": 28.183456, "lon": 112.987654,
        "speed_kmh": 42, "status": "MOVING", "route_code": "R7"}))
    # 合法：v2 车辆位置（微度整数、改名后 speed、枚举新值）
    stream.append(msg("vehicle_position", 2, "BUS-102", {
        "vehicle_id": "BUS-102", "lat": 28183500, "lon": 112987700,
        "speed": 38, "status": "DOOR_OPEN", "occupancy": 12}))
    # 非法：缺主键
    stream.append(msg("vehicle_position", 1, "BUS-103", {
        "lat": 28.2, "lon": 113.0, "speed_kmh": 10, "status": "STOPPED"}))
    # 非法：类型不匹配（lat 传了字符串）
    stream.append(msg("vehicle_position", 2, "BUS-104", {
        "vehicle_id": "BUS-104", "lat": "28.1835", "lon": 112987700,
        "speed": 20, "status": "MOVING"}))
    # 非法：枚举取值非法
    stream.append(msg("vehicle_position", 1, "BUS-105", {
        "vehicle_id": "BUS-105", "lat": 28.19, "lon": 112.99,
        "speed_kmh": 15, "status": "FLYING"}))
    # 非法：必填字段缺失（speed）
    stream.append(msg("vehicle_position", 2, "BUS-106", {
        "vehicle_id": "BUS-106", "lat": 28183600, "lon": 112987800,
        "status": "MOVING"}))
    # 非法：写版本 v3 已被拒绝，不在生效序列
    stream.append(msg("vehicle_position", 3, "BUS-107", {
        "vehicle_id": "BUS-107", "lat": 28183700, "lon": 112987900,
        "speed": 25, "driver_id": "D-9"}))
    # 合法：v1 车辆位置（读回 v2 需单位换算与改名）
    stream.append(msg("vehicle_position", 1, "BUS-108", {
        "vehicle_id": "BUS-108", "lat": 28.184021, "lon": 112.988001,
        "speed_kmh": 55, "status": "STOPPED", "route_code": "R9"}))

    # 合法：信号配时三个版本各一条
    stream.append(msg("signal_timing", 1, "SIG-01", {
        "signal_id": "SIG-01", "junction": "五一大道/芙蓉路",
        "phase": "GREEN", "duration_ms": 45000}))
    stream.append(msg("signal_timing", 2, "SIG-02", {
        "signal_id": "SIG-02", "junction": "解放路/蔡锷路",
        "phase": "FLASHING", "duration_ms": 3000, "cycle_index": 7}))
    stream.append(msg("signal_timing", 3, "SIG-03", {
        "signal_id": "SIG-03", "junction_id": "岳麓大道/金星路",
        "phase": "RED", "duration_ms": 60000, "cycle_index": 3,
        "pedestrian": True}))
    # 非法：duration_ms 类型不匹配
    stream.append(msg("signal_timing", 2, "SIG-04", {
        "signal_id": "SIG-04", "junction": "人民路/韶山路",
        "phase": "GREEN", "duration_ms": "45000"}))
    return stream


def main():
    os.makedirs(TOPIC_DIR, exist_ok=True)
    written = []
    for name, obj in [
        ("vehicle_position.v1.json", vehicle_position_v1()),
        ("vehicle_position.v2.json", vehicle_position_v2()),
        ("vehicle_position.v3.json", vehicle_position_v3()),
        ("signal_timing.v1.json", signal_timing_v1()),
        ("signal_timing.v2.json", signal_timing_v2()),
        ("signal_timing.v3.json", signal_timing_v3()),
    ]:
        written.append(_write_topic(name, obj))
    written.append(_write("subscribers.json", subscribers()))
    stream = messages()
    path = os.path.join(HERE, "messages.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for m in stream:
            fh.write(json.dumps(m, ensure_ascii=False, sort_keys=True) + "\n")
    written.append(path)
    print("seed=%d 生成 %d 个样本文件，%d 条消息" % (
        SEED, len(written), len(stream)))


if __name__ == "__main__":
    main()
