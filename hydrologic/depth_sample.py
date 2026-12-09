"""第 4 条专用：按规定深度注入超限顶层对象的确定性样本。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import config
from .stream_gen import Emitter, K, Num, Str, _deep_members

# (顶层次序位置 0-based, 注入深度标签, 是否用数组链)
INJECTION_PLAN: list[tuple[int, int, bool]] = [
    (2, 9, False),
    (5, 10, True),
    (8, 11, False),
    (11, 12, True),
    (14, 13, False),
    (17, 9, True),
]
TOTAL_TOPS = 20


def build_depth_sample(seed: int = config.DEPTH_SAMPLE_SEED) -> tuple[bytes, dict[str, Any]]:
    emitter = Emitter(seed)
    injection_positions = {pos: (depth, via_array) for pos, depth, via_array in INJECTION_PLAN}
    normal_marker = 0
    expected_markers: list[int] = []

    for position in range(TOTAL_TOPS):
        prefix = b"\n" if position else b""
        if position in injection_positions:
            depth, via_array = injection_positions[position]
            label = f"{depth}{'A' if via_array else 'O'}{position}"
            emitter.add_top(
                f"injected_depth_{depth}",
                _deep_members(depth, label, via_array=via_array),
                prefix=prefix,
                well_id=f"W-DEEP-{label}",
            )
        else:
            normal_marker += 1
            marker = normal_marker
            expected_markers.append(marker)
            emitter.add_top(
                f"normal_after_injection_{marker:02d}",
                [
                    (K("well_id"), Str(f"W-OK-{marker:02d}")),
                    (K("marker"), Num(str(marker))),
                    (K("water_level"), Num(f"{10.0 + marker * 0.1:.2f}")),
                ],
                prefix=prefix if position else b"",
                well_id=f"W-OK-{marker:02d}",
            )

    injected = []
    plan_by_position = {pos: (depth, via) for pos, depth, via in INJECTION_PLAN}
    for position, top in enumerate(emitter.tops):
        if top["status"] == "depth_rejected":
            violation = top["depth_violation"] or {}
            injected.append(
                {
                    "seq": top["seq"],
                    "start": top["start"],
                    "end": top["end"],
                    "expected_category": config.DEPTH_ERROR_CATEGORY,
                    "declared_depth": plan_by_position.get(position, (None, None))[0],
                    "actual_max_depth": top["max_depth"],
                    "violation_at": violation.get("violation_at"),
                    "violation_depth": violation.get("violation_depth"),
                    "limit": config.MAX_NESTING_DEPTH,
                }
            )

    manifest = {
        "sample": "depth_injection",
        "seed": seed,
        "max_nesting_depth": config.MAX_NESTING_DEPTH,
        "total_top_objects": TOTAL_TOPS,
        "injected_count": len(injected),
        "expected_normal_markers": expected_markers,
        "injected": injected,
    }
    return bytes(emitter.buf), manifest


def write_depth_sample(out_dir: Any = config.DATA_DIR) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data, manifest = build_depth_sample()
    stream_path = out_dir / "depth_injection.bin"
    manifest_path = out_dir / "depth_injection_manifest.json"
    stream_path.write_bytes(data)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return stream_path, manifest_path
