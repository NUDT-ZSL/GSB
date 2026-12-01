"""行锁管理器：维护每个行资源的持锁集合与 FIFO 等待队列。

锁兼容性：
- S（共享锁）与 S 兼容；
- X（排他锁）与任何锁都冲突；
- 同一事务对同一行的重复加锁视为可重入，S->X 视为升级。

本模块只维护锁状态与判定，不推进逻辑时钟；事件与等待时长由 scheduler 负责。
"""

from __future__ import annotations

from typing import Any


class RowLockManager:
    def __init__(self) -> None:
        # resource key -> [(txn_id, mode)]
        self.holders: dict[str, list[tuple[str, str]]] = {}
        # resource key -> [{"txn_id","mode","since_ms"}]，FIFO
        self.wait_queues: dict[str, list[dict[str, Any]]] = {}

    def _holders(self, resource: str) -> list[tuple[str, str]]:
        return self.holders.setdefault(resource, [])

    def _queue(self, resource: str) -> list[dict[str, Any]]:
        return self.wait_queues.setdefault(resource, [])

    @staticmethod
    def conflicts(request_mode: str, holder_mode: str) -> bool:
        return request_mode == "X" or holder_mode == "X"

    def conflicting_holders(
        self, resource: str, mode: str, txn_id: str
    ) -> list[tuple[str, str]]:
        """返回与本次请求冲突的其他事务持锁者（保持持锁顺序）。"""
        result: list[tuple[str, str]] = []
        for holder_txn, holder_mode in self._holders(resource):
            if holder_txn == txn_id:
                continue
            if self.conflicts(mode, holder_mode):
                result.append((holder_txn, holder_mode))
        return result

    def acquire(
        self, resource: str, txn_id: str, mode: str, now_ms: int
    ) -> tuple[str, list[tuple[str, str]]]:
        """尝试加锁。

        返回 ``(verdict, blockers)``，verdict 为 ``GRANTED`` 或 ``BLOCKED``。
        BLOCKED 时请求进入该行 FIFO 等待队列。
        """
        holders = self._holders(resource)

        for index, (holder_txn, holder_mode) in enumerate(holders):
            if holder_txn != txn_id:
                continue
            if holder_mode == "X" or mode == "S":
                # 已持 X（任意重入）或请求 S 且自身持 S：直接成功
                return "GRANTED", []
            # 自身持 S、请求 X：锁升级
            holders[index] = (txn_id, "X")
            return "GRANTED", []

        blockers = self.conflicting_holders(resource, mode, txn_id)
        if blockers:
            queue = self._queue(resource)
            if not any(waiter["txn_id"] == txn_id for waiter in queue):
                queue.append(
                    {"txn_id": txn_id, "mode": mode, "since_ms": int(now_ms)}
                )
            return "BLOCKED", blockers

        holders.append((txn_id, mode))
        return "GRANTED", []

    def grant_next(self, resource: str) -> dict[str, Any] | None:
        """按 FIFO 尝试授予队首等待者；队首仍冲突则停止（不跳过队首）。"""
        queue = self._queue(resource)
        if not queue:
            return None
        waiter = queue[0]
        blockers = self.conflicting_holders(resource, waiter["mode"], waiter["txn_id"])
        if blockers:
            return None
        queue.pop(0)
        self._holders(resource).append((waiter["txn_id"], waiter["mode"]))
        return waiter

    def drain(self, resource: str, now_ms: int) -> list[dict[str, Any]]:
        """释放锁后调用：连续授予可兼容的等待者，返回本次授予的等待记录。"""
        granted: list[dict[str, Any]] = []
        while True:
            waiter = self.grant_next(resource)
            if waiter is None:
                break
            granted.append(waiter)
        return granted

    def remove_holders_of(self, txn_id: str) -> list[str]:
        """移除某事务持有的全部行锁，返回实际释放的资源 key 列表。"""
        released: list[str] = []
        for resource, holders in list(self.holders.items()):
            remaining = [(tid, mode) for tid, mode in holders if tid != txn_id]
            if len(remaining) != len(holders):
                self.holders[resource] = remaining
                released.append(resource)
        return released

    def remove_waiter(self, txn_id: str) -> None:
        """事务被强制回滚时，从所有等待队列中移除其排队请求。"""
        for queue in self.wait_queues.values():
            queue[:] = [waiter for waiter in queue if waiter["txn_id"] != txn_id]

    def snapshot(self) -> dict[str, Any]:
        return {
            "holders": {
                resource: [{"txn_id": tid, "mode": mode} for tid, mode in holders]
                for resource, holders in self.holders.items()
                if holders
            },
            "wait_queues": {
                resource: list(queue)
                for resource, queue in self.wait_queues.items()
                if queue
            },
        }
