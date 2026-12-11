"""传播引擎：发布索引、确认回执处理、差异拉取、生效视图与未收敛清单。

语义约定：
- 发布版本为连续整数 1..N，快照对应 base_version(=0) 时刻的全量状态。
- 订阅者状态 = (confirmed 已确认版本, position 拉取位点)，position >= confirmed。
- 确认回执仅在指认版本严格大于当前 confirmed 时推进进度；
  落后或重复的回执为陈旧回执（不推进、不计无效）；
  指认版本越过最新发布、订阅者不在清单内、版本落在已发布范围之外（<1）
  的回执显式标记为无效。
- 本轮拉取差异窗口为 (position, latest]，逐键类别：
    add       新增：窗口内最终为写入，窗口内无删除，且位点处该键不存在
    overwrite 覆盖：窗口内最终为写入，窗口内无删除，且位点处该键已存在
    delete    删除：窗口内最终事件为删除
    rewrite   删除后重写：窗口内最终为写入，且窗口内此前出现过删除
  同键连续多次覆盖只取最后一次写入；删除后重写的可见性以重写的逻辑时刻为准。
- 生效视图 = 快照 + 应用 confirmed 版本及之前的全部事件；被删除的键不出现。
"""
from __future__ import annotations

import hashlib
import resource
import time
from bisect import bisect_right

from .model import OP_DEL, OP_SET, Inputs

CAT_ADD = "add"
CAT_OVERWRITE = "overwrite"
CAT_DELETE = "delete"
CAT_REWRITE = "rewrite"

CATEGORY_LABELS = {
    CAT_ADD: "新增",
    CAT_OVERWRITE: "覆盖",
    CAT_DELETE: "删除",
    CAT_REWRITE: "删除后重写",
}

INVALID_UNKNOWN_SUBSCRIBER = "unknown_subscriber"
INVALID_BEYOND_LATEST = "version_beyond_latest"
INVALID_OUT_OF_RANGE = "version_out_of_range"


def digest_view(view: dict) -> str:
    """生效视图的规范化摘要，用于与独立复算结果逐键等价比对。"""
    h = hashlib.sha256()
    for key in sorted(view):
        h.update(key.encode("utf-8"))
        h.update(b"\x00")
        h.update(view[key].encode("utf-8"))
        h.update(b"\xff")
    return h.hexdigest()


