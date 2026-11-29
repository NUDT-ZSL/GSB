"""确定性整数队列节点。

所有报文计数、缓冲占用、服务量均为整数；服务顺序为 FIFO。
同一时隙内先按健康分折算有效服务速率，再接纳到达，缓冲不足按仪器标识
升序确定性拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Batch:
    instrument_id: str
    qty: int
    enqueue_slot: int


class QueueNode:
    def __init__(self, node_id: str, node_type: str, buffer_cap: int, service_rate: int):
        self.node_id = node_id
        self.node_type = node_type
        self.buffer_cap = buffer_cap
        self.service_rate = service_rate
        self.queue: list[Batch] = []
        self.occupancy = 0
        self.backlog_since: int | None = None

    def reset(self) -> None:
        self.queue.clear()
        self.occupancy = 0
        self.backlog_since = None

    def effective_rate(self, health: int | None) -> int:
        """按链路健康分（0-100）折算有效服务速率，整数向下取整。"""
        if health is None:
            return self.service_rate
        return (self.service_rate * max(0, min(100, int(health)))) // 100

    def step(self, slot, arrivals, health, drain=False):
        """推进一个逻辑时隙。

        arrivals: [(instrument_id, qty)]，qty 为非负整数。
        返回该时隙账本 dict 与被拒绝明细、已服务明细。
        """
        arrivals = sorted(arrivals, key=lambda item: item[0])
        arrival_total = sum(qty for _, qty in arrivals)
        capacity = self.effective_rate(None if drain else health)

        # 1) 接纳到达，受缓冲上限约束。
        free = self.buffer_cap - self.occupancy
        accepted_total = 0
        rejected = []
        for instrument_id, qty in arrivals:
            if qty <= 0:
                continue
            take = min(qty, free)
            if take > 0:
                self.queue.append(Batch(instrument_id, take, slot))
                self.occupancy += take
                free -= take
                accepted_total += take
            if qty - take > 0:
                rejected.append((instrument_id, qty - take))

        # 2) FIFO 服务。
        serve_budget = capacity
        served = []
        served_total = 0
        while serve_budget > 0 and self.queue:
            head = self.queue[0]
            take = min(head.qty, serve_budget)
            head.qty -= take
            serve_budget -= take
            served_total += take
            self.occupancy -= take
            if head.qty == 0:
                self.queue.pop(0)
            if take > 0:
                served.append((head.instrument_id, take, head.enqueue_slot))

        # 3) 积压区间记账：占用>0 即存在跨时隙积压。
        if self.occupancy > 0 and self.backlog_since is None:
            self.backlog_since = slot
        if self.occupancy == 0:
            self.backlog_since = None

        rejected_total = sum(qty for _, qty in rejected)
        waits = [slot - enqueue for _, qty, enqueue in served for _ in range(qty)]
        avg_delay = sum(waits) // len(waits) if waits else 0
        max_delay = max(waits) if waits else 0

        account = {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "slot": slot,
            "arrival": arrival_total,
            "accepted": accepted_total,
            "rejected": rejected_total,
            "served": served_total,
            "occupancy": self.occupancy,
            "effective_rate": capacity,
            "avg_delay": avg_delay,
            "max_delay": max_delay,
            "backlog": self.occupancy > 0,
            "backlog_since": self.backlog_since,
            "drain": drain,
        }
        return account, rejected, served

