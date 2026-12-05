"""Two-run byte-for-byte deterministic generation check."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from .generator import generate_sample
from .io_utils import all_file_hashes, write_json


def check_reproducibility(
    config_path: Path | str,
    output_dir: Path | str,
) -> dict[str, Any]:
    """Generate twice in isolated directories and compare every byte."""

    output_dir = Path(output_dir)
    with tempfile.TemporaryDirectory(prefix="film_restorer_repro_") as temp:
        root = Path(temp)
        first = root / "run_a"
        second = root / "run_b"
        generate_sample(config_path, first)
        generate_sample(config_path, second)
        hashes_a = all_file_hashes(first)
        hashes_b = all_file_hashes(second)
        relative_paths = sorted(set(hashes_a) | set(hashes_b))
        mismatches = [
            relative
            for relative in relative_paths
            if hashes_a.get(relative) != hashes_b.get(relative)
        ]
        report = {
            "status": "PASS" if not mismatches else "FAIL",
            "byte_identical": bool(not mismatches),
            "file_count": len(relative_paths),
            "files": {
                relative: {
                    "run_a_sha256": hashes_a.get(relative),
                    "run_b_sha256": hashes_b.get(relative),
                }
                for relative in relative_paths
            },
            "mismatched_files": mismatches,
            "first_mismatch": mismatches[0] if mismatches else None,
            "method": "generate twice from the same integer seed; compare every file SHA-256",
        }
        write_json(output_dir / "reproducibility.json", report)
        return report

