"""消息校验：按目标 Schema 校验主键、必填、类型与枚举取值。

非法消息输出带主题、消息键和字段定位的拒绝码并被隔离；
合法消息保留逻辑时刻与消息键用于后续汇总。
"""

from .errors import (
    MSG_ENUM_INVALID, MSG_KEY_MISSING, MSG_REQUIRED_MISSING,
    MSG_TYPE_MISMATCH, MSG_VERSION_UNKNOWN, Rejection,
)
from .model import INT32_MAX, INT32_MIN


class AcceptedMessage:
    """校验通过的合法消息。"""

    def __init__(self, topic, version, key, logical_time, fields):
        self.topic = topic
        self.version = version
        self.key = key
        self.logical_time = logical_time
        self.fields = dict(fields)

    def __repr__(self):
        return "AcceptedMessage(%s v%d key=%s t=%d)" % (
            self.topic, self.version, self.key, self.logical_time)


def _type_ok(canonical, value):
    if canonical == "string" or canonical == "enum":
        return isinstance(value, str)
    if canonical == "bool":
        return isinstance(value, bool)
    if canonical in ("int64", "microdeg_int"):
        return isinstance(value, int) and not isinstance(value, bool)
    if canonical == "int32":
        return isinstance(value, int) and not isinstance(value, bool) \
            and INT32_MIN <= value <= INT32_MAX
    if canonical in ("float64", "deg_fixed6"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return False


def validate_message(registry, raw):
    """校验一条到达消息。

    返回 (AcceptedMessage, None) 或 (None, [Rejection, ...])。
    raw 结构：{topic, version, key, logical_time, fields: {...}}
    """
    topic = raw.get("topic")
    version = raw.get("version")
    key = raw.get("key")
    logical_time = raw.get("logical_time", 0)
    fields = raw.get("fields") or {}

    schema = registry.schema(topic, version)
    if schema is None:
        return None, [Rejection(
            MSG_VERSION_UNKNOWN, topic, "version",
            "写版本 v%s 不在生效版本序列" % (version,), msg_key=key)]

    rejections = []
    for field in schema.fields:
        path = "fields.%s" % field.name
        present = field.name in fields and fields[field.name] is not None
        if field.key and not present:
            rejections.append(Rejection(
                MSG_KEY_MISSING, topic, path,
                "主键字段缺失", msg_key=key))
            continue
        if field.required and not present:
            rejections.append(Rejection(
                MSG_REQUIRED_MISSING, topic, path,
                "必填字段缺失", msg_key=key))
            continue
        if not present:
            continue
        value = fields[field.name]
        if not _type_ok(field.type, value):
            rejections.append(Rejection(
                MSG_TYPE_MISMATCH, topic, path,
                "期望类型 %s，实际值 %r" % (field.type, value), msg_key=key))
            continue
        if field.type == "enum" and value not in field.enum_values:
            rejections.append(Rejection(
                MSG_ENUM_INVALID, topic, path,
                "枚举取值 %r 不在合法集合 %s" % (value, list(field.enum_values)),
                msg_key=key))

    if rejections:
        return None, rejections
    return AcceptedMessage(topic, version, key, logical_time, fields), None
