"""Business errors with stable codes and JSON-path locations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    path: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code} at {self.path}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "path": self.path,
            "message": self.message,
            "detail": self.detail,
        }


def missing(path: str, field_name: str) -> BusinessError:
    child = f"{path}.{field_name}" if path != "$" else f"$.{field_name}"
    return BusinessError("E_MISSING_FIELD", child, f"缺少必填字段 {field_name}")


def invalid_type(path: str, expected: str, actual: Any) -> BusinessError:
    return BusinessError(
        "E_INVALID_TYPE",
        path,
        f"字段类型应为 {expected}",
        {"actual_type": type(actual).__name__},
    )


def out_of_range(path: str, value: Any, minimum: Any, maximum: Any) -> BusinessError:
    return BusinessError(
        "E_PARAM_OUT_OF_RANGE",
        path,
        f"参数 {value!r} 超出允许范围 [{minimum!r}, {maximum!r}]",
        {"value": value, "min": minimum, "max": maximum},
    )


def unknown_ref(path: str, ref: Any, expected: str = "已声明对象") -> BusinessError:
    return BusinessError(
        "E_UNKNOWN_REF",
        path,
        f"引用 {ref!r} 不存在，期望为{expected}",
        {"ref": ref},
    )


def duplicate_id(path: str, value: str) -> BusinessError:
    return BusinessError(
        "E_DUPLICATE_ID",
        path,
        f"标识符 {value!r} 重复",
        {"id": value},
    )
