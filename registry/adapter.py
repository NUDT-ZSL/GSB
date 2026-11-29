"""跨版本读取适配：改名映射、整数单位换算、删除字段标记丢弃。

适配清单（manifest）与实际适配解码使用同一份字段映射，
禁止静默补默认值。
"""

from .errors import (
    READ_FIELD_MISSING, READ_TYPE_CONFLICT, READ_VERSION_INCOMPATIBLE,
    Rejection,
)
from .model import INT32_MAX, INT32_MIN, MICRODEG_FACTOR, UNIT_PAIRS

# 字段映射动作
PASS = "pass"            # 同名同型，直接透传
RENAME = "rename"        # 需要改名映射
CONVERT = "convert"      # 需要整数单位换算
RENAME_CONVERT = "rename+convert"  # 改名且换算
WIDEN = "widen"          # 类型拓宽/收窄方向读取（带范围检查）
DROP = "drop"            # 因删除而被标记丢弃
MISSING = "missing"      # 读版本必填字段在写版本缺失


class FieldMap:
    """写版本 -> 读版本的单字段映射。"""

    def __init__(self, lineage, action, from_field=None, to_field=None):
        self.lineage = lineage
        self.action = action
        self.from_field = from_field
        self.to_field = to_field

    @property
    def path(self):
        name = self.to_field.name if self.to_field else (
            self.from_field.name if self.from_field else self.lineage)
        return "fields.%s" % name

    def render(self):
        src = self.from_field.name if self.from_field else "-"
        dst = self.to_field.name if self.to_field else "-"
        return "%-14s %-12s -> %-12s (%s)" % (
            self.action, src, dst, self.lineage)


def build_mapping(write_schema, read_schema):
    """构建写版本到读版本的字段映射（清单与解码共用）。"""
    maps = []
    for read_field in read_schema.fields:
        write_field = write_schema.field_by_lineage(read_field.lineage)
        if write_field is None:
            maps.append(FieldMap(read_field.lineage, MISSING, None, read_field))
            continue
        renamed = write_field.name != read_field.name
        converted = write_field.type != read_field.type and \
            (write_field.type, read_field.type) in UNIT_PAIRS
        if renamed and converted:
            action = RENAME_CONVERT
        elif renamed:
            action = RENAME
        elif converted:
            action = CONVERT
        elif write_field.type != read_field.type:
            action = WIDEN
        else:
            action = PASS
        maps.append(FieldMap(read_field.lineage, action, write_field, read_field))
    # 写版本有、读版本无的字段：因删除而被标记丢弃
    read_lineages = {f.lineage for f in read_schema.fields}
    for write_field in write_schema.fields:
        if write_field.lineage not in read_lineages:
            maps.append(FieldMap(write_field.lineage, DROP, write_field, None))
    return maps


def render_manifest(topic, write_version, read_version, maps):
    """跨版本读取适配清单：逐字段说明改名、换算与丢弃。"""
    lines = ["manifest topic=%s write=v%d read=v%d" % (
        topic, write_version, read_version)]
    for m in maps:
        lines.append("  " + m.render())
    return "\n".join(lines)


def _convert_value(from_type, to_type, value):
    """确定性单位换算：deg_fixed6 <-> microdeg_int。"""
    if from_type == "deg_fixed6" and to_type == "microdeg_int":
        return int(round(value * MICRODEG_FACTOR))
    if from_type == "microdeg_int" and to_type == "deg_fixed6":
        return value / MICRODEG_FACTOR
    return value


def adapt_message(registry, message, read_version):
    """把校验通过的消息适配为订阅方读版本字段。

    返回 (adapted_fields, None) 或 (None, [Rejection, ...])。
    不兼容时报告缺失字段或类型冲突的具体路径，不静默补默认值。
    """
    topic = message.topic
    write_version = message.version
    if not registry.is_compatible(topic, write_version, read_version):
        return None, [Rejection(
            READ_VERSION_INCOMPATIBLE, topic, "version",
            "写版本 v%d 与读版本 v%d 不兼容" % (write_version, read_version),
            msg_key=message.key)]

    write_schema = registry.schema(topic, write_version)
    read_schema = registry.schema(topic, read_version)
    maps = build_mapping(write_schema, read_schema)

    adapted = {}
    rejections = []
    for m in maps:
        if m.action == DROP:
            continue
        read_field = m.to_field
        if m.action == MISSING:
            if read_field.required or read_field.key:
                rejections.append(Rejection(
                    READ_FIELD_MISSING, topic, m.path,
                    "读版本必填字段在写版本 v%d 中缺失" % write_version,
                    msg_key=message.key))
            continue  # 可选缺失字段：不补默认值，直接缺省
        write_field = m.from_field
        if write_field.name not in message.fields:
            if read_field.required or read_field.key:
                rejections.append(Rejection(
                    READ_FIELD_MISSING, topic, m.path,
                    "消息缺少必填字段 %s" % write_field.name,
                    msg_key=message.key))
            continue
        value = message.fields[write_field.name]
        if m.action in (CONVERT, RENAME_CONVERT):
            value = _convert_value(write_field.type, read_field.type, value)
        elif m.action == WIDEN and read_field.type == "int32":
            # 从拓宽类型读回 int32：范围外拒绝而非静默截断
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if not (INT32_MIN <= value <= INT32_MAX):
                    rejections.append(Rejection(
                        READ_TYPE_CONFLICT, topic, m.path,
                        "值 %r 超出读版本 int32 范围" % (value,),
                        msg_key=message.key))
                    continue
        adapted[read_field.name] = value

    if rejections:
        return None, rejections
    return adapted, None
