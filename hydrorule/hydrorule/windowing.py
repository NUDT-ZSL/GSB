"""固定分析窗口生成与时间戳归属判定。"""

from typing import List, Optional, Sequence

from .models import Window


def build_fixed_windows(
    start_ts: int, window_seconds: int, window_count: int
) -> List[Window]:
    return [
        Window(f"W{index}", start_ts + index * window_seconds,
               start_ts + (index + 1) * window_seconds)
        for index in range(window_count)
    ]


def locate_window(ts: int, windows: Sequence[Window]) -> Optional[Window]:
    for window in windows:
        if window.contains(ts):
            return window
    return None

