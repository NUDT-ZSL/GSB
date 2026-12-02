"""业务错误码与装载异常。

所有装载一致性错误都携带稳定的错误码与编号定位，CLI 据此拒绝推演。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# 业务错误码 -> 中文说明
ERROR_CODES: dict[str, str] = {
    "E_JSON_PARSE": "JSON 文件无法解析",
    "E_FILE_MISSING": "必需的样本文件缺失",
    "E_SCHEMA_TYPE": "配置字段类型不符合约定",
    "E_DUP_MECHANISM": "机关编号重复",
    "E_MECH_ID_MISSING": "机关缺少编号",
    "E_MECH_DANGLING_DEP": "机关依赖指向不存在的机关",
    "E_COND_BAD": "条件表达式结构非法",
    "E_CLUE_DANGLING_REF": "机关条件引用了未登记的线索",
    "E_CLUE_DANGLING_GRANT": "机关授予了未登记的线索",
    "E_DUP_CLUE": "线索编号重复",
    "E_CLUE_ID_MISSING": "线索缺少编号",
    "E_CLUE_DANGLING_PREREQ": "线索前置指向不存在的线索",
    "E_CLUE_CYCLE": "线索前置关系成环",
    "E_DUP_SCENE": "场景编号重复",
    "E_SCENE_ID_MISSING": "场景缺少编号",
    "E_SCENE_DANGLING_ADJ": "场景邻接关系引用未登记场景",
    "E_DUP_OBJECT": "场景对象编号重复",
    "E_EVENT_DUP_STEP": "事件步号重复",
    "E_EVENT_STEP_ORDER": "事件步号必须从 1 开始连续",
    "E_EVENT_BAD_TYPE": "事件类型非法",
    "E_EVENT_UNREGISTERED_SCENE": "事件引用未登记场景",
    "E_EVENT_SCENE_NOT_ADJACENT": "移动事件的两个场景不邻接",
    "E_EVENT_UNREGISTERED_OBJECT": "事件引用未登记场景对象",
    "E_EVENT_UNREGISTERED_CLUE": "事件引用未登记线索",
    "E_ANIM_BAD": "动画定义结构非法",
    "E_ADJUSTMENT_BAD": "局部调整序列结构非法",
    "E_RECORD_MISSING": "增量推演缺少基线记录",
}


@dataclass
class LoadIssue:
    code: str
    message: str
    locator: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "locator": self.locator}


class LoadError(Exception):
    """装载一致性检查未通过，携带全部问题（不只第一个）。"""

    def __init__(self, issues: list[LoadIssue]):
        self.issues = issues
        super().__init__(f"装载检查失败：{len(issues)} 个问题")

    def to_dicts(self) -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in self.issues]


def issue(code: str, message: str | None = None, **locator: Any) -> LoadIssue:
    return LoadIssue(
        code=code,
        message=message or ERROR_CODES.get(code, code),
        locator=locator,
    )
