"""固定种子合成照片副本元数据与初始节点映射。"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from pathlib import Path

from .config import (
    DATASET_MANIFEST_FILE,
    DEFAULT_DATA_DIR,
    DEFAULT_NODE_COUNT,
    DEFAULT_SEED,
    INITIAL_NODES_FILE,
    METADATA_FILE,
)
from .persistence import write_json, write_text


@dataclass(frozen=True, slots=True)
class DirectoryProfile:
    label: str
    shot_date: str
    replica_count: int
    mean_size: int
    size_jitter: float


def default_profiles() -> tuple[DirectoryProfile, ...]:
    """热门日期目录承载大量高分辨率连拍，冷目录规模小，形成已知倾斜。"""

    return (
        DirectoryProfile("2026-11-20_wedding_hall_a", "2026-11-20", 1800, 24_000_000, 0.28),
        DirectoryProfile("2026-11-20_wedding_hall_b", "2026-11-20", 1500, 22_000_000, 0.30),
        DirectoryProfile("2026-11-21_studio_portrait", "2026-11-21", 1200, 20_000_000, 0.25),
        DirectoryProfile("2026-11-22_cityscape", "2026-11-22", 420, 12_000_000, 0.35),
        DirectoryProfile("2026-11-23_night_market", "2026-11-23", 360, 11_000_000, 0.35),
        DirectoryProfile("2026-11-24_museum", "2026-11-24", 300, 9_000_000, 0.30),
        DirectoryProfile("2026-11-25_park_family", "2026-11-25", 260, 8_000_000, 0.30),
        DirectoryProfile("2026-11-26_airshow", "2026-11-26", 240, 10_000_000, 0.32),
        DirectoryProfile("2026-11-27_coastline", "2026-11-27", 210, 7_500_000, 0.28),
        DirectoryProfile("2026-11-28_documentary", "2026-11-28", 180, 7_000_000, 0.25),
        DirectoryProfile("2026-11-29_archive_scan", "2026-11-29", 120, 5_000_000, 0.20),
        DirectoryProfile("2026-11-30_backup_roll", "2026-11-30", 90, 4_000_000, 0.18),
    )


def initial_node_for_directory(directory_label: str, node_count: int) -> str:
    """模拟现状：按目录哈希把整目录副本压到单一节点。"""

    digest = hashlib.sha256(directory_label.encode("utf-8")).hexdigest()
    index = int(digest, 16) % node_count
    return f"node-{index:02d}"


def _malformed_lines() -> tuple[tuple[int, str], ...]:
    return (
        (3, ""),
        (700, "archive/2026-11-20/dup/shot_000700.jpg|20000000|2026-11-20"),
        (1450, "archive/2026-11-20/dup/shot_001450.jpg|not-a-number|2026-11-20|2026-11-20_wedding_hall_a"),
        (2600, "archive/2026-11-21/dup/shot_002600.jpg|0|2026-11-21|2026-11-21_studio_portrait"),
        (3300, "archive/2026-11-22/dup/shot_003300.jpg|-500|2026-11-22|2026-11-22_cityscape"),
        (4200, "archive/2026-11-24/dup/shot_004200.jpg|9000000||2026-11-24_museum"),
        (5100, "   "),
    )


def generate_dataset(
    data_dir: str | Path = DEFAULT_DATA_DIR,
    seed: int = DEFAULT_SEED,
    node_count: int = DEFAULT_NODE_COUNT,
) -> dict[str, object]:
    """生成确定性的元数据文件、初始节点映射与清单。"""

    rng = random.Random(seed)
    output_dir = Path(data_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    profiles = default_profiles()

    valid_lines: list[str] = []
    expected_records: list[dict[str, object]] = []
    for profile in profiles:
        for local_index in range(profile.replica_count):
            size = max(
                1,
                int(rng.gauss(profile.mean_size, profile.mean_size * profile.size_jitter)),
            )
            camera = rng.choice(("camA", "camB", "camC"))
            file_path = (
                f"archive/{profile.shot_date}/{profile.label}/"
                f"{camera}/shot_{local_index:06d}.jpg"
            )
            valid_lines.append(f"{file_path}|{size}|{profile.shot_date}|{profile.label}")
            expected_records.append(
                {
                    "file_path": file_path,
                    "size_bytes": size,
                    "shot_date": profile.shot_date,
                    "directory_label": profile.label,
                }
            )

    lines: list[str] = []
    cursor = 0
    for target_line, raw_line in _malformed_lines():
        valid_index = target_line - 1
        lines.extend(valid_lines[cursor:valid_index])
        lines.append(raw_line)
        cursor = valid_index
    lines.extend(valid_lines[cursor:])

    metadata_path = output_dir / METADATA_FILE
    write_text(metadata_path, "\n".join(lines) + "\n")

    nodes = tuple(f"node-{index:02d}" for index in range(node_count))
    initial_mapping = {
        profile.label: initial_node_for_directory(profile.label, node_count)
        for profile in profiles
    }
    csv_lines = ["directory_label,initial_node"]
    for label in sorted(initial_mapping):
        csv_lines.append(f"{label},{initial_mapping[label]}")
    write_text(output_dir / INITIAL_NODES_FILE, "\n".join(csv_lines) + "\n")

    expected_by_directory: dict[str, dict[str, int]] = {}
    for record in expected_records:
        label = str(record["directory_label"])
        bucket = expected_by_directory.setdefault(label, {"replica_count": 0, "total_bytes": 0})
        bucket["replica_count"] += 1
        bucket["total_bytes"] += int(record["size_bytes"])

    manifest = {
        "seed": seed,
        "node_count": node_count,
        "nodes": nodes,
        "metadata_file": METADATA_FILE,
        "initial_nodes_file": INITIAL_NODES_FILE,
        "expected_valid_records": len(expected_records),
        "expected_rejected_records": len(_malformed_lines()),
        "expected_directory_stats": expected_by_directory,
        "initial_node_by_directory": initial_mapping,
    }
    write_json(output_dir / DATASET_MANIFEST_FILE, manifest)
    return manifest
