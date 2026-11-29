"""主题装载：从仓库内确定性样本读取版本定义并归一为统一类型模型。

缺少主键或必填声明不完整时抛出带主题标识与字段路径的业务错误码，
并终止该主题的装载。
"""

import json
import os

from .errors import (
    RegistryError, SCHEMA_FILE_INVALID, SCHEMA_MISSING_KEY,
    SCHEMA_REQUIRED_INCOMPLETE, SCHEMA_TYPE_UNKNOWN, SCHEMA_ENUM_INCOMPLETE,
)
from .model import CANONICAL_TYPES, Field, TopicSchema


def _load_field(topic, version, index, raw):
    path = "fields[%d]" % index
    if not isinstance(raw, dict):
        raise RegistryError(SCHEMA_FILE_INVALID, topic, path, "字段定义必须是对象")
    name = raw.get("name")
    if not name or not isinstance(name, str):
        raise RegistryError(SCHEMA_FILE_INVALID, topic, path, "字段缺少合法 name")
    path = "fields.%s" % name
    if "required" not in raw or not isinstance(raw["required"], bool):
        raise RegistryError(SCHEMA_REQUIRED_INCOMPLETE, topic, path,
                            "必填声明缺失或不是布尔值")
    type_ = raw.get("type")
    if type_ not in CANONICAL_TYPES:
        raise RegistryError(SCHEMA_TYPE_UNKNOWN, topic, path,
                            "无法归一的类型: %r" % (type_,))
    enum_values = raw.get("enum_values")
    if type_ == "enum":
        if not enum_values or not all(isinstance(v, str) for v in enum_values):
            raise RegistryError(SCHEMA_ENUM_INCOMPLETE, topic, path,
                                "枚举字段缺少取值表")
    elif enum_values is not None:
        raise RegistryError(SCHEMA_FILE_INVALID, topic, path,
                            "非枚举字段不允许携带 enum_values")
    return Field(
        name=name,
        type_=type_,
        required=raw["required"],
        key=bool(raw.get("key", False)),
        enum_values=enum_values or (),
        unit=raw.get("unit", ""),
        source_version=version,
    )


def load_topic_schema(path):
    """从 JSON 样本装载一个主题版本，返回归一后的 TopicSchema。"""
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    topic = raw.get("topic")
    version = raw.get("version")
    if not topic or not isinstance(version, int):
        raise RegistryError(SCHEMA_FILE_INVALID, topic, None,
                            "样本缺少 topic 或 version: %s" % os.path.basename(path))
    raw_fields = raw.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        raise RegistryError(SCHEMA_FILE_INVALID, topic, "fields",
                            "字段列表缺失或为空")
    fields = [_load_field(topic, version, i, f) for i, f in enumerate(raw_fields)]
    if not any(f.key for f in fields):
        raise RegistryError(SCHEMA_MISSING_KEY, topic, None,
                            "主题缺少主键字段，终止装载")
    return TopicSchema(
        topic=topic,
        version=version,
        fields=fields,
        renames=raw.get("renames"),
        unit_conversions=raw.get("unit_conversions"),
        dropped=raw.get("dropped"),
    )


def load_topic_chain(sample_dir, topic, versions):
    """按提交顺序装载同一主题的多个版本。"""
    chain = []
    for version in versions:
        path = os.path.join(sample_dir, "%s.v%d.json" % (topic, version))
        chain.append(load_topic_schema(path))
    return chain
