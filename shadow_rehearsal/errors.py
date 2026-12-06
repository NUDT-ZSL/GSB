"""业务错误类型。"""

from __future__ import annotations

from typing import Any, Optional


class RehearsalError(Exception):
    """程序业务错误基类。"""

    business_code = "E_REHEARSAL"

    def to_dict(self) -> dict[str, Any]:
        return {
            "business_code": self.business_code,
            "message": str(self),
        }


class SchemaError(RehearsalError):
    """样本结构非法：父子关系、限位区间或灯幕参数校验失败。

    输出固定业务码 ``E_SCHEMA``，并指出关节编号（灯幕级错误可为 None）
    与出错字段名，便于调度员直接定位。
    """

    business_code = "E_SCHEMA"

    def __init__(
        self,
        message: str,
        *,
        joint_id: Optional[str] = None,
        field: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.joint_id = joint_id
        self.field = field

    def to_dict(self) -> dict[str, Any]:
        return {
            "business_code": self.business_code,
            "joint_id": self.joint_id,
            "field": self.field,
            "message": str(self),
        }
