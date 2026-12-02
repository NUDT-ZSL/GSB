"""按预约归属与时间窗的事件溯源配额账本。

每轮准入评估对每个候选任务产生一条临时预占（``hold``）：
- 准入成功：hold 随后转为 ``debit``（占用分钟计入 used，预占释放），
  即“每次准入对额度的扣减”；
- 本轮被挤出（容量/配额不足或排名靠后未获资源）：hold 立即 ``release``，
  记录“被挤出任务的额度释放时刻”（逻辑时刻 = 本轮裁决时刻）。

账本只追加、不改写；``balance_at(t)`` 重放 ``time <= t`` 的全部条目即可
在任意逻辑时刻复核各预约窗口的已用 / 预占 / 剩余额度。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import QuotaSpec


@dataclass
class LedgerEntry:
    seq: int
    time: int
    kind: str  # config | hold | debit | release
    reservation_id: str
    window_id: str
    spec_id: str
    task_id: str | None
    amount_min: int
    delta_used: int
    delta_held: int
    reason: str
    schema_version: int | None = None
    revision: int | None = None

    def to_row(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "time": self.time,
            "kind": self.kind,
            "reservation_id": self.reservation_id,
            "window_id": self.window_id,
            "spec_id": self.spec_id,
            "task_id": self.task_id,
            "amount_min": self.amount_min,
            "delta_used": self.delta_used,
            "delta_held": self.delta_held,
            "reason": self.reason,
            "schema_version": self.schema_version,
            "revision": self.revision,
        }


class QuotaLedger:
    def __init__(self) -> None:
        self.entries: list[LedgerEntry] = []
        self._used: dict[tuple[str, str], int] = {}
        self._held: dict[tuple[str, str], int] = {}
        self._limit: dict[tuple[str, str], int] = {}
        self._dim: dict[tuple[str, str], dict[str, str]] = {}
        self._seq = 0

    # -- 配置（配额声明版本生效）------------------------------------------
    def apply_spec(self, spec: QuotaSpec, time: int) -> LedgerEntry:
        key = spec.spec_key
        self._limit[key] = spec.limit_min
        self._dim[key] = {
            "reservation_id": spec.reservation_id,
            "window_id": spec.window_id,
            "spec_id": spec.spec_id,
            "window_start": str(spec.window_start),
            "window_end": str(spec.window_end),
        }
        return self._append(
            time=time, kind="config", reservation_id=spec.reservation_id,
            window_id=spec.window_id, spec_id=spec.spec_id, task_id=None,
            amount_min=spec.limit_min, delta_used=0, delta_held=0,
            reason=f"配额声明生效 {spec.doc_id} r{spec.revision} schema-v{spec.schema_version} "
                   f"limit={spec.limit_min}min",
            schema_version=spec.schema_version, revision=spec.revision,
        )

    # -- 逐候选评估的预占 / 扣减 / 释放 -----------------------------------
    def place_hold(self, time: int, spec: QuotaSpec, task_id: str, duration: int,
                   reason: str) -> LedgerEntry:
        key = spec.spec_key
        self._held[key] = self._held.get(key, 0) + duration
        return self._append(
            time=time, kind="hold", reservation_id=spec.reservation_id,
            window_id=spec.window_id, spec_id=spec.spec_id, task_id=task_id,
            amount_min=duration, delta_used=0, delta_held=+duration, reason=reason,
            schema_version=spec.schema_version, revision=spec.revision,
        )

    def convert_to_debit(self, time: int, spec: QuotaSpec, task_id: str, duration: int,
                         instrument_id: str) -> LedgerEntry:
        key = spec.spec_key
        self._used[key] = self._used.get(key, 0) + duration
        self._held[key] = max(0, self._held.get(key, 0) - duration)
        return self._append(
            time=time, kind="debit", reservation_id=spec.reservation_id,
            window_id=spec.window_id, spec_id=spec.spec_id, task_id=task_id,
            amount_min=duration, delta_used=+duration, delta_held=-duration,
            reason=f"准入扣减：分配仪器 {instrument_id}，占用 {duration} 分钟",
            schema_version=spec.schema_version, revision=spec.revision,
        )

    def release_squeezed(self, time: int, spec: QuotaSpec | None, task_id: str, duration: int,
                        reason: str) -> LedgerEntry:
        if spec is None:
            return self._append(
                time=time, kind="release", reservation_id="-", window_id="-", spec_id="-",
                task_id=task_id, amount_min=duration, delta_used=0, delta_held=0,
                reason=f"被挤出本轮准入且无覆盖配额窗：{reason}",
            )
        key = spec.spec_key
        self._held[key] = max(0, self._held.get(key, 0) - duration)
        return self._append(
            time=time, kind="release", reservation_id=spec.reservation_id,
            window_id=spec.window_id, spec_id=spec.spec_id, task_id=task_id,
            amount_min=duration, delta_used=0, delta_held=-duration,
            reason=f"被挤出本轮准入，释放评估预占 {duration} 分钟：{reason}",
            schema_version=spec.schema_version, revision=spec.revision,
        )

    # -- 查询 --------------------------------------------------------------
    def used_now(self, spec: QuotaSpec) -> int:
        return self._used.get(spec.spec_key, 0)

    def held_now(self, spec: QuotaSpec) -> int:
        return self._held.get(spec.spec_key, 0)

    def can_afford(self, spec: QuotaSpec, duration: int) -> bool:
        return self._used.get(spec.spec_key, 0) + duration <= self._limit.get(spec.spec_key, spec.limit_min)

    def balance_at(self, at_time: int) -> dict[str, dict[str, Any]]:
        """重放 ``time <= at_time`` 的全部条目，返回每个配额键的余额。"""
        return replay_balances(self.entries, at_time)


    def final_accounts(self) -> list[dict[str, Any]]:
        balances = self.balance_at(10**12)
        return [balances[key] for key in sorted(balances)]

    def entries_for_task(self, task_id: str) -> list[LedgerEntry]:
        return [e for e in self.entries if e.task_id == task_id]

    def to_rows(self) -> list[dict[str, Any]]:
        return [e.to_row() for e in self.entries]

    def _append(self, **kwargs: Any) -> LedgerEntry:
        self._seq += 1
        entry = LedgerEntry(seq=self._seq, **kwargs)
        self.entries.append(entry)
        return entry


def write_ledger_csv(path: str, ledger: QuotaLedger) -> None:
    import csv
    import pathlib

    columns = ["seq", "time", "kind", "reservation_id", "window_id", "spec_id",
               "task_id", "amount_min", "delta_used", "delta_held", "reason",
               "schema_version", "revision"]
    with pathlib.Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in ledger.to_rows():
            writer.writerow(row)


def replay_balances(entries: list[LedgerEntry], at_time: int) -> dict[str, dict[str, Any]]:
    """纯函数：重放账本条目到指定逻辑时刻，返回每个预约窗口余额。"""
    used: dict[tuple[str, str], int] = {}
    held: dict[tuple[str, str], int] = {}
    limit: dict[tuple[str, str], int] = {}
    for entry in entries:
        if entry.time > at_time:
            continue
        key = (entry.reservation_id, entry.window_id)
        if entry.kind == "config":
            limit[key] = entry.amount_min
        else:
            used[key] = used.get(key, 0) + entry.delta_used
            held[key] = held.get(key, 0) + entry.delta_held
    result: dict[str, dict[str, Any]] = {}
    for key in sorted(set(used) | set(held) | set(limit)):
        u = used.get(key, 0)
        h = held.get(key, 0)
        lim = limit.get(key, 0)
        result[f"{key[0]}|{key[1]}"] = {
            "reservation_id": key[0],
            "window_id": key[1],
            "limit_min": lim,
            "used_min": u,
            "held_min": h,
            "remaining_min": lim - u - h if lim else None,
        }
    return result
