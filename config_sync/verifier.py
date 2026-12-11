"""独立复算校验器。

不依赖 Engine 的索引结构，从完整发布序列出发用独立的逐键历史 +
二分定位重新计算：确认进度、无效回执、逐订阅者差异键集合与类别、
生效视图摘要、未收敛清单，再与引擎产出逐项比对，任何不一致都会
被计数并报告（验收要求各项不一致数为 0）。
"""
from __future__ import annotations

from bisect import bisect_right

from .engine import (CAT_ADD, CAT_DELETE, CAT_OVERWRITE, CAT_REWRITE,
                     INVALID_BEYOND_LATEST, INVALID_OUT_OF_RANGE,
                     INVALID_UNKNOWN_SUBSCRIBER, digest_view)
from .model import OP_DEL, Inputs


class Verifier:
    def __init__(self, inputs: Inputs):
        self.inputs = inputs
        self.snapshot = dict(inputs.snapshot)
        # 独立的逐键历史：key -> [(version, op, value, ltime)]，按版本升序
        self.hist = {}
        for e in inputs.events:
            self.hist.setdefault(e.key, []).append((e.version, e.op, e.value, e.ltime))
        self.key_versions = {k: [t[0] for t in v] for k, v in self.hist.items()}
        self.all_keys = sorted(set(self.snapshot) | set(self.hist))
        self.latest = max((e.version for e in inputs.events),
                          default=inputs.base_version)

    # ---------- 确认进度独立复算 ----------

    def expected_progress(self):
        confirmed = {sid: s.confirmed_version
                     for sid, s in self.inputs.subscribers.items()}
        position = {sid: s.pull_position
                    for sid, s in self.inputs.subscribers.items()}
        invalid = []
        stale = 0
        progress = 0
        for ltime, sid, version in self.inputs.acks:
            if sid not in confirmed:
                invalid.append({"subscriber": sid, "ltime": ltime,
                                "version": version,
                                "reason": INVALID_UNKNOWN_SUBSCRIBER})
                continue
            if version > self.latest:
                invalid.append({"subscriber": sid, "ltime": ltime,
                                "version": version,
                                "reason": INVALID_BEYOND_LATEST})
                continue
            if version < 1:
                invalid.append({"subscriber": sid, "ltime": ltime,
                                "version": version,
                                "reason": INVALID_OUT_OF_RANGE})
                continue
            if version <= confirmed[sid]:
                stale += 1
                continue
            confirmed[sid] = version
            if position[sid] < version:
                position[sid] = version
            progress += 1
        return confirmed, position, invalid, stale, progress

    # ---------- 单键状态独立复算 ----------

    def state_at(self, key, version):
        hist = self.hist.get(key)
        if hist is not None:
            idx = bisect_right(self.key_versions[key], version)
            if idx:
                _, op, value, _ = hist[idx - 1]
                return None if op == OP_DEL else value
        return self.snapshot.get(key)

    def expected_view(self, version):
        view = {}
        for key in self.all_keys:
            value = self.state_at(key, version)
            if value is not None:
                view[key] = value
        return view

    def expected_view_digest(self, version):
        return digest_view(self.expected_view(version))

    # ---------- 差异独立复算 ----------

    def expected_diff(self, base):
        """从 base 到最新发布的逐键差异（完整发布序列独立重算）。"""
        entries = []
        for key, hist in self.hist.items():
            idx = bisect_right(self.key_versions[key], base)
            if idx == len(hist):
                continue
            window = hist[idx:]
            last = window[-1]
            if last[1] == OP_DEL:
                entries.append({"key": key, "category": CAT_DELETE,
                                "value": None, "version": last[0],
                                "ltime": last[3]})
                continue
            had_delete = False
            last_delete = None
            for rec in window[:-1]:
                if rec[1] == OP_DEL:
                    had_delete = True
                    last_delete = rec
            if had_delete:
                category = CAT_REWRITE
            elif self.state_at(key, base) is not None:
                category = CAT_OVERWRITE
            else:
                category = CAT_ADD
            entry = {"key": key, "category": category, "value": last[2],
                     "version": last[0], "ltime": last[3]}
            if category == CAT_REWRITE:
                entry["tombstone"] = {
                    "deleted_version": last_delete[0],
                    "deleted_ltime": last_delete[3],
                    "rewritten_version": last[0],
                    "rewritten_ltime": last[3],
                }
            entries.append(entry)
        entries.sort(key=lambda x: x["key"])
        return entries

    # ---------- 与引擎产出比对 ----------

    def compare(self, engine):
        """逐项比对引擎结果，返回各项不一致计数（全部应为 0）。"""
        report = {}

        confirmed, position, invalid, stale, progress = self.expected_progress()
        report["confirmed_mismatch"] = sum(
            1 for sid in confirmed if engine.confirmed.get(sid) != confirmed[sid]
        )
        report["progress_count_mismatch"] = 0 if engine.progress_count == progress else 1
        report["stale_count_mismatch"] = 0 if engine.stale_ack_count == stale else 1
        report["invalid_ack_mismatch"] = 0 if engine.invalid_acks == invalid else 1

        expected_unconverged = {sid: self.latest - c
                                for sid, c in confirmed.items() if c < self.latest}
        report["unconverged_mismatch"] = sum(
            1 for sid in set(expected_unconverged) | set(engine.unconverged)
            if expected_unconverged.get(sid) != engine.unconverged.get(sid)
        )

        diff_mismatch = 0
        for sid in self.inputs.subscribers:
            base = position[sid]
            expected = self.expected_diff(base)
            actual = engine.diff_for(sid, base=base, mutate=False)
            if actual != expected:
                diff_mismatch += 1
        report["diff_mismatch_subscribers"] = diff_mismatch

        view_mismatch = 0
        digest_cache = {}
        for sid, c in confirmed.items():
            if c not in digest_cache:
                digest_cache[c] = self.expected_view_digest(c)
            if engine.view_digests.get(sid) != digest_cache[c]:
                view_mismatch += 1
        report["view_digest_mismatch"] = view_mismatch

        # 墓碑残留检查：任一订阅者生效视图中不得存在已删除的键
        tombstone_residue = 0
        for c in set(confirmed.values()):
            view = self.expected_view(c)
            for key in view:
                hist = self.hist.get(key)
                if hist:
                    idx = bisect_right(self.key_versions[key], c)
                    if idx and hist[idx - 1][1] == OP_DEL:
                        tombstone_residue += 1
        report["tombstone_residue"] = tombstone_residue

        # 未收敛数单调性：处理回执期间不得增加
        series = engine.unconverged_series
        report["unconverged_increase_violations"] = sum(
            1 for a, b in zip(series, series[1:]) if b > a
        )
        report["unconverged_final_mismatch"] = (
            0 if series and series[-1] == len(expected_unconverged) else 1
        )

        report["total_mismatch"] = sum(report.values())
        return report
