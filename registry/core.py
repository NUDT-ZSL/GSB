"""Schema 注册中心内核：版本提交、兼容矩阵、谱系记录。

关键不变量：破坏性版本被拒绝时，既有生效版本、兼容矩阵与
订阅方读版本映射保持完全不变；被拒版本只进入谱系记录。
"""

from .compat import FULL, NONE, compute_pair
from .errors import (
    CFG_READ_VERSION_MISSING, CFG_TOPIC_UNKNOWN, CFG_VERSION_UNKNOWN,
    RegistryError,
)


class VersionRejected(RegistryError):
    """新版本被判为破坏性而拒绝；携带全部不兼容字段路径与原因。"""

    def __init__(self, topic, version, breaking_verdicts):
        self.breaking = list(breaking_verdicts)
        super().__init__(
            "VERSION_REJECTED", topic, None,
            "v%d 破坏性演进被拒绝：%d 处不兼容" % (version, len(self.breaking)),
            version=version)


class SubscriberConfig:
    """订阅方读版本声明。"""

    def __init__(self, subscriber, read_versions):
        self.subscriber = subscriber
        self.read_versions = dict(read_versions)  # topic -> version


class SchemaRegistry:
    def __init__(self):
        self._schemas = {}       # topic -> {version: TopicSchema}（仅生效版本）
        self._matrix = {}        # topic -> {(from,to): CompatEntry}
        self._lineage = {}       # topic -> [提交记录]
        self._subscribers = {}   # subscriber -> SubscriberConfig

    # ---------- 版本提交 ----------

    def submit(self, schema):
        """提交一个主题版本。返回 (accepted, entries)。

        首个版本直接生效；后续版本与既有各生效版本逐一计算兼容矩阵，
        任一破坏性裁定即整体拒绝且注册中心状态不变。
        """
        topic, version = schema.topic, schema.version
        versions = self._schemas.setdefault(topic, {})
        self._matrix.setdefault(topic, {})
        lineage = self._lineage.setdefault(topic, [])

        if version in versions:
            raise RegistryError("VERSION_DUPLICATE", topic, None,
                                "版本已生效", version=version)

        # 应用声明的改名：新字段继承旧字段血缘
        if versions:
            latest = versions[max(versions)]
            for old_name, new_name in schema.renames.items():
                old_field = latest.field_by_name(old_name)
                new_field = schema.field_by_name(new_name)
                if old_field is not None and new_field is not None:
                    new_field.lineage = old_field.lineage

        entries = []
        for old_version in sorted(versions):
            old = versions[old_version]
            entries.append(compute_pair(old, schema))   # 旧 -> 新（提交方向）

        breaking = []
        seen = set()
        for e in entries:
            for v in e.breaking_verdicts():
                sig = (v.code, v.path, v.reason)
                if sig not in seen:
                    seen.add(sig)
                    breaking.append(v)
        record = {
            "topic": topic, "version": version,
            "order": len(lineage) + 1,
        }
        if breaking:
            record["verdict"] = NONE
            record["breaking"] = [
                {"code": v.code, "path": v.path, "reason": v.reason}
                for v in breaking]
            lineage.append(record)
            raise VersionRejected(topic, version, breaking)

        # 全部兼容：写入生效版本与矩阵（读取方向共享同一裁定）
        versions[version] = schema
        for fwd in entries:
            self._matrix[topic][(fwd.from_version, fwd.to_version)] = fwd
            self._matrix[topic][(fwd.to_version, fwd.from_version)] = fwd.reverse()
        record["verdict"] = FULL
        record["breaking"] = []
        lineage.append(record)
        return True, entries

    # ---------- 查询 ----------

    def effective_versions(self, topic):
        return sorted(self._schemas.get(topic, {}))

    def schema(self, topic, version):
        return self._schemas.get(topic, {}).get(version)

    def matrix_entry(self, topic, from_version, to_version):
        if from_version == to_version:
            return None  # 同版本无需矩阵条目
        return self._matrix.get(topic, {}).get((from_version, to_version))

    def is_compatible(self, topic, from_version, to_version):
        if from_version == to_version:
            return from_version in self._schemas.get(topic, {})
        entry = self.matrix_entry(topic, from_version, to_version)
        return entry is not None and not entry.breaking

    def lineage(self, topic):
        return list(self._lineage.get(topic, []))

    # ---------- 订阅方读版本 ----------

    def register_subscriber(self, subscriber, read_versions):
        """登记订阅方读版本声明；配置错误抛出带订阅方标识的异常，
        不影响已登记的其他订阅方。"""
        for topic, version in read_versions.items():
            if topic not in self._schemas or not self._schemas[topic]:
                raise RegistryError(CFG_TOPIC_UNKNOWN, topic, None,
                                    "订阅主题未注册", subscriber=subscriber)
            if version is None:
                raise RegistryError(CFG_READ_VERSION_MISSING, topic, None,
                                    "读版本声明缺失", subscriber=subscriber)
            if version not in self._schemas[topic]:
                raise RegistryError(CFG_VERSION_UNKNOWN, topic, None,
                                    "读版本指向不存在版本",
                                    subscriber=subscriber, version=version)
        cfg = SubscriberConfig(subscriber, read_versions)
        self._subscribers[subscriber] = cfg
        return cfg

    def subscribers(self):
        return dict(self._subscribers)