def peak_rss_mib() -> float:
    # ru_maxrss 会经 exec 继承父进程峰值，优先读 /proc 的 VmHWM（当前进程真实峰值常驻内存）
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    return float(line.split()[1]) / 1024.0
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class Engine:
    def __init__(self, inputs: Inputs):
        self.inputs = inputs
        self.snapshot = dict(inputs.snapshot)
        self.events = inputs.events
        self.by_version = {}
        for idx, event in enumerate(self.events):
            self.by_version.setdefault(event.version, []).append(idx)
        self.by_key = {}
        self.key_versions = {}
        for event in self.events:
            self.by_key.setdefault(event.key, []).append(event)
        for key, hist in self.by_key.items():
            self.key_versions[key] = [e.version for e in hist]
        self.all_keys = sorted(set(self.snapshot) | set(self.by_key))
        self.latest = max(self.by_version) if self.by_version else inputs.base_version

        self.confirmed = {sid: s.confirmed_version for sid, s in inputs.subscribers.items()}
        self.position = {sid: s.pull_position for sid, s in inputs.subscribers.items()}
        # 本轮拉取的起始位点（确认回执处理完之后、拉取之前），供回查复算
        self.pull_base = dict(self.position)

        self.invalid_acks = []
        self.stale_ack_count = 0
        self.progress_count = 0
        self.unconverged_series = []

        self.diff_summaries = {}   # sid -> {count, categories, tombstones}
        self.view_digests = {}     # sid -> sha256
        self.unconverged = {}      # sid -> 滞后版本数
        self.timings = {}

    # ---------- 单键状态查询 ----------

    def state_at(self, key, version):
        """键在指定版本（含）之前的生效值；不存在（从未写入或已删除）返回 None。"""
        hist = self.by_key.get(key)
        if hist is not None:
            idx = bisect_right(self.key_versions[key], version)
            if idx:
                event = hist[idx - 1]
                return None if event.op == OP_DEL else event.value
        return self.snapshot.get(key)

    def view_at(self, version):
        """指定版本的完整生效键值视图（已删除的键不出现）。"""
        view = {}
        for key in self.all_keys:
            value = self.state_at(key, version)
            if value is not None:
                view[key] = value
        return view

    # ---------- 确认回执 ----------

    def apply_ack(self, sid, ltime, version):
        """处理一条确认回执。返回是否推进了确认进度。"""
        if sid not in self.confirmed:
            self.invalid_acks.append(
                {"subscriber": sid, "ltime": ltime, "version": version,
                 "reason": INVALID_UNKNOWN_SUBSCRIBER}
            )
            return False
        if version > self.latest:
            self.invalid_acks.append(
                {"subscriber": sid, "ltime": ltime, "version": version,
                 "reason": INVALID_BEYOND_LATEST}
            )
            return False
        if version < 1:
            self.invalid_acks.append(
                {"subscriber": sid, "ltime": ltime, "version": version,
                 "reason": INVALID_OUT_OF_RANGE}
            )
            return False
        if version <= self.confirmed[sid]:
            self.stale_ack_count += 1
            return False
        self.confirmed[sid] = version
        if self.position[sid] < version:
            self.position[sid] = version
        self.progress_count += 1
        return True

    # ---------- 差异拉取 ----------

    def diff_for(self, sid, base=None, mutate=False):
        """计算订阅者从 base（默认当前拉取位点）到最新发布的逐键差异。"""
        if base is None:
            base = self.position[sid]
        latest = self.latest
        if base >= latest:
            if mutate:
                self.position[sid] = latest
            return []
        # 单次扫描窗口事件：逐键记录最后事件与窗口内最近一次删除
        touched = {}
        events = self.events
        by_version_get = self.by_version.get
        op_del = OP_DEL
        for v in range(base + 1, latest + 1):
            for idx in by_version_get(v, ()):
                event = events[idx]
                rec = touched.get(event.key)
                if rec is None:
                    touched[event.key] = [event, event if event.op == op_del else None]
                else:
                    rec[0] = event
                    if event.op == op_del:
                        rec[1] = event
        entries = []
        state_at = self.state_at
        for key, rec in touched.items():
            last, last_delete = rec
            if last.op == OP_DEL:
                entries.append({"key": key, "category": CAT_DELETE, "value": None,
                                "version": last.version, "ltime": last.ltime})
                continue
            if last_delete is not None:
                category = CAT_REWRITE
            elif state_at(key, base) is not None:
                category = CAT_OVERWRITE
            else:
                category = CAT_ADD
            entry = {"key": key, "category": category, "value": last.value,
                     "version": last.version, "ltime": last.ltime}
            if category == CAT_REWRITE:
                entry["tombstone"] = {
                    "deleted_version": last_delete.version,
                    "deleted_ltime": last_delete.ltime,
                    "rewritten_version": last.version,
                    "rewritten_ltime": last.ltime,
                }
            entries.append(entry)
        if mutate:
            self.position[sid] = latest
        entries.sort(key=lambda x: x["key"])
        return entries

    # ---------- 整批推进 ----------

    def run_batch(self, acks, diff_sink=None):
        """整批传播推进一次：先按序处理回执，再逐订阅者拉取并计算生效视图。"""
        t0 = time.perf_counter()
        count = sum(1 for c in self.confirmed.values() if c < self.latest)
        self.unconverged_series.append(count)
        for ltime, sid, version in acks:
            if self.apply_ack(sid, ltime, version) and self.confirmed[sid] == self.latest:
                count -= 1
            self.unconverged_series.append(count)
        self.pull_base = dict(self.position)
        t1 = time.perf_counter()

        for sid in self.inputs.subscribers:
            entries = self.diff_for(sid, mutate=True)
            categories = {}
            tombstones = []
            for e in entries:
                categories[e["category"]] = categories.get(e["category"], 0) + 1
                if e["category"] == CAT_REWRITE:
                    tombstones.append(e["tombstone"] | {"key": e["key"],
                                                        "value": e["value"]})
            self.diff_summaries[sid] = {
                "count": len(entries),
                "categories": categories,
                "tombstones": tombstones,
            }
            if diff_sink is not None:
                diff_sink(sid, entries)
        t2 = time.perf_counter()

        self.view_digests = self._compute_view_digests()
        self.unconverged = {sid: self.latest - c
                            for sid, c in self.confirmed.items() if c < self.latest}
        t3 = time.perf_counter()

        self.timings = {
            "ack_phase_sec": round(t1 - t0, 6),
            "diff_phase_sec": round(t2 - t1, 6),
            "view_phase_sec": round(t3 - t2, 6),
            "total_sec": round(t3 - t0, 6),
        }

    def _compute_view_digests(self):
        """按确认版本分组，单次顺序重放计算各订阅者生效视图摘要。"""
        targets = {}
        for sid, c in self.confirmed.items():
            targets.setdefault(c, []).append(sid)
        view = dict(self.snapshot)
        digests = {}
        idx = 0
        events = self.events
        n = len(events)
        for version in sorted(targets):
            while idx < n and events[idx].version <= version:
                e = events[idx]
                if e.op == OP_SET:
                    view[e.key] = e.value
                else:
                    view.pop(e.key, None)
                idx += 1
            digest = digest_view(view)
            for sid in targets[version]:
                digests[sid] = digest
        return digests

    # ---------- 值班员回查 ----------

    def review(self, sid):
        """回看某终端：本轮差异键及类别、确认版本、滞后版本数、无效回执与墓碑冲突。"""
        if sid not in self.inputs.subscribers:
            raise KeyError(f"订阅者不在清单内: {sid}")
        entries = self.diff_for(sid, base=self.pull_base[sid], mutate=False)
        return {
            "subscriber": sid,
            "confirmed_version": self.confirmed[sid],
            "latest_version": self.latest,
            "lag_versions": self.latest - self.confirmed[sid],
            "pull_base": self.pull_base[sid],
            "diff_entries": entries,
            "invalid_acks": [a for a in self.invalid_acks if a["subscriber"] == sid],
            "tombstone_conflicts": self.diff_summaries.get(sid, {}).get("tombstones", []),
        }
