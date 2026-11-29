"""统一类型模型：把多版本主题定义归一为同一套字段模型。"""

# 归一后的合法类型集合
CANONICAL_TYPES = frozenset([
    "string", "bool", "int32", "int64", "float64",
    "enum", "deg_fixed6", "microdeg_int",
])

# 自动类型拓宽（无需声明）：(旧类型, 新类型)
WIDENING = frozenset([
    ("int32", "int64"),
    ("int32", "float64"),
    ("int64", "float64"),
])

# 单位换算对（必须显式声明换算）：定点经纬度 <-> 微度整数
UNIT_PAIRS = frozenset([
    ("deg_fixed6", "microdeg_int"),
    ("microdeg_int", "deg_fixed6"),
])

# 微度整数换算因子：1 度 = 1_000_000 微度
MICRODEG_FACTOR = 1_000_000

INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1


class Field:
    """统一字段模型：来源版本、类型与约束。"""

    def __init__(self, name, type_, required, key=False,
                 enum_values=(), unit="", source_version=0, lineage=None):
        self.name = name
        self.type = type_
        self.required = required
        self.key = key
        self.enum_values = tuple(enum_values)
        self.unit = unit
        self.source_version = source_version
        # 血缘 id 跨版本稳定：改名时沿用旧字段血缘，用于跨版本字段映射
        self.lineage = lineage if lineage is not None else name

    def describe(self):
        flags = ["key"] if self.key else []
        flags.append("required" if self.required else "optional")
        if self.enum_values:
            flags.append("enum=%s" % "/".join(self.enum_values))
        if self.unit:
            flags.append("unit=%s" % self.unit)
        return "%s: %s [%s] (lineage=%s, since=v%d)" % (
            self.name, self.type, ", ".join(flags),
            self.lineage, self.source_version)

    def __repr__(self):
        return "Field(%s:%s)" % (self.name, self.type)


class TopicSchema:
    """一个主题的一个版本（含本次提交声明的演进元数据）。"""

    def __init__(self, topic, version, fields,
                 renames=None, unit_conversions=None, dropped=None):
        self.topic = topic
        self.version = version
        self.fields = list(fields)
        self.renames = dict(renames or {})            # 旧名 -> 新名
        self.unit_conversions = dict(unit_conversions or {})  # 字段 -> {from,to}
        self.dropped = list(dropped or [])            # 显式声明丢弃的可选字段

    def field_by_name(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        return None

    def field_by_lineage(self, lineage):
        for f in self.fields:
            if f.lineage == lineage:
                return f
        return None

    def key_fields(self):
        return [f for f in self.fields if f.key]

    def describe(self):
        lines = ["topic=%s version=v%d" % (self.topic, self.version)]
        for f in self.fields:
            lines.append("  " + f.describe())
        return "\n".join(lines)
