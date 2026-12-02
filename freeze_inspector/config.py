"""演示序列的可配置参数（全部为显式参数，保证可重放）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SequenceConfig:
    """井筒/换热演示序列配置。

    freeze_segments 的元素为 (anchor, length, kind)：
    anchor/length 为帧号与持续帧数；kind 取 "link"（链路冻结）或
    "gap_link"（跨越时间戳间断的链路冻结，会被间断切成两个真值区间）。
    static_segments 的元素为 (start, length)，表示真实静止镜头。
    """

    sequence_name: str = "demo_sequence_v1"
    sequence_version: str = "v1"
    scene: str = "borehole"
    frame_count: int = 96
    frame_height: int = 48
    frame_width: int = 64
    seed: int = 20261203
    noise_amplitude: int = 2
    frame_interval_ms: int = 40
    gap_after_frame: int = 39
    gap_extra_ms: int = 400
    freeze_segments: tuple[tuple[int, int, str], ...] = (
        (12, 8, "link"),
        (24, 2, "link"),
        (36, 9, "gap_link"),
        (66, 5, "link"),
    )
    static_segments: tuple[tuple[int, int], ...] = (
        (50, 8),
        (71, 6),
    )
    grid_rows: int = 16
    grid_cols: int = 16
    quant_step: int = 4
    diff_threshold: int = 100

    def frame_ids(self) -> list[int]:
        return list(range(self.frame_count))

    def timestamps_ms(self) -> list[int]:
        """逐帧解码时间戳（整数毫秒），间断处插入固定额外延迟。"""
        stamps: list[int] = []
        for frame_id in range(self.frame_count):
            stamp = frame_id * self.frame_interval_ms
            if frame_id > self.gap_after_frame:
                stamp += self.gap_extra_ms
            stamps.append(int(stamp))
        return stamps
