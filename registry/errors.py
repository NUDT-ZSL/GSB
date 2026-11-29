"""业务错误码与拒绝码定义。

所有错误码均为确定性字符串常量，携带主题标识、字段路径、
消息键或订阅方标识等定位信息，便于集成工程师核对。
"""

# 主题装载阶段（业务错误码，终止该主题装载）
SCHEMA_MISSING_KEY = "SCHEMA_MISSING_KEY"
SCHEMA_REQUIRED_INCOMPLETE = "SCHEMA_REQUIRED_INCOMPLETE"
SCHEMA_TYPE_UNKNOWN = "SCHEMA_TYPE_UNKNOWN"
SCHEMA_ENUM_INCOMPLETE = "SCHEMA_ENUM_INCOMPLETE"
SCHEMA_FILE_INVALID = "SCHEMA_FILE_INVALID"

# 兼容裁定阶段（破坏性演进拒绝码）
INCOMPAT_FIELD_DELETED = "INCOMPAT_FIELD_DELETED"
INCOMPAT_TYPE_NARROW = "INCOMPAT_TYPE_NARROW"
INCOMPAT_UNIT_UNDECLARED = "INCOMPAT_UNIT_UNDECLARED"
INCOMPAT_ENUM_SHRINK = "INCOMPAT_ENUM_SHRINK"
INCOMPAT_REQUIRED_CHANGED = "INCOMPAT_REQUIRED_CHANGED"
INCOMPAT_REQUIRED_ADDED = "INCOMPAT_REQUIRED_ADDED"

# 消息校验阶段（消息拒绝码，消息被隔离）
MSG_VERSION_UNKNOWN = "MSG_VERSION_UNKNOWN"
MSG_KEY_MISSING = "MSG_KEY_MISSING"
MSG_REQUIRED_MISSING = "MSG_REQUIRED_MISSING"
MSG_TYPE_MISMATCH = "MSG_TYPE_MISMATCH"
MSG_ENUM_INVALID = "MSG_ENUM_INVALID"

# 跨版本读取阶段（读取拒绝码）
READ_FIELD_MISSING = "READ_FIELD_MISSING"
READ_TYPE_CONFLICT = "READ_TYPE_CONFLICT"
READ_VERSION_INCOMPATIBLE = "READ_VERSION_INCOMPATIBLE"

# 订阅方配置阶段（配置错误码，不影响其他订阅方）
CFG_READ_VERSION_MISSING = "CFG_READ_VERSION_MISSING"
CFG_VERSION_UNKNOWN = "CFG_VERSION_UNKNOWN"
CFG_TOPIC_UNKNOWN = "CFG_TOPIC_UNKNOWN"


class RegistryError(Exception):
    """带业务错误码的注册中心异常。"""

    def __init__(self, code, topic=None, path=None, message="", **locator):
        self.code = code
        self.topic = topic
        self.path = path
        self.locator = locator
        super().__init__(self.render(message))

    def render(self, message=""):
        parts = [self.code]
        if self.topic:
            parts.append("topic=%s" % self.topic)
        if self.path:
            parts.append("path=%s" % self.path)
        for key in sorted(self.locator):
            parts.append("%s=%s" % (key, self.locator[key]))
        if message:
            parts.append(message)
        return " ".join(parts)


class Rejection:
    """一条确定性的拒绝记录（消息校验或跨版本读取）。"""

    def __init__(self, code, topic, path, reason, msg_key=None, subscriber=None):
        self.code = code
        self.topic = topic
        self.path = path
        self.reason = reason
        self.msg_key = msg_key
        self.subscriber = subscriber

    def render(self):
        parts = [self.code, "topic=%s" % self.topic]
        if self.msg_key is not None:
            parts.append("key=%s" % self.msg_key)
        if self.subscriber is not None:
            parts.append("subscriber=%s" % self.subscriber)
        parts.append("path=%s" % self.path)
        parts.append(self.reason)
        return " ".join(parts)

    def __repr__(self):
        return self.render()
