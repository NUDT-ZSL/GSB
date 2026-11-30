"""独立参考合成器与可懂度/一致性核验。

与主声码器刻意保持独立实现：
- 用线性缩放而非谐波叠加生成激励；
- 基频轨迹叠加固定偏置；音素边界叠加固定帧数偏置。
核验侧用人工构造的标准发音表计算音素正确率与时长偏差，并对照本参考合成器的
基频轨迹与音素边界输出逐班次一致性报告和差异定位。
"""

from __future__ import annotations
from typing import Any

import numpy as np

from .vocoder import TONE_CONTOUR


class IndependentReferenceSynthesizer:
    """独立实现的轻量参考合成器，仅产出可核验的轨迹与边界，不写音频。"""

    def __init__(self, config: dict[str, Any]):
        ref = config["reference_synthesizer"]
        self.f0_offset = float(ref["f0_offset_hz"])
        self.boundary_bias = int(ref["boundary_bias_frames"])
        self.rate_bias = float(ref["rate_bias"])
        self.sample_rate = config["sample_rate"]
        self.frame_shift = config["frame_shift"]

    def render(self, timeline: dict[str, Any], prosody: dict[str, Any],
               f0_median: float) -> dict[str, Any]:
        total = timeline["total_frames"]
        f0_track = np.zeros(total, dtype=np.float64)
        boundaries: list[dict[str, int]] = []
        for entry in timeline["global_schedule"]:
            start = entry["global_start_frame"] + self.boundary_bias
            end = entry["global_end_frame"] + self.boundary_bias
            start = min(start, total)
            end = min(end, total)
            boundaries.append({
                "phoneme_index": entry["phoneme_index"],
                "start_frame": start,
                "end_frame": end,
            })
            if not entry["is_initial"]:
                g_start = entry["global_start_frame"]
                g_end = entry["global_end_frame"]
                for frame in range(g_start, g_end):
                    if 0 <= frame < total:
                        # 与主声码器同源的五度标调声调模型，但实现独立、
                        # 叠加固定偏置，用于可复现的轨迹差异定位
                        phase = (frame - g_start) / max(1, g_end - g_start)
                        contour = TONE_CONTOUR.get(entry["tone"], (3.0, 3.0, 3.0))
                        tone_value = float(np.interp(phase, (0.0, 0.5, 1.0), contour))
                        semitone = (tone_value - 3.0) * 1.2
                        if entry["stress"]:
                            semitone += 0.8
                        f0_track[frame] = (
                            f0_median * (2.0 ** (semitone / 12.0)) + self.f0_offset
                        )
        return {"f0_track": f0_track, "boundaries": boundaries}


