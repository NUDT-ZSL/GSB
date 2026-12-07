from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from tomato_edit.config import preset_for
from tomato_edit.generator import build_dataset
from tomato_edit.io import list_relative_files, sha256_file


def make_temp(testcase: Any, prefix: str = "tomato_edit_test_") -> Path:
    path = Path(tempfile.mkdtemp(prefix=prefix))
    testcase.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def build_tiny(
    root: Path,
    name: str,
    *,
    seed: int = 777,
    frames: int | None = None,
    width: int = 160,
    height: int = 120,
    anomaly_frames: tuple[int, ...] | None = (5,),
    drop_masks: tuple[int, ...] | None = None,
    duplicate_timestamps: tuple[int, ...] | None = None,
    overwrite: bool = True,
) -> Path:
    preset = preset_for(name)
    return build_dataset(
        root / name,
        preset,
        seed=seed,
        overwrite=overwrite,
        frames=frames,
        width=width,
        height=height,
        anomaly_frames=anomaly_frames,
        drop_masks=drop_masks,
        duplicate_timestamps=duplicate_timestamps,
    )


def assert_trees_identical(testcase: Any, a: Path, b: Path) -> None:
    files_a = set(list_relative_files(a))
    files_b = set(list_relative_files(b))
    testcase.assertEqual(files_a, files_b)
    for rel in sorted(files_a):
        testcase.assertEqual(
            sha256_file(a / rel),
            sha256_file(b / rel),
            f"byte mismatch: {rel}",
        )
