from __future__ import annotations

from typing import Any


class GuardRequestError(Exception):
    """A request cannot be adjudicated because its input is invalid."""

    def __init__(self, business_code: str, errors: list[dict[str, Any]], message: str):
        super().__init__(message)
        self.business_code = business_code
        self.errors = errors
        self.message = message

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "REJECTED",
            "business_code": self.business_code,
            "message": self.message,
            "errors": self.errors,
        }


class DependencyBrokenError(GuardRequestError):
    """The manifest dependency graph contains a cycle or dangling edge."""

    def __init__(self, topology: dict[str, Any]):
        errors: list[dict[str, Any]] = []
        for item in topology.get("dangling", []):
            errors.append(
                {
                    "code": "E_DANGLING_DEPENDENCY",
                    "layer_id": item["layer_id"],
                    "field": "depends_on",
                    "message": f"层 {item['layer_id']} 依赖不存在的层 {item['missing_dependency']}",
                    "missing_dependency": item["missing_dependency"],
                }
            )
        for cycle in topology.get("cycles", []):
            errors.append(
                {
                    "code": "E_DEPENDENCY_CYCLE",
                    "layer_id": cycle[0] if cycle else None,
                    "field": "depends_on",
                    "message": "检测到依赖环: " + " -> ".join(cycle + [cycle[0]] if cycle else []),
                    "cycle": cycle,
                }
            )
        super().__init__(
            "E_DEP_BROKEN",
            errors,
            "制品分层清单依赖图损坏，已拒绝该校验请求",
        )
        self.topology = topology