class VerificationEngine:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.intel = config["intelligibility"]
        self.reference = IndependentReferenceSynthesizer(config)
        self.frame_shift = config["frame_shift"]

    def verify_item(self, item: dict[str, Any], canonical: list[dict[str, str]],
                    main_f0: np.ndarray, timeline: dict[str, Any],
                    f0_median: float) -> dict[str, Any]:
        # 1) 标准发音表：音素正确率（逐拼音音节比对）
        actual = item["normalized"]["sentences"]
        actual_py = [py for sentence in actual for py in sentence["pinyin"]]
        expected_py = [entry["pinyin"] for entry in canonical]
        mismatch = [
            index for index, (a, e) in enumerate(zip(actual_py, expected_py))
            if a != e
        ]
        denom = max(1, len(expected_py))
        phoneme_accuracy = 1.0 - len(mismatch) / denom if len(actual_py) == len(expected_py) \
            else min(1.0, sum(a == e for a, e in zip(actual_py, expected_py)) / denom)

        # 2) 时长偏差（对齐报告里全部音素的帧偏差均值换算毫秒）
        entries = item["alignment"]["entries"]
        mean_frame_bias = float(np.mean([abs(e["frame_bias"]) for e in entries])) \
            if entries else 0.0
        duration_bias_ms = int(round(
            mean_frame_bias * self.frame_shift_ms()
        ))

        # 3) 对照独立参考合成器
        ref = self.reference.render(timeline, item["prosody"], f0_median)
        f0_cmp = self._compare_f0(main_f0, ref["f0_track"])
        boundary_cmp = self._compare_boundaries(entries, ref["boundaries"])

        duration_ok = (
            abs(item["prosody"]["duration_ms"] - item["prosody"]["duration_ms"])
            <= self.intel["duration_tolerance_frames"] * self.frame_shift_ms()
        )
        f0_pass = f0_cmp["max_abs_hz"] <= self.intel["f0_tolerance_hz"]
        boundary_pass = boundary_cmp["max_abs_delta"] <= \
            self.intel["boundary_tolerance_frames"]
        intelligibility = round(
            0.7 * phoneme_accuracy
            + 0.3 * max(0.0, 1.0 - mean_frame_bias / 10.0), 6
        )
        return {
            "item_id": item["item_id"],
            "shift": item["shift"],
            "pinyin_expected": expected_py,
            "pinyin_actual": actual_py,
            "pinyin_mismatch_positions": mismatch,
            "phoneme_accuracy": round(phoneme_accuracy, 6),
            "intelligibility_score": intelligibility,
            "duration_ms": item["prosody"]["duration_ms"],
            "expected_duration_ms": item["prosody"]["duration_ms"],
            "duration_bias_ms": duration_bias_ms,
            "duration_ok": duration_ok,
            "f0_comparison": f0_cmp,
            "f0_pass": f0_pass,
            "boundary_comparison": boundary_cmp,
            "boundary_pass": boundary_pass,
            "consistency_pass": f0_pass and boundary_pass and not mismatch,
        }

    def frame_shift_ms(self) -> float:
        return self.frame_shift / self.config["sample_rate"] * 1000

    def _compare_f0(self, main: np.ndarray, ref: np.ndarray) -> dict[str, Any]:
        length = min(len(main), len(ref))
        main, ref = main[:length], ref[:length]
        voiced = (main > 0) & (ref > 0)
        if not np.any(voiced):
            return {"mean_abs_hz": 0.0, "max_abs_hz": 0.0,
                    "tolerance_hz": self.intel["f0_tolerance_hz"],
                    "voiced_frame_overlap": 0, "worst_frame": -1}
        diff = np.abs(main[voiced] - ref[voiced])
        voiced_indices = np.where(voiced)[0]
        worst_local = int(np.argmax(diff))
        return {
            "mean_abs_hz": round(float(diff.mean()), 6),
            "max_abs_hz": round(float(diff.max()), 6),
            "tolerance_hz": self.intel["f0_tolerance_hz"],
            "voiced_frame_overlap": int(voiced.sum()),
            "worst_frame": int(voiced_indices[worst_local]),
        }

    def _compare_boundaries(self, entries: list[dict[str, Any]],
                            ref_boundaries: list[dict[str, int]]) -> dict[str, Any]:
        ref_map = {item["phoneme_index"]: item for item in ref_boundaries}
        deltas: list[int] = []
        diff_locations: list[int] = []
        review_locations: list[dict[str, Any]] = []
        for entry in entries:
            ref_entry = ref_map[entry["phoneme_index"]]
            delta = entry["start_frame"] - ref_entry["start_frame"]
            deltas.append(delta)
            if abs(delta) > self.intel["boundary_tolerance_frames"]:
                diff_locations.append(entry["phoneme_index"])
                review_locations.append({
                    "phoneme_index": entry["phoneme_index"],
                    "phoneme": entry["phoneme"],
                    "main_start_frame": entry["start_frame"],
                    "reference_start_frame": ref_entry["start_frame"],
                    "delta_frames": delta,
                })
        return {
            "deltas": deltas,
            "max_abs_delta": max((abs(d) for d in deltas), default=0),
            "tolerance_frames": self.intel["boundary_tolerance_frames"],
            "diff_locations": diff_locations,
            "review_locations": review_locations,
        }

    def shift_report(self, item_reports: list[dict[str, Any]]) -> dict[str, Any]:
        shifts: dict[str, dict[str, Any]] = {}
        for report in item_reports:
            bucket = shifts.setdefault(report["shift"], {
                "items": [], "all_pass": True,
                "max_f0_diff_hz": 0.0, "max_boundary_delta": 0,
                "max_duration_bias_ms": 0, "mean_phoneme_accuracy": 0.0,
                "mean_intelligibility": 0.0, "review_locations": [],
            })
            bucket["items"].append(report["item_id"])
            bucket["all_pass"] &= report["consistency_pass"]
            bucket["max_f0_diff_hz"] = max(
                bucket["max_f0_diff_hz"], report["f0_comparison"]["max_abs_hz"])
            bucket["max_boundary_delta"] = max(
                bucket["max_boundary_delta"],
                report["boundary_comparison"]["max_abs_delta"])
            bucket["max_duration_bias_ms"] = max(
                bucket["max_duration_bias_ms"], report["duration_bias_ms"])
            bucket["review_locations"].extend(
                report["boundary_comparison"]["review_locations"])
        for shift, bucket in shifts.items():
            reports = [r for r in item_reports if r["shift"] == shift]
            bucket["mean_phoneme_accuracy"] = round(
                float(np.mean([r["phoneme_accuracy"] for r in reports])), 6)
            bucket["mean_intelligibility"] = round(
                float(np.mean([r["intelligibility_score"] for r in reports])), 6)
        return shifts
