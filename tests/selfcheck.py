"""确定性自检：人工构造演进样本核对兼容矩阵与拒绝依据，
再按多订阅方读版本比对消息适配结果与拒绝码一致性。

由 `python3 main.py selfcheck` 调用；返回失败项数。
"""

import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import main as app
from registry import VersionRejected
from registry.errors import (
    CFG_READ_VERSION_MISSING, CFG_VERSION_UNKNOWN,
    INCOMPAT_FIELD_DELETED, INCOMPAT_REQUIRED_ADDED,
    MSG_ENUM_INVALID, MSG_KEY_MISSING, MSG_REQUIRED_MISSING,
    MSG_TYPE_MISMATCH, MSG_VERSION_UNKNOWN,
    SCHEMA_MISSING_KEY, SCHEMA_REQUIRED_INCOMPLETE, RegistryError,
)
from registry.loader import load_topic_schema

_failures = [0]


def check(cond, label):
    if cond:
        print("  ok - %s" % label)
    else:
        _failures[0] += 1
        print("  FAIL - %s" % label)


def _write_tmp(obj):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    return path


def check_loader_errors():
    print("[1] 主题装载业务错误码")
    no_key = {"topic": "t_nokey", "version": 1, "fields": [
        {"name": "a", "type": "string", "required": True}]}
    try:
        load_topic_schema(_write_tmp(no_key))
        check(False, "缺少主键应终止装载")
    except RegistryError as err:
        check(err.code == SCHEMA_MISSING_KEY and err.topic == "t_nokey",
              "缺少主键 -> SCHEMA_MISSING_KEY 且带主题标识")

    no_required = {"topic": "t_noreq", "version": 1, "fields": [
        {"name": "id", "type": "string", "key": True}]}
    try:
        load_topic_schema(_write_tmp(no_required))
        check(False, "必填声明不完整应终止装载")
    except RegistryError as err:
        check(err.code == SCHEMA_REQUIRED_INCOMPLETE
              and err.path == "fields.id",
              "必填声明不完整 -> SCHEMA_REQUIRED_INCOMPLETE 且带字段路径")


def check_matrix():
    print("[2] 兼容矩阵五规则裁定")
    registry, rejected = app.build_registry()

    check(registry.effective_versions("vehicle_position") == [1, 2],
          "vehicle_position 生效版本为 [1, 2]（v3 被拒）")
    check(registry.effective_versions("signal_timing") == [1, 2, 3],
          "signal_timing 生效版本为 [1, 2, 3]")

    check(len(rejected) == 1, "恰好一个破坏性版本被拒绝")
    err = rejected[0]
    codes = {(v.code, v.path) for v in err.breaking}
    check((INCOMPAT_FIELD_DELETED, "fields.status") in codes,
          "v3 未声明删除必填字段 status -> INCOMPAT_FIELD_DELETED")
    check((INCOMPAT_REQUIRED_ADDED, "fields.driver_id") in codes,
          "v3 新增必填字段 driver_id -> INCOMPAT_REQUIRED_ADDED")

    entry = registry.matrix_entry("vehicle_position", 1, 2)
    check(entry is not None and not entry.breaking, "vp v1->v2 裁定兼容")
    rules = {v.rule for v in entry.verdicts}
    check("rename" in rules, "vp v1->v2 含字段改名裁定（speed_kmh->speed）")
    check("unit_conversion" in rules, "vp v1->v2 含显式单位换算裁定（lat/lon）")
    check("type_widening" in rules, "vp v1->v2 含类型拓宽裁定（int32->int64）")
    check("enum_superset" in rules, "vp v1->v2 含枚举超集裁定（DOOR_OPEN）")
    check("deletion" in rules, "vp v1->v2 含声明丢弃裁定（route_code）")
    check("added_optional" in rules, "vp v1->v2 含新增可选字段裁定（occupancy）")

    st = registry.matrix_entry("signal_timing", 1, 3)
    check(st is not None and not st.breaking, "st v1->v3 跨版本裁定兼容")

    return registry


def check_validation(result):
    print("[3] 消息校验与隔离")
    got = {}
    for entry in result["diag"].quarantine:
        for code in entry["codes"]:
            got.setdefault(entry["key"], set()).add(code.split(" ")[0])
    expected = {
        "BUS-103": {MSG_KEY_MISSING},
        "BUS-104": {MSG_TYPE_MISMATCH},
        "BUS-105": {MSG_ENUM_INVALID},
        "BUS-106": {MSG_REQUIRED_MISSING},
        "BUS-107": {MSG_VERSION_UNKNOWN},
        "SIG-04": {MSG_TYPE_MISMATCH},
    }
    for key, codes in expected.items():
        check(got.get(key) == codes,
              "消息 %s 拒绝码为 %s" % (key, sorted(codes)))
    check(len(result["diag"].quarantine) == len(expected),
          "隔离区恰好收容 %d 条非法消息" % len(expected))


def _find(result, subscriber, key):
    for item in result["adapted_log"]:
        if item["subscriber"] == subscriber and item["key"] == key:
            return item["fields"]
    return None


