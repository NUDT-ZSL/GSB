"""逐轮调度裁决引擎。

确定性语义（模拟与审计共用同一条代码路径）：

每个逻辑时刻（轮次）按固定次序推进——
1. 应用配额变更；
2. 处理在途槽位的投递完成/失败；
3. 新到达消息入组队列；
4. 处理抢占与重排队声明（先抢占、后重排队，均在本时刻投递之前）；
5. 按公平配额信用选择组并把消息投入空闲槽位；
6. 记录积压水位快照。

组间选择只依据配额信用（加权公平），优先级仅决定组内次序，
因此任何组的送达份额都不可能靠无条件优先权取得。
"""

from __future__ import annotations

import csv
import heapq
import json
import random
import tempfile
from array import array
from collections import deque
from dataclasses import dataclass

from .db import BatchWriter, init_db, open_db
from .model import (
    CATEGORY_CODE,
    CAP_FACTOR,
    F_CONFIG,
    F_CONFIG_EVENTS,
    F_GROUPS,
    F_MESSAGES,
    SCALE,
    STARVE_K,
    STATE_DELIVERED,
    STATE_INFLIGHT,
    STATE_PENDING,
    STATE_QUEUED,
    STATE_NAME,
    index_to_message_id,
    message_id_to_index,
    order_key,
)


# ---------------------------------------------------------------- 输入加载


@dataclass
class InputData:
    n_messages: int
    n_groups: int
    slots: int
    categories: array
    group_of: array
    priorities: array
    arrival_ticks: array
    payloads: array
    arrival_flat: array  # 按到达时刻排序的消息下标扁平数组
    arrival_offsets: array  # 每个到达时刻在 arrival_flat 中的起止偏移
    tick_span: int
    base_weights: list[int]
    tiers: list[str]
    quota_events: dict[int, list[tuple]]  # tick -> [(group, new_weight)]
    config: dict


def load_inputs(in_dir: str) -> InputData:
    with open(f"{in_dir}/{F_CONFIG}") as fh:
        config = json.load(fh)
    slots = int(config["slots"])

    base_weights: list[int] = []
    tiers: list[str] = []
    with open(f"{in_dir}/{F_GROUPS}", newline="") as fh:
        for row in csv.DictReader(fh):
            base_weights.append(int(row["quota_weight"]))
            tiers.append(row["quota_tier"])
    n_groups = len(base_weights)

    quota_events: dict[int, list[tuple]] = {}
    try:
        with open(f"{in_dir}/{F_CONFIG_EVENTS}", newline="") as fh:
            for row in csv.DictReader(fh):
                quota_events.setdefault(int(row["tick"]), []).append(
                    (int(row["group_id"]), int(row["new_quota_weight"]))
                )
    except FileNotFoundError:
        pass

    categories = array("B")
    group_of = array("B")
    priorities = array("B")
    arrival_ticks = array("I")
    payloads = array("Q")
    max_tick = 0
    with open(f"{in_dir}/{F_MESSAGES}", newline="") as fh:
        reader = csv.reader(fh)
        next(reader, None)  # 跳过表头
        for row in reader:
            categories.append(CATEGORY_CODE[row[1]])
            group_of.append(int(row[2]))
            priorities.append(int(row[3]))
            tick = int(row[4])
            arrival_ticks.append(tick)
            payloads.append(int(row[5]))
            max_tick = max(max_tick, tick)
    n_messages = len(categories)

    # 扁平到达表：先统计每时刻数量得偏移，再按偏移回填，整体两个紧凑 array
    tick_span = max_tick + 1
    counts = array("I", [0]) * tick_span
    for idx in range(n_messages):
        counts[arrival_ticks[idx]] += 1
    offsets = array("I", [0]) * (tick_span + 1)
    running = 0
    for tick in range(tick_span):
        running += counts[tick]
        offsets[tick + 1] = running
    arrival_flat = array("I", [0]) * n_messages
    cursor = array("I", offsets[:-1])
    for idx in range(n_messages):
        tick = arrival_ticks[idx]
        arrival_flat[cursor[tick]] = idx
        cursor[tick] += 1

    return InputData(
        n_messages=n_messages,
        n_groups=n_groups,
        slots=slots,
        categories=categories,
        group_of=group_of,
        priorities=priorities,
        arrival_ticks=arrival_ticks,
        payloads=payloads,
        arrival_flat=arrival_flat,
        arrival_offsets=offsets,
        tick_span=tick_span,
        base_weights=base_weights,
        tiers=tiers,
        quota_events=quota_events,
        config=config,
    )


def _load_csv_rows(path: str) -> list[dict]:
    try:
        with open(path, newline="") as fh:
            return list(csv.DictReader(fh))
    except FileNotFoundError:
        return []


# ---------------------------------------------------------------- 引擎


