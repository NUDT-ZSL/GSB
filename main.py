"""交通调度 Schema 注册与适配内核 —— 本地演示入口（仅标准库）。

用法：
    python3 main.py demo        # 完整演示：装载/矩阵/校验/适配/诊断
    python3 main.py matrix      # 仅打印字段级兼容矩阵
    python3 main.py manifest    # 仅打印跨版本读取适配清单
    python3 main.py selfcheck   # 确定性自检（验收断言），失败退出码非零

样本由 samples/generate_samples.py 以固定种子生成，已随仓库提供。
"""

import json
import os
import sys

from registry import (
    Diagnostics, SchemaRegistry, VersionRejected, adapt_message,
    build_mapping, load_topic_schema, render_manifest, validate_message,
)
from registry.errors import RegistryError

ROOT = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(ROOT, "samples")
TOPICS_DIR = os.path.join(SAMPLES, "topics")

TOPIC_CHAINS = {
    "vehicle_position": [1, 2, 3],
    "signal_timing": [1, 2, 3],
}


# ---------------- 注册中心构建 ----------------

def build_registry(include_breaking=True):
    """按提交顺序装载并提交全部主题版本。

    返回 (registry, rejected_versions)。破坏性版本被拒绝时
    注册中心状态保持不变。
    """
    registry = SchemaRegistry()
    rejected = []
    for topic, versions in TOPIC_CHAINS.items():
        for version in versions:
            if not include_breaking and (topic, version) == ("vehicle_position", 3):
                continue
            schema = load_topic_schema(
                os.path.join(TOPICS_DIR, "%s.v%d.json" % (topic, version)))
            try:
                registry.submit(schema)
            except VersionRejected as err:
                rejected.append(err)
    return registry, rejected


def load_subscribers():
    with open(os.path.join(SAMPLES, "subscribers.json"), encoding="utf-8") as fh:
        return json.load(fh)["subscribers"]


def register_subscribers(registry):
    """登记订阅方；配置错误被收集且不影响其他订阅方。"""
    registered, config_errors = [], []
    for item in load_subscribers():
        try:
            registry.register_subscriber(item["name"], item["read_versions"])
            registered.append(item["name"])
        except RegistryError as err:
            config_errors.append(err.render())
    return registered, config_errors


def load_messages():
    stream = []
    with open(os.path.join(SAMPLES, "messages.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                stream.append(json.loads(line))
    return stream


# ---------------- 消息处理流水线 ----------------

def run_pipeline(registry):
    """校验到达消息并按订阅方读版本适配。返回确定性结果快照。"""
    diag = Diagnostics()
    adapted_log = []     # (subscriber, topic, key, read_version, adapted)
    read_rejections = []
    subscribers = registry.subscribers()

    for raw in load_messages():
        message, rejections = validate_message(registry, raw)
        if message is None:
            diag.record_rejected(raw.get("topic"), raw.get("key"), rejections)
            continue
        diag.record_validated(message)
        for name, cfg in sorted(subscribers.items()):
            read_version = cfg.read_versions.get(message.topic)
            if read_version is None:
                continue
            adapted, errs = adapt_message(registry, message, read_version)
            diag.record_read(message.topic, name, message, errs is None)
            if errs is None:
                adapted_log.append({
                    "subscriber": name, "topic": message.topic,
                    "key": message.key, "logical_time": message.logical_time,
                    "read_version": read_version, "fields": adapted,
                })
            else:
                for err in errs:
                    err.subscriber = name
                    read_rejections.append(err)
    return {
        "diag": diag,
        "adapted_log": adapted_log,
        "read_rejections": read_rejections,
    }


def snapshot(result):
    """把流水线结果序列化为可比较的确定性快照。"""
    return json.dumps({
        "adapted": result["adapted_log"],
        "read_rejections": [r.render() for r in result["read_rejections"]],
        "quarantine": result["diag"].quarantine,
    }, ensure_ascii=False, sort_keys=True)


# ---------------- 演示输出 ----------------

def cmd_demo():
    print("== 1. 主题装载与统一类型模型 ==")
    registry, rejected = build_registry()
    for topic in TOPIC_CHAINS:
        for version in registry.effective_versions(topic):
            print(registry.schema(topic, version).describe())
    for err in rejected:
        print("拒绝装载: %s" % err.render())
        for v in err.breaking:
            print("  %s %s %s" % (v.code, v.path, v.reason))

    print("\n== 2. 字段级兼容矩阵 ==")
    _print_matrix(registry)

    print("\n== 3. 订阅方读版本登记 ==")
    registered, config_errors = register_subscribers(registry)
    for name in registered:
        print("登记成功 subscriber=%s" % name)
    for line in config_errors:
        print("配置错误: %s" % line)

    print("\n== 4. 消息校验与跨版本读取 ==")
    result = run_pipeline(registry)
    for item in result["adapted_log"]:
        print("适配 subscriber=%(subscriber)s topic=%(topic)s "
              "key=%(key)s t=%(logical_time)s read=v%(read_version)s "
              "fields=%(fields)s" % item)
    for err in result["read_rejections"]:
        print("读取拒绝: %s" % err.render())
    print("隔离区:")
    for entry in result["diag"].quarantine:
        for code in entry["codes"]:
            print("  %s" % code)

    print("\n== 5. 跨版本读取适配清单 ==")
    _print_manifests(registry)

    print("\n== 6. 聚合诊断与版本谱系 ==")
    for topic in TOPIC_CHAINS:
        print(result["diag"].render_topic_summary(topic))
    for line in result["diag"].render_subscriber_summary():
        print(line)
    for topic in TOPIC_CHAINS:
        print(result["diag"].render_lineage(registry, topic))


def _print_matrix(registry):
    for topic in TOPIC_CHAINS:
        versions = registry.effective_versions(topic)
        for frm in versions:
            for to in versions:
                if frm >= to:
                    continue
                print(registry.matrix_entry(topic, frm, to).render())


def _print_manifests(registry):
    subscribers = registry.subscribers()
    for topic in TOPIC_CHAINS:
        for write_version in registry.effective_versions(topic):
            targets = sorted({cfg.read_versions[topic]
                              for cfg in subscribers.values()
                              if topic in cfg.read_versions})
            for read_version in targets:
                maps = build_mapping(
                    registry.schema(topic, write_version),
                    registry.schema(topic, read_version))
                print(render_manifest(topic, write_version, read_version, maps))


def cmd_matrix():
    registry, _ = build_registry()
    _print_matrix(registry)


def cmd_manifest():
    registry, _ = build_registry()
    register_subscribers(registry)
    _print_manifests(registry)


# ---------------- 自检（验收断言） ----------------

def _expect(cond, label):
    if not cond:
        raise AssertionError(label)
    print("  ok - %s" % label)


def cmd_selfcheck():
    from tests.selfcheck import run_all
    failures = run_all()
    if failures:
        print("自检失败 %d 项" % failures)
        return 1
    print("自检全部通过")
    return 0


def main(argv):
    command = argv[1] if len(argv) > 1 else "demo"
    if command == "demo":
        cmd_demo()
        return 0
    if command == "matrix":
        cmd_matrix()
        return 0
    if command == "manifest":
        cmd_manifest()
        return 0
    if command == "selfcheck":
        return cmd_selfcheck()
    print("未知命令: %s（可选 demo/matrix/manifest/selfcheck）" % command)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