def check_adaptation(result):
    print("[4] 多订阅方读版本适配")
    fields = _find(result, "roadside_signal", "BUS-101")
    check(fields is not None, "roadside_signal 读到 BUS-101")
    if fields:
        check(fields.get("lat") == 28183456
              and fields.get("lon") == 112987654,
              "定点经纬度换算为微度整数（28.183456 -> 28183456）")
        check(fields.get("speed") == 42 and "speed_kmh" not in fields,
              "改名映射 speed_kmh -> speed")
        check("route_code" not in fields, "已删除字段 route_code 被丢弃")
        check("occupancy" not in fields, "缺失可选字段不静默补默认值")
    fields = _find(result, "bus_dispatch", "BUS-102")
    check(fields is not None, "bus_dispatch 读到 BUS-102")
    if fields:
        check(fields.get("lat") == 28.1835 and fields.get("lon") == 112.9877,
              "微度整数反向换算为定点经纬度")
        check(fields.get("speed_kmh") == 38 and "speed" not in fields,
              "反向改名 speed -> speed_kmh")
    fields = _find(result, "roadside_signal", "BUS-108")
    check(fields is not None and fields.get("lat") == 28184021,
          "28.184021 -> 28184021 确定性换算")
    fields = _find(result, "travel_info", "SIG-03")
    check(fields is not None, "travel_info 读到 SIG-03")
    if fields:
        check(fields.get("junction") == "岳麓大道/金星路"
              and "junction_id" not in fields,
              "junction_id 反向改名为 junction")
        check(fields.get("duration_ms") == 60000,
              "int64 读回 int32（范围内）")
        check("cycle_index" not in fields and "pedestrian" not in fields,
              "读版本没有的字段被丢弃")
    fields = _find(result, "roadside_signal", "SIG-02")
    check(fields is not None and fields.get("phase") == "FLASHING",
          "同版本直通读取")
    check(not result["read_rejections"], "三种订阅方组合下无不兼容读取")


def check_manifest(registry):
    print("[5] 适配清单与解码共用映射")
    from registry import build_mapping
    maps = build_mapping(registry.schema("vehicle_position", 1),
                         registry.schema("vehicle_position", 2))
    actions = {m.lineage: m.action for m in maps}
    check(actions.get("lat") == "convert", "lat 需要整数单位换算")
    check(actions.get("speed_kmh") == "rename",
          "speed_kmh 需要改名映射")
    check(actions.get("route_code") == "drop", "route_code 因删除被标记丢弃")
    check(actions.get("occupancy") == "missing",
          "occupancy 在写版本缺失（不补默认值）")


def check_rejection_stability():
    print("[6] 破坏性拒绝前后解析结果一致")
    registry, _ = app.build_registry(include_breaking=False)
    for item in app.load_subscribers()[:3]:
        registry.register_subscriber(item["name"], item["read_versions"])
    before = app.snapshot(app.run_pipeline(registry))
    versions_before = {
        t: registry.effective_versions(t) for t in app.TOPIC_CHAINS}

    schema_v3 = load_topic_schema(os.path.join(
        app.TOPICS_DIR, "vehicle_position.v3.json"))
    try:
        registry.submit(schema_v3)
        check(False, "v3 应被拒绝")
        return
    except VersionRejected:
        check(True, "v3 提交被判破坏性并拒绝")

    after = app.snapshot(app.run_pipeline(registry))
    check(before == after, "拒绝前后同一消息流的解析结果与拒绝码完全一致")
    check({t: registry.effective_versions(t) for t in app.TOPIC_CHAINS}
          == versions_before, "生效版本序列与读版本映射保持不变")
    lineage = registry.lineage("vehicle_position")
    rejected_records = [r for r in lineage if r["verdict"] == "NONE"]
    check(len(rejected_records) == 1
          and rejected_records[0]["version"] == 3
          and rejected_records[0]["breaking"],
          "谱系记录被拒版本 v3 及其不兼容依据")


def check_subscriber_configs():
    print("[7] 订阅方配置错误不影响其他订阅方")
    registry, _ = app.build_registry()
    registered, errors = app.register_subscribers(registry)
    check(registered == ["bus_dispatch", "roadside_signal", "travel_info"],
          "三种读版本组合全部登记成功")
    codes = [e.split(" ")[0] for e in errors]
    check(CFG_VERSION_UNKNOWN in codes, "指向不存在版本 -> CFG_VERSION_UNKNOWN")
    check(CFG_READ_VERSION_MISSING in codes,
          "读版本声明缺失 -> CFG_READ_VERSION_MISSING")
    check(all("subscriber=" in e for e in errors),
          "配置错误均带订阅方标识")
    check(len(registry.subscribers()) == 3,
          "配置错误不影响其他订阅方解析")


def run_all():
    check_loader_errors()
    registry = check_matrix()
    app.register_subscribers(registry)
    result = app.run_pipeline(registry)
    check_validation(result)
    check_adaptation(result)
    check_manifest(registry)
    check_rejection_stability()
    check_subscriber_configs()
    return _failures[0]