class Engine:
    """承载全部调度状态；状态数组紧凑存储，峰值常驻内存可控。"""

    def __init__(self, data: InputData, mode: str = "simulate"):
        self.data = data
        self.mode = mode  # simulate | audit
        self.n = data.n_messages
        self.g = data.n_groups
        self.slots = data.slots
        self.rng = random.Random(int(data.config.get("seed", 1)))
        self.service_min = int(data.config.get("service_min", 2))
        self.service_max = int(data.config.get("service_max", 8))
        self.fail_rate = float(data.config.get("fail_rate", 0.0))
        self.preempt_prob = float(data.config.get("preempt_prob", 0.0))
        self.snapshot_every = int(data.config.get("snapshot_every", 0)) or max(
            1, data.tick_span // 100
        )

        # 组内两条队列：新到达 FIFO + 重排队堆（同键序）
        self.fresh: list[deque] = [deque() for _ in range(self.g)]
        self.reheaps: list[list] = [[] for _ in range(self.g)]

        # 每条消息的紧凑状态
        self.state = array("B", [STATE_QUEUED]) * self.n
        self.enq_seq = array("Q", [0]) * self.n
        self.attempts = array("H", [0]) * self.n
        self.preempt_count = array("H", [0]) * self.n
        self.first_enqueue = array("I", [0]) * self.n
        self.completed_tick = array("i", [-1]) * self.n
        self.redelivery = array("B", [0]) * self.n

        # 槽位与在途
        self.slot_msg = array("i", [-1]) * self.slots
        self.slot_due = array("I", [0]) * self.slots
        self.msg_slot: dict[int, int] = {}

        # 公平信用（固定点）与权重
        self.weights = list(data.base_weights)
        self.tiers = list(data.tiers)
        self.total_weight = sum(self.weights)
        self.credit = [0] * self.g

        # 饥饿/等待统计
        self.max_wait = [0] * self.g
        # 积压期间连续未获投递的逻辑时刻数
        self.backlog_idle = [0] * self.g
        self.max_backlog_idle = [0] * self.g
        self._inflight_count = [0] * self.g
        self._inflight_bytes = [0] * self.g
        self._queued_count = [0] * self.g
        self._queued_bytes = [0] * self.g
        self.delivered_count = [0] * self.g
        self.preempt_suffered = [0] * self.g
        self.total_for_group = [0] * self.g
        for idx in range(self.n):
            self.total_for_group[data.group_of[idx]] += 1

        self.seq_counter = 0
        self.tick = 0

        # 模拟产生的权威事件：增量写入临时 CSV，避免全量 tuple 常驻内存
        self._event_paths: dict[str, str] = {}
        self._event_files: dict = {}
        self._event_writers: dict = {}
        self._event_seq = 0
        self._preempt_seq = 0
        # 审计对账发现
        self.findings: list[tuple] = []
        # 审计模式的声明回放结构（由 adjudicator.attach_decls 注入）
        self._decls_by_tick: dict[int, list[tuple]] = {}
        self._decl_requeue_expected: dict[str, int] = {}
        # 模拟模式预生成的抢占预算（紧凑编码），审计模式留空（走声明）
        self._preempt_budget_flat = array("Q")
        self._preempt_budget_offsets = array("I")
        self._seed = int(data.config.get("seed", 1))

    def _event_writer(self, name: str):
        """惰性创建增量 CSV 写入器（NamedTemporaryFile，落盘不驻内存）。"""
        if name not in self._event_writers:
            tmp = tempfile.NamedTemporaryFile(
                mode="w", newline="", suffix=f".{name}.csv", delete=False
            )
            self._event_files[name] = tmp
            self._event_writers[name] = csv.writer(tmp)
            self._event_paths[name] = tmp.name
        return self._event_writers[name]

    def _emit_event(self, name: str, row: tuple) -> None:
        self._event_writer(name).writerow(row)

    def _next_preempt_id(self) -> int:
        self._preempt_seq += 1
        return self._preempt_seq

    def close_event_files(self) -> None:
        for fh in self._event_files.values():
            fh.flush()
            fh.close()

    def attach_decls(self, decls_by_tick: dict[int, list[tuple]]) -> None:
        self._decls_by_tick = decls_by_tick

    def build_preemption_budget(self) -> None:
        """仅模拟模式：预生成抢占预算并紧凑编码。

        每个被选中的 (tick, group) 编码为 tick*n_groups+group 存入 flat；
        另用与逻辑时刻等长的 offset 数组记录每轮在 flat 中的起止，
        全程只有两个紧凑 array，不产生逐 tick 的 Python 容器。
        """
        flat = array("Q")
        offsets = array("I", [0]) * (self.data.tick_span + 1)
        for tick in range(self.data.tick_span):
            for group_id in range(self.g):
                if self.rng.random() < self.preempt_prob:
                    flat.append(tick * self.g + group_id)
            offsets[tick + 1] = len(flat)
        self._preempt_budget_flat = flat
        self._preempt_budget_offsets = offsets

    def _hash_unit(self, salt: int, idx: int, attempt: int) -> float:
        """种子哈希派生的 [0,1) 伪随机，模拟与审计结果一致。"""
        value = (
            self._seed * 1000003
            ^ salt * 2654435761
            ^ idx * 40503
            ^ attempt * 73856093
        ) & 0xFFFFFFFF
        return value / 0x100000000

    # ------------------------------------------------------------ 工具
    def _next_seq(self) -> int:
        self.seq_counter += 1
        return self.seq_counter

    def _peek_key(self, group_id: int):
        """返回组内队头排序键与消息下标；空组返回 None。"""
        heap = self.reheaps[group_id]
        fresh = self.fresh[group_id]
        if heap and fresh:
            h_key, h_idx = heap[0]
            f_idx = fresh[0]
            f_key = order_key(self.data.priorities[f_idx], self.enq_seq[f_idx])
            if h_key <= f_key:
                return h_key, h_idx
            return f_key, f_idx
        if heap:
            return heap[0]
        if fresh:
            idx = fresh[0]
            return order_key(self.data.priorities[idx], self.enq_seq[idx]), idx
        return None

    def _pop_group(self, group_id: int) -> int:
        heap = self.reheaps[group_id]
        fresh = self.fresh[group_id]
        popped: int
        if heap and fresh:
            h_key, h_idx = heap[0]
            f_idx = fresh[0]
            f_key = order_key(self.data.priorities[f_idx], self.enq_seq[f_idx])
            if h_key <= f_key:
                popped = heapq.heappop(heap)[1]
            else:
                popped = fresh.popleft()
        elif heap:
            popped = heapq.heappop(heap)[1]
        else:
            popped = fresh.popleft()
        self._queued_count[group_id] -= 1
        self._queued_bytes[group_id] -= self.data.payloads[popped]
        return popped

    def _push_requeue(self, group_id: int, idx: int) -> tuple[int, int]:
        key = order_key(self.data.priorities[idx], self.enq_seq[idx])
        heapq.heappush(self.reheaps[group_id], (key, idx))
        self._queued_count[group_id] += 1
        self._queued_bytes[group_id] += self.data.payloads[idx]
        return key, self._requeue_position(group_id, key)

    def _requeue_position(self, group_id: int, key: int) -> int:
        """重排队后在组内全部排队消息中的位置（0 基，按全局排序键）。"""
        position = 0
        for stored_key, _ in self.reheaps[group_id]:
            if stored_key < key:
                position += 1
        for idx in self.fresh[group_id]:
            f_key = order_key(self.data.priorities[idx], self.enq_seq[idx])
            if f_key < key:
                position += 1
        return position

    def _ordered_queue(self, group_id: int) -> list[int]:
        """返回组内当前排队消息按全局排序键排列的下标序列（含重排队与新到）。"""
        heap_items = list(self.reheaps[group_id])
        fresh_items = [
            (order_key(self.data.priorities[idx], self.enq_seq[idx]), idx)
            for idx in self.fresh[group_id]
        ]
        merged = heap_items + fresh_items
        merged.sort(key=lambda item: item[0])
        return [idx for _, idx in merged]

    def _group_active(self, group_id: int) -> bool:
        return bool(self.fresh[group_id]) or bool(self.reheaps[group_id])

    def _add_finding(self, severity: str, code: str, tick: int | None,
                     msg_index: int | None, detail: str) -> None:
        self.findings.append((severity, code, tick, msg_index, detail))

    # ------------------------------------------------------------ 单步推进
    def _apply_quota_events(self) -> None:
        for group_id, new_weight in self.data.quota_events.get(self.tick, []):
            old_weight = self.weights[group_id]
            self.weights[group_id] = new_weight
            self.total_weight += new_weight - old_weight
            self._ledger.append(
                (self.tick, group_id, 0, self.credit[group_id],
                 f"QUOTA_CHANGE:{old_weight}->{new_weight}")
            )

    def _accrue_credits(self) -> None:
        """每个积压组按权重比例获得本时刻信用，封顶 CAP_FACTOR 个周期。"""
        if self.total_weight <= 0:
            return
        w = self.total_weight
        for group_id in range(self.g):
            if not self._group_active(group_id):
                continue
            cap = CAP_FACTOR * SCALE * self.weights[group_id]
            if self.credit[group_id] >= cap:
                continue
            delta = SCALE * self.weights[group_id] // w
            if delta <= 0:
                delta = 1
            new_value = min(cap, self.credit[group_id] + delta)
            actual = new_value - self.credit[group_id]
            if actual:
                self.credit[group_id] = new_value
                self._ledger.append(
                    (self.tick, group_id, actual, new_value, "ACCRUE")
                )

    def _arrivals(self) -> None:
        if self.tick >= self.data.tick_span:
            return
        start = self.data.arrival_offsets[self.tick]
        end = self.data.arrival_offsets[self.tick + 1]
        for pos in range(start, end):
            idx = self.data.arrival_flat[pos]
            group_id = self.data.group_of[idx]
            self.enq_seq[idx] = self._next_seq()
            self.first_enqueue[idx] = self.tick
            self.state[idx] = STATE_QUEUED
            self.fresh[group_id].append(idx)
            self._queued_count[group_id] += 1
            self._queued_bytes[group_id] += self.data.payloads[idx]

    def _free_slot(self, slot: int) -> int:
        idx = self.slot_msg[slot]
        self.slot_msg[slot] = -1
        del self.msg_slot[idx]
        gid = self.data.group_of[idx]
        self._inflight_count[gid] -= 1
        self._inflight_bytes[gid] -= self.data.payloads[idx]
        return idx

    def _service_duration_for(self, idx: int, attempt: int) -> int:
        # 服务时长由种子哈希确定性派生，模拟与审计完全一致、可复现
        span = self.service_max - self.service_min + 1
        return self.service_min + int(self._hash_unit(7, idx, attempt) * span)

    def _completions(self) -> None:
        """处理在途消息的投递完成/失败。先完成、后抢占（同时刻边界确定）。"""
        due_slots = [
            slot for slot in range(self.slots)
            if self.slot_msg[slot] >= 0 and self.slot_due[slot] <= self.tick
        ]
        for slot in due_slots:
            idx = self._free_slot(slot)
            group_id = self.data.group_of[idx]
            failed = self._hash_unit(13, idx, self.attempts[idx]) < self.fail_rate
            if failed:
                # 失败不构成成功投递：原样重排队，等待时长（入队序号）保留
                self.state[idx] = STATE_QUEUED
                self._push_requeue(group_id, idx)
                self._event_seq += 1
                self._emit_event(
                    "delivery",
                    (f"E{self._event_seq:09d}", self.tick,
                     index_to_message_id(idx), self.attempts[idx], "FAILED")
                )
                self._add_finding(
                    "INFO", "DELIVERY_FAILED_RETRY", self.tick, idx,
                    f"group={group_id} attempt={self.attempts[idx]} 已重排队",
                )
                continue
            self.state[idx] = STATE_DELIVERED
            self.completed_tick[idx] = self.tick
            self.delivered_count[group_id] += 1
            wait = self.tick - self.first_enqueue[idx]
            if wait > self.max_wait[group_id]:
                self.max_wait[group_id] = wait
            self._event_seq += 1
            self._emit_event(
                "delivery",
                (f"E{self._event_seq:09d}", self.tick,
                 index_to_message_id(idx), self.attempts[idx], "DELIVERED")
            )

    def _choose_victim(self, preemptor_priority: int):
        """在占满的槽位中选优先级最低且严格低于抢占者的最久在途消息。"""
        best = None
        best_key = None
        for slot in range(self.slots):
            idx = self.slot_msg[slot]
            if idx < 0:
                return None  # 存在空闲槽位，无需抢占
            priority = self.data.priorities[idx]
            if priority >= preemptor_priority:
                continue
            # 优先级升序、入队时刻（等待时长）升序
            key = (priority, self.first_enqueue[idx], idx)
            if best_key is None or key < best_key:
                best_key = key
                best = (slot, idx)
        return best

    def _do_preempt(self, preemptor: int, decl_id: str | None) -> dict:
        """执行一次抢占并返回裁决信息字典。"""
        tick = self.tick
        preemptor_priority = self.data.priorities[preemptor]
        chosen = self._choose_victim(preemptor_priority)
        info = {
            "decl_id": decl_id or f"P{self._next_preempt_id():09d}",
            "tick": tick,
            "preemptor": preemptor,
            "victim": -1,
            "verdict": "REJECTED",
            "reason_code": "",
            "requeue_tick": None,
            "requeue_position": None,
        }
        if self.state[preemptor] != STATE_QUEUED:
            info["reason_code"] = "PREEMPTOR_NOT_QUEUED"
            return info
        if chosen is None:
            free = any(self.slot_msg[s] < 0 for s in range(self.slots))
            info["reason_code"] = (
                "FREE_SLOT_AVAILABLE" if free else "NO_LOWER_PRIORITY_VICTIM"
            )
            return info

        slot, victim = chosen
        victim_group = self.data.group_of[victim]
        # 退还被抢占消息已扣信用（抢占不是成功投递）
        refund = SCALE
        cap = CAP_FACTOR * SCALE * self.weights[victim_group]
        self.credit[victim_group] = min(cap, self.credit[victim_group] + refund)
        self._ledger.append(
            (tick, victim_group, refund, self.credit[victim_group],
             f"PREEMPT_REFUND:{info['decl_id']}")
        )
        self._free_slot(slot)
        self.state[victim] = STATE_QUEUED
        self.preempt_count[victim] += 1
        self.preempt_suffered[victim_group] += 1
        _, position = self._push_requeue(victim_group, victim)
        # 落盘重排时刻受害者组的完整排队清单，供独立核验器逐条对账位置
        if getattr(self, "_queue_snapshot_writer", None):
            ordered = self._ordered_queue(victim_group)
            for queue_pos, queued_idx in enumerate(ordered):
                self._queue_snapshot_writer.add(
                    (
                        info["decl_id"], queue_pos, queued_idx,
                        victim_group, self.data.priorities[queued_idx],
                        self.enq_seq[queued_idx],
                    )
                )

        info.update(
            {
                "victim": victim,
                "verdict": "APPLIED",
                "reason_code": "HIGHER_PRIORITY_PREEMPTION",
                "requeue_tick": tick,
                "requeue_position": position,
            }
        )
        if info["verdict"] == "APPLIED" and getattr(self, "_preempt_writer", None):
            p_priority = self.data.priorities[info["preemptor"]]
            v_priority = self.data.priorities[victim]
            relation = (
                f"{p_priority}>{v_priority}"
                if p_priority > v_priority
                else f"{p_priority}<={v_priority}"
            )
            basis_complete = int(
                p_priority > v_priority
                and info["requeue_tick"] is not None
                and info["requeue_position"] is not None
            )
            self._preempt_writer.add(
                (
                    info["decl_id"], tick, info["preemptor"],
                    index_to_message_id(info["preemptor"]), victim,
                    index_to_message_id(victim), p_priority, v_priority,
                    relation, info["verdict"], info["reason_code"],
                    info["requeue_tick"], info["requeue_position"],
                    None, basis_complete,
                )
            )
        # 重排队声明与抢占声明共用同一 decl_id，保证依据链可逐条回查
        self._emit_event(
            "requeue",
            (info["decl_id"], tick,
             index_to_message_id(victim), index_to_message_id(preemptor))
        )
        return info

    def _preemptions(self) -> None:
        if self.mode == "audit":
            self._preemptions_audit()
            return
        # 模拟模式：预算在推进前由种子一次性生成，组号次序确定、可复现
        if self.tick >= len(self._preempt_budget_offsets) - 1:
            return
        start = self._preempt_budget_offsets[self.tick]
        end = self._preempt_budget_offsets[self.tick + 1]
        for pos in range(start, end):
            group_id = self._preempt_budget_flat[pos] % self.g
            peek = self._peek_key(group_id)
            if peek is None:
                continue
            _, idx = peek
            info = self._do_preempt(idx, None)
            if info["verdict"] == "APPLIED":
                self._emit_event(
                    "preempt",
                    (
                        info["decl_id"],
                        info["tick"],
                        index_to_message_id(info["preemptor"]),
                        index_to_message_id(info["victim"]),
                        info["reason_code"],
                    )
                )

    def _preemptions_audit(self) -> None:
        """回放业务方抢占/重排队声明，逐条给出裁决依据。"""
        for decl in self._decls_by_tick.get(self.tick, []):
            kind, decl_id, a_msg, b_msg, declared_reason = decl
            if kind == "PREEMPT":
                preemptor = message_id_to_index(a_msg)
                victim_decl = message_id_to_index(b_msg)
                if not (0 <= preemptor < self.n and 0 <= victim_decl < self.n):
                    self._add_finding("ERROR", "DECL_UNKNOWN_MESSAGE", self.tick,
                                      None, f"{decl_id} 引用未知消息")
                    continue
                if self.state[preemptor] != STATE_QUEUED:
                    self._add_finding("ERROR", "PREEMPTOR_NOT_QUEUED", self.tick,
                                      preemptor, f"{decl_id} 抢占者不在队中")
                    continue
                info = self._do_preempt(preemptor, decl_id)
                if info["verdict"] != "APPLIED":
                    self._add_finding("WARN", info["reason_code"], self.tick,
                                      preemptor,
                                      f"{decl_id} 抢占不成立：{info['reason_code']}")
                    continue
                if info["victim"] != victim_decl:
                    self._add_finding(
                        "ERROR", "VICTIM_MISMATCH", self.tick, victim_decl,
                        f"{decl_id} 声明被抢占者 {b_msg} 与裁决结果 "
                        f"{index_to_message_id(info['victim'])} 不一致",
                    )
                if self.data.priorities[preemptor] <= self.data.priorities[victim_decl]:
                    self._add_finding("ERROR", "PRIORITY_NOT_HIGHER", self.tick,
                                      victim_decl, f"{decl_id} 抢占者优先级不严格更高")
                self._decl_requeue_expected[decl_id] = info["victim"]
            else:  # REQUEUE
                victim = message_id_to_index(a_msg)
                # 重排队声明与抢占声明共用同一 decl_id
                expected = self._decl_requeue_expected.get(decl_id)
                if expected is None:
                    self._add_finding("ERROR", "REQUEUE_WITHOUT_PREEMPTION",
                                      self.tick, victim,
                                      f"{decl_id} 重排队缺少对应抢占依据")
                elif expected != victim:
                    self._add_finding("ERROR", "REQUEUE_MESSAGE_MISMATCH",
                                      self.tick, victim,
                                      f"{decl_id} 重排队消息与抢占裁决不符")
                else:
                    self._decl_requeue_expected.pop(decl_id, None)

    def _dispatch_one(self) -> bool:
        """按公平信用选择一个组投递一条消息；无可行投递返回 False。"""
        best_group = -1
        best_ratio = -1.0
        for group_id in range(self.g):
            if not self._group_active(group_id):
                continue
            ratio = self.credit[group_id] / self.weights[group_id]
            if ratio > best_ratio:
                best_ratio = ratio
                best_group = group_id
        if best_group < 0 or self.credit[best_group] < SCALE:
            return False

        idx = self._pop_group(best_group)
        slot = next(s for s in range(self.slots) if self.slot_msg[s] < 0)
        self.attempts[idx] += 1
        self.state[idx] = STATE_INFLIGHT
        self.slot_msg[slot] = idx
        self.slot_due[slot] = self.tick + self._service_duration_for(
            idx, self.attempts[idx]
        )
        self.msg_slot[idx] = slot
        self._inflight_count[best_group] += 1
        self._inflight_bytes[best_group] += self.data.payloads[idx]
        self.credit[best_group] -= SCALE
        self._groups_served_this_tick.add(best_group)
        self.backlog_idle[best_group] = 0
        self._dispatch_rows.append(
            (
                self.tick,
                self._tick_seq,
                slot,
                idx,
                index_to_message_id(idx),
                best_group,
                self.data.priorities[idx],
                self.data.categories[idx],
                self.attempts[idx],
                self.credit[best_group],
            )
        )
        self._tick_seq += 1
        self._ledger.append(
            (self.tick, best_group, -SCALE, self.credit[best_group], "DISPATCH")
        )
        return True

    def _dispatch(self) -> None:
        self._tick_seq = len(self._dispatch_rows) + 1
        self._groups_served_this_tick: set[int] = set()
        while any(self.slot_msg[s] < 0 for s in range(self.slots)):
            # 工作保持：常规信用不足时给积压组补一个最小单位再选
            if not self._dispatch_one():
                funded = False
                for group_id in range(self.g):
                    if self._group_active(group_id) and self.credit[group_id] < SCALE:
                        cap = CAP_FACTOR * SCALE * self.weights[group_id]
                        room = cap - self.credit[group_id]
                        if room > 0:
                            top_up = min(SCALE, room)
                            self.credit[group_id] += top_up
                            self._ledger.append(
                                (self.tick, group_id, top_up,
                                 self.credit[group_id], "WORK_CONSERVING_FUND")
                            )
                            funded = True
                if not funded:
                    break

    def _snapshot(self) -> None:
        for group_id in range(self.g):
            queued_count = self._queued_count[group_id]
            queued_bytes = self._queued_bytes[group_id]
            inflight_count = self._inflight_count[group_id]
            inflight_bytes = self._inflight_bytes[group_id]
            self._snapshot_rows.append(
                (
                    self.tick, group_id, queued_count, queued_bytes,
                    inflight_count, inflight_bytes,
                    queued_count + inflight_count,
                    queued_bytes + inflight_bytes,
                    self.weights[group_id], self.tiers[group_id],
                )
            )

    # ------------------------------------------------------------ 主循环
    def run(self, db_path: str) -> dict:
        conn = open_db(db_path)
        init_db(conn)
        self._conn = conn
        self._dispatch_rows: list[tuple] = []
        self._snapshot_rows: list[tuple] = []
        self._ledger: list[tuple] = []
        self._preempt_writer = BatchWriter(
            conn,
            "INSERT INTO preemptions(decl_id, tick, preemptor_index,"
            " preemptor_id, victim_index, victim_id, preemptor_priority,"
            " victim_priority, priority_relation, verdict, reason_code,"
            " requeue_tick, requeue_position, redelivered_tick, basis_complete)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        self._queue_snapshot_writer = BatchWriter(
            conn,
            "INSERT INTO preemption_queue_snapshot(decl_id, position,"
            " msg_index, group_id, priority, enq_seq)"
            " VALUES (?,?,?,?,?,?)",
        )
        dispatch_writer = BatchWriter(
            conn,
            "INSERT INTO dispatch_seq(tick, seq_in_tick, slot_no, msg_index,"
            " message_id, group_id, priority, category, attempt_no,"
            " credit_after) VALUES (?,?,?,?,?,?,?,?,?,?)",
            batch=2048,
        )
        ledger_writer = BatchWriter(
            conn,
            "INSERT INTO debt_ledger(tick, group_id, delta_scaled,"
            " credit_after, reason) VALUES (?,?,?,?,?)",
            batch=2048,
        )
        snapshot_writer = BatchWriter(
            conn,
            "INSERT INTO backlog_snapshot(tick, group_id, queued_count,"
            " queued_bytes, inflight_count, inflight_bytes, undelivered_count,"
            " undelivered_bytes, quota_weight, quota_tier)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            batch=2048,
        )

        end_tick = self.data.tick_span
        # 到达结束后继续推进，直到所有在途与排队消息清空
        guard = 0
        while True:
            has_future_arrivals = self.tick < end_tick
            has_work = any(self._group_active(gid) for gid in range(self.g))
            has_inflight = bool(self.msg_slot)
            if not has_future_arrivals and not has_work and not has_inflight:
                break

            if self.tick < end_tick:
                self._apply_quota_events()
            self._completions()
            if self.tick < end_tick:
                self._arrivals()
                self._preemptions()
            self._accrue_credits()
            self._dispatch()

            # 饥饿观测：组有排队消息但本时刻既未获投、也无在途消息，
            # 视为一个“整段收不到消息”的空闲逻辑时刻。
            for gid in range(self.g):
                has_inflight = self._inflight_count[gid] > 0
                if not self._group_active(gid):
                    self.backlog_idle[gid] = 0
                elif gid in self._groups_served_this_tick or has_inflight:
                    if gid in self._groups_served_this_tick:
                        self.backlog_idle[gid] = 0
                else:
                    self.backlog_idle[gid] += 1
                    if self.backlog_idle[gid] > self.max_backlog_idle[gid]:
                        self.max_backlog_idle[gid] = self.backlog_idle[gid]

            if self.tick % self.snapshot_every == 0 or not has_future_arrivals:
                self._snapshot()

            dispatch_writer.extend(self._dispatch_rows)
            self._dispatch_rows.clear()
            ledger_writer.extend(self._ledger)
            self._ledger.clear()
            snapshot_writer.extend(self._snapshot_rows)
            self._snapshot_rows.clear()

            self.tick += 1
            guard += 1
            # 确定性安全阀：每个消息至多服务若干轮，实际不会触发
            if guard > end_tick + self.n + self.slots * 4096:
                raise RuntimeError("调度未在有界轮次内收敛")

        dispatch_writer.flush()
        ledger_writer.flush()
        snapshot_writer.flush()
        self._preempt_writer.flush()
        self._queue_snapshot_writer.flush()
        self.close_event_files()
        metrics = self._finalize(conn)
        conn.close()
        return metrics

    def _finalize(self, conn) -> dict:
        # 输入快照
        conn.executemany(
            "INSERT INTO input_groups(group_id, quota_weight, quota_tier)"
            " VALUES (?,?,?)",
            [
                (gid, self.data.base_weights[gid], self.tiers[gid])
                for gid in range(self.g)
            ],
        )
        msg_writer = BatchWriter(
            conn,
            "INSERT INTO input_messages(msg_index, message_id, category,"
            " group_id, priority, arrival_tick, payload_bytes)"
            " VALUES (?,?,?,?,?,?,?)",
        )
        for idx in range(self.n):
            msg_writer.add(
                (
                    idx,
                    index_to_message_id(idx),
                    self.data.categories[idx],
                    self.data.group_of[idx],
                    self.data.priorities[idx],
                    self.data.arrival_ticks[idx],
                    self.data.payloads[idx],
                )
            )
        msg_writer.flush()

        # 消息全生命周期
        trace_writer = BatchWriter(
            conn,
            "INSERT INTO message_trace(msg_index, message_id, group_id,"
            " category, priority, arrival_tick, payload_bytes,"
            " first_enqueue_tick, enq_seq, dispatch_attempts,"
            " preempted_count, completed_tick, final_state, redelivery_required)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        undelivered = 0
        for idx in range(self.n):
            state = self.state[idx]
            if state != STATE_DELIVERED:
                undelivered += 1
                self.redelivery[idx] = 1
                state = STATE_PENDING
            trace_writer.add(
                (
                    idx,
                    index_to_message_id(idx),
                    self.data.group_of[idx],
                    self.data.categories[idx],
                    self.data.priorities[idx],
                    self.data.arrival_ticks[idx],
                    self.data.payloads[idx],
                    self.first_enqueue[idx],
                    self.enq_seq[idx],
                    self.attempts[idx],
                    self.preempt_count[idx],
                    self.completed_tick[idx] if self.completed_tick[idx] >= 0 else None,
                    STATE_NAME[state],
                    self.redelivery[idx],
                )
            )
        trace_writer.flush()

        # 抢占裁决：补齐重投递轮次与依据完整性
        # 抢占行已在发生时增量写入；此处补齐受害者最终重投递轮次
        update_writer = BatchWriter(
            conn,
            "UPDATE preemptions SET redelivered_tick=? WHERE victim_index=?"
            " AND verdict='APPLIED'",
        )
        for row in conn.execute(
            "SELECT DISTINCT victim_index FROM preemptions WHERE verdict='APPLIED'"
        ):
            victim = row[0]
            redelivered = (
                self.completed_tick[victim]
                if self.completed_tick[victim] >= 0
                else None
            )
            update_writer.add((redelivered, victim))
        update_writer.flush()

        # 组汇总：债务边界、饥饿阈值、送达份额
        total_delivered = sum(self.delivered_count)
        summary_writer = BatchWriter(
            conn,
            "INSERT INTO group_summary(group_id, quota_weight, quota_tier,"
            " total_messages, delivered_messages, preempted_suffered,"
            " final_debt_scaled, debt_bound_scaled, debt_in_bound,"
            " max_backlog_idle_ticks, starve_threshold_ticks, starved,"
            " delivery_share) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        # 债务直接取自逐轮流水累计（ACCRUE/WORK_CONSERVING_FUND - DISPATCH
        # + PREEMPT_REFUND），与该组逐轮投递账目同源；信用恒非负且封顶。
        final_debt = [0] * self.g
        for row in conn.execute(
            "SELECT group_id, SUM(delta_scaled) FROM debt_ledger GROUP BY group_id"
        ):
            final_debt[row[0]] = int(row[1])
        debt_in_bound_count = 0
        starved_count = 0
        for gid in range(self.g):
            weight = self.weights[gid]
            debt = final_debt[gid]
            debt_bound = CAP_FACTOR * SCALE * weight
            in_bound = int(0 <= debt <= debt_bound)
            debt_in_bound_count += in_bound
            # 饥饿阈值：权重越高应得服务越频繁，阈值越短。
            # threshold = STARVE_K * W / q_g，即 STARVE_K 个完整配额周期
            threshold = max(1, STARVE_K * self.total_weight // max(1, weight))
            starved = int(
                self.max_backlog_idle[gid] > threshold
                and self.total_for_group[gid] > 0
            )
            starved_count += starved
            share = (
                self.delivered_count[gid] / total_delivered
                if total_delivered
                else 0.0
            )
            summary_writer.add(
                (
                    gid,
                    weight,
                    self.tiers[gid],
                    self.total_for_group[gid],
                    self.delivered_count[gid],
                    self.preempt_suffered[gid],
                    debt,
                    debt_bound,
                    in_bound,
                    self.max_backlog_idle[gid],
                    threshold,
                    starved,
                    share,
                )
            )
        summary_writer.flush()

        # 配额档位汇总：组数须与实际组数一致
        tier_rows = conn.execute(
            "SELECT quota_tier, MIN(quota_weight), MAX(quota_weight),"
            " COUNT(*) FROM group_summary GROUP BY quota_tier"
        ).fetchall()
        conn.executemany(
            "INSERT INTO quota_tier_summary(quota_tier, quota_weight_min,"
            " quota_weight_max, group_count) VALUES (?,?,?,?)",
            [tuple(row) for row in tier_rows],
        )

        # 裁决发现
        finding_writer = BatchWriter(
            conn,
            "INSERT INTO findings(severity, code, tick, msg_index, detail)"
            " VALUES (?,?,?,?,?)",
        )
        finding_writer.extend(self.findings)
        finding_writer.flush()

        # 运行元数据与指标
        meta = {
            "mode": self.mode,
            "n_messages": str(self.n),
            "n_groups": str(self.g),
            "slots": str(self.slots),
            "total_weight": str(self.total_weight),
            "end_tick": str(self.tick),
        }
        conn.executemany(
            "INSERT INTO run_meta(key, value) VALUES (?,?)",
            list(meta.items()),
        )
        delivered = sum(self.delivered_count)
        preempt_total = sum(self.preempt_suffered)
        metrics = {
            "ticks": self.tick,
            "messages": self.n,
            "delivered": delivered,
            "undelivered": undelivered,
            "preemptions": preempt_total,
            "dispatch_attempts": int(sum(self.attempts)),
            "debt_out_of_bound_groups": self.g - debt_in_bound_count,
            "starved_groups": starved_count,
            "redelivery_required": undelivered,
            "findings": len(self.findings),
        }
        conn.executemany(
            "INSERT OR REPLACE INTO run_metrics(metric, value) VALUES (?,?)",
            [(k, str(v)) for k, v in metrics.items()],
        )
        conn.commit()
        return metrics
