"""第 5 条性能测试用的 >=100MiB 观测报文流（固定种子、直接落盘）。"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from . import config

_WELLS = [f"W{index:05d}" for index in range(64)]
_ITEMS = ("COD", "NH3N", "TP", "TN", "pH", "浊度", "氨氮", "化学需氧量", "总磷", "水温", "BOD")
_NUM_FORMS = ("12.34", "0.08", "7.2", "1.25e3", "3.4e-2", "1.23E-4", "2.5e+3", "0.0001", "1e10")


def build_perf_stream(
    path: Any = config.PERF_STREAM_PATH,
    target_bytes: int = config.PERF_TARGET_BYTES,
    seed: int = config.PERF_SEED,
) -> tuple[int, int]:
    """生成至少 target_bytes 字节的合法观测流，返回 (实际字节数, 对象数)。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    written = 0
    object_count = 0
    with open(path, "wb", buffering=1 << 20) as handle:
        index = 0
        while written < target_bytes:
            well = _WELLS[index % len(_WELLS)]
            hour = 8 + (index % 16)
            minute = (index * 7) % 60
            second = (index * 13) % 60
            level = 9.0 + rng.random() * 6.0
            item_count = 4 + rng.randrange(4)
            chosen = rng.sample(_ITEMS, item_count)
            item_parts = []
            for name in chosen:
                # 中文键以原始 UTF-8 写入；切分方案（逐字节）会切开多字节序列
                key_text = json_quote_simple(name)
                number = rng.choice(_NUM_FORMS) if rng.random() < 0.2 else f"{rng.uniform(0.01, 40.0):.3f}"
                item_parts.append(f"{key_text}:{number}")
            lab = "{" + ",".join(item_parts) + "}"
            parts = [
                f'{{"well_id":"{well}"',
                f'"sample_time":"2026-12-09T{hour:02d}:{minute:02d}:{second:02d}+08:00"',
            ]
            if index % 5 == 0:
                parts.append(f'"water_level":{level - 0.4:.3f}')
            parts.append(f'"water_level":{level:.3f}')
            if index % 17 == 0:
                parts.append(f'"water_level":{level + 0.4:.3f}')
            if index % 3 == 0:
                parts.append(f'"flow":{rng.choice(_NUM_FORMS)}')
            parts.append(f'"lab_items":{lab}')
            if index % 4 == 0:
                parts.append('"meta":{"vendor":"HYDRO","fw":"v2.3.1","geo":{"lat":30.12,"lon":114.30}}')
            if index % 6 == 0:
                parts.append('"flags":[true,false,null]')
            parts.append('"active":true')
            obj = (",".join(parts) + "}").encode("utf-8")
            if index:
                handle.write(b"\n")
                written += 1
            handle.write(obj)
            written += len(obj)
            object_count += 1
            index += 1
    return written, object_count


def json_quote_simple(name: str) -> str:
    """生成 JSON 字符串 token 文本（中文保持原始 UTF-8，由 encode 处理）。"""
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
