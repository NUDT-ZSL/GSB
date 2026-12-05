"""节点显存预算核算与装载过程模拟。

核算顺序按谱系由新到旧：谱系深度更大的版本优先，同深度按版本号
字典序保证确定性。装载会话额外模拟“某版本运行时加载失败后释放显存”，
释放出的余量进入可用池，后续版本可继续使用，不会被重复扣减。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .jsonio import read_json


def lineage_order(lineage: dict[str, str | None]) -> list[str]:
    """返回由新到旧的版本顺序（子版本先于父版本）。"""

    depth: dict[str, int] = {}

    def resolve(version: str, seen: frozenset[str] = frozenset()) -> int:
        if version in depth:
            return depth[version]
        parent = lineage.get(version)
        if parent is None or parent not in lineage or version in seen:
            depth[version] = 0
            return 0
        depth[version] = resolve(parent, seen | {version}) + 1
        return depth[version]

    for version in lineage:
        resolve(version)
    return sorted(lineage, key=lambda item: (-depth[item], item))


def plan_residency(
    loadable_versions: list[str],
    version_sizes: dict[str, int],
    lineage: dict[str, str | None],
    budget_bytes: int,
) -> dict:
    """基于可加载版本与预算计算最终驻留集合和装载顺序。"""

    candidate_lineage = {
        version: lineage.get(version) for version in loadable_versions
    }
    order = [
        version
        for version in lineage_order(candidate_lineage)
        if version in version_sizes
    ]
    used = 0
    load_order: list[dict] = []
    resident: list[str] = []
    non_resident: list[dict] = []

    for version in order:
        required = int(version_sizes[version])
        remaining = budget_bytes - used
        if required <= remaining:
            used += required
            resident.append(version)
            load_order.append(
                {
                    "version": version,
                    "required_bytes": required,
                    "remaining_before_bytes": remaining,
                    "remaining_after_bytes": budget_bytes - used,
                    "decision": "RESIDENT",
                }
            )
        else:
            non_resident.append(
                {
                    "version": version,
                    "required_bytes": required,
                    "remaining_bytes": remaining,
                    "shortfall_bytes": required - remaining,
                    "reason": "BUDGET_EXCEEDED",
                }
            )
            load_order.append(
                {
                    "version": version,
                    "required_bytes": required,
                    "remaining_before_bytes": remaining,
                    "remaining_after_bytes": remaining,
                    "decision": "NON_RESIDENT",
                }
            )

    return {
        "budget_bytes": int(budget_bytes),
        "used_bytes": used,
        "free_bytes": int(budget_bytes) - used,
        "lineage_load_order": order,
        "load_order": load_order,
        "resident_versions": resident,
        "non_resident_versions": non_resident,
    }


def budget_from_workspace(workspace: str | Path, budget_bytes: int | None = None) -> int:
    if budget_bytes is not None:
        return int(budget_bytes)
    return int(read_json(Path(workspace) / "budget.json")["budget_bytes"])


@dataclass
class LoadEvent:
    seq: int
    version: str
    event: str
    required_bytes: int
    used_bytes: int
    free_bytes: int
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "version": self.version,
            "event": self.event,
            "required_bytes": self.required_bytes,
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "detail": self.detail,
        }


class LoadSession:
    """带失败释放语义的装载会话。

    ``failure_predicate`` 仅由调用方以参数注入（例如边界样本），
    源码本身不内置任何失败路径。
    """

    def __init__(
        self,
        plan: dict,
        version_sizes: dict[str, int],
        failure_predicate: Callable[[str], bool] | None = None,
    ) -> None:
        self.budget_bytes = int(plan["budget_bytes"])
        self.used_bytes = 0
        self.resident: set[str] = set()
        self.failed: list[str] = []
        self.events: list[LoadEvent] = []
        self._charged: set[str] = set()
        self._version_sizes = version_sizes
        self._failure_predicate = failure_predicate or (lambda version: False)

    @property
    def free_bytes(self) -> int:
        return self.budget_bytes - self.used_bytes

    def _record(self, version: str, event: str, detail: str = "") -> None:
        required = int(self._version_sizes[version])
        self.events.append(
            LoadEvent(
                seq=len(self.events) + 1,
                version=version,
                event=event,
                required_bytes=required,
                used_bytes=self.used_bytes,
                free_bytes=self.free_bytes,
                detail=detail,
            )
        )

    def load(self, version: str) -> bool:
        required = int(self._version_sizes[version])
        if required > self.free_bytes:
            self._record(version, "REJECT_BUDGET", "剩余显存不足")
            return False
        self.used_bytes += required
        self._charged.add(version)
        self._record(version, "LOADED")
        if self._failure_predicate(version):
            self.failed.append(version)
            self.release(version, "INJECTED_LOAD_FAILURE")
            return False
        self.resident.add(version)
        self._record(version, "READY")
        return True

    def release(self, version: str, detail: str = "RELEASED") -> None:
        if version not in self._charged:
            return
        required = int(self._version_sizes[version])
        self.resident.discard(version)
        self._charged.discard(version)
        self.used_bytes = max(0, self.used_bytes - required)
        self._record(version, "RELEASED", detail)

    def snapshot(self) -> dict:
        return {
            "budget_bytes": self.budget_bytes,
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "resident_versions": sorted(self.resident),
            "failed_versions": list(self.failed),
            "events": [event.to_dict() for event in self.events],
        }


def simulate_lineage_loading(
    plan: dict,
    version_sizes: dict[str, int],
    failure_predicate: Callable[[str], bool] | None = None,
) -> dict:
    """按驻留计划的谱系顺序模拟装载，失败版本释放后继续后续版本。"""

    session = LoadSession(plan, version_sizes, failure_predicate)
    for item in plan["load_order"]:
        if item["decision"] == "RESIDENT":
            session.load(item["version"])
    return session.snapshot()
