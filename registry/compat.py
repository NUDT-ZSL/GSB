"""字段级兼容矩阵：对同主题两个版本按五项规则逐一裁定。

五项规则：新增可选字段、类型拓宽（定点经纬度到微度整数须显式声明换算）、
枚举超集、字段删除、字段改名。裁定区分向前（旧读新）与向后（新读旧）。
"""

from .errors import (
    INCOMPAT_ENUM_SHRINK, INCOMPAT_FIELD_DELETED, INCOMPAT_REQUIRED_ADDED,
    INCOMPAT_REQUIRED_CHANGED, INCOMPAT_TYPE_NARROW, INCOMPAT_UNIT_UNDECLARED,
)
from .model import UNIT_PAIRS, WIDENING

# 兼容方向
FULL = "FULL"            # 向前向后均兼容
BACKWARD = "BACKWARD"    # 仅向后（新版本能读旧数据）
FORWARD = "FORWARD"      # 仅向前（旧版本能读新数据）
NONE = "NONE"            # 破坏性，必须拒绝


class FieldVerdict:
    """单字段裁定记录。"""

    def __init__(self, path, rule, code=None, reason=""):
        self.path = path
        self.rule = rule
        self.code = code          # None 表示兼容，否则为破坏性错误码
        self.reason = reason

    @property
    def breaking(self):
        return self.code is not None

    def render(self):
        if self.breaking:
            return "%s %s %s" % (self.code, self.path, self.reason)
        return "OK(%s) %s %s" % (self.rule, self.path, self.reason)


class CompatEntry:
    """一对版本间的兼容矩阵条目。"""

    def __init__(self, topic, from_version, to_version):
        self.topic = topic
        self.from_version = from_version
        self.to_version = to_version
        self.verdicts = []

    @property
    def breaking(self):
        return any(v.breaking for v in self.verdicts)

    @property
    def verdict(self):
        return NONE if self.breaking else FULL

    def breaking_verdicts(self):
        return [v for v in self.verdicts if v.breaking]

    def render(self):
        lines = ["matrix %s v%d -> v%d : %s" % (
            self.topic, self.from_version, self.to_version, self.verdict)]
        for v in self.verdicts:
            lines.append("  " + v.render())
        return "\n".join(lines)

    def reverse(self):
        """读取方向的反向视图：共享同一份字段级裁定，
        演化规则只沿提交方向裁定一次。"""
        entry = CompatEntry(self.topic, self.to_version, self.from_version)
        entry.verdicts = self.verdicts
        return entry


def _path(field_name):
    return "fields.%s" % field_name


def compute_pair(old, new):
    """计算 old -> new 的字段级兼容条目。

    old/new 为 TopicSchema；字段按血缘 id 对齐（改名后血缘不变）。
    """
    entry = CompatEntry(old.topic, old.version, new.version)

    for old_field in old.fields:
        new_field = new.field_by_lineage(old_field.lineage)
        path = _path(old_field.name)
        if new_field is None:
            declared = old_field.name in new.dropped
            if declared and not old_field.required and not old_field.key:
                entry.verdicts.append(FieldVerdict(
                    path, "deletion",
                    reason="可选字段 %s 经声明显式丢弃" % old_field.name))
            else:
                entry.verdicts.append(FieldVerdict(
                    path, "deletion", code=INCOMPAT_FIELD_DELETED,
                    reason="字段被删除且未声明丢弃（或为主键/必填）"))
            continue

        renamed = new_field.name != old_field.name
        rule = "rename" if renamed else "equal"
        if renamed:
            entry.verdicts.append(FieldVerdict(
                _path(new_field.name), "rename",
                reason="字段改名 %s -> %s（已声明，血缘 %s 不变）" % (
                    old_field.name, new_field.name, old_field.lineage)))

        if old_field.required != new_field.required or old_field.key != new_field.key:
            entry.verdicts.append(FieldVerdict(
                path, rule, code=INCOMPAT_REQUIRED_CHANGED,
                reason="必填/主键约束发生变更"))
            continue

        old_type, new_type = old_field.type, new_field.type
        if old_type == new_type:
            if old_type == "enum":
                old_set = set(old_field.enum_values)
                new_set = set(new_field.enum_values)
                if not new_set >= old_set:
                    entry.verdicts.append(FieldVerdict(
                        path, rule, code=INCOMPAT_ENUM_SHRINK,
                        reason="枚举取值 %s 不是 %s 的超集" % (
                            sorted(new_set), sorted(old_set))))
                elif new_set > old_set:
                    entry.verdicts.append(FieldVerdict(
                        path, "enum_superset",
                        reason="枚举新增取值 %s" % sorted(new_set - old_set)))
                else:
                    entry.verdicts.append(FieldVerdict(
                        path, rule, reason="类型与枚举一致"))
            else:
                entry.verdicts.append(FieldVerdict(path, rule, reason="类型一致"))
            continue

        if (old_type, new_type) in WIDENING:
            entry.verdicts.append(FieldVerdict(
                path, "type_widening",
                reason="类型拓宽 %s -> %s" % (old_type, new_type)))
            continue

        if (old_type, new_type) in UNIT_PAIRS:
            declared = new.unit_conversions.get(new_field.name)
            if declared and declared.get("from") == old_type \
                    and declared.get("to") == new_type:
                entry.verdicts.append(FieldVerdict(
                    path, "unit_conversion",
                    reason="单位换算已声明 %s -> %s" % (old_type, new_type)))
            else:
                entry.verdicts.append(FieldVerdict(
                    path, rule, code=INCOMPAT_UNIT_UNDECLARED,
                    reason="定点经纬度到微度整数须显式声明换算"))
            continue

        entry.verdicts.append(FieldVerdict(
            path, rule, code=INCOMPAT_TYPE_NARROW,
            reason="类型变更 %s -> %s 不属于允许的拓宽或声明换算" % (
                old_type, new_type)))

    old_lineages = {f.lineage for f in old.fields}
    for new_field in new.fields:
        if new_field.lineage in old_lineages:
            continue
        path = _path(new_field.name)
        if new_field.required or new_field.key:
            entry.verdicts.append(FieldVerdict(
                path, "addition", code=INCOMPAT_REQUIRED_ADDED,
                reason="新增字段为必填/主键，旧版本无法供给"))
        else:
            entry.verdicts.append(FieldVerdict(
                path, "added_optional",
                reason="新增可选字段 %s" % new_field.name))

    return entry
