"""Run the pixel/report equality acceptance check without external services."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.service import TaskService
from workbench.settings import build_paths, load_generation_config


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def run_generation(config, storyboard: str, seed: int, interrupted: bool):
    runtime = tempfile.mkdtemp(prefix="workbench-acceptance-")
    paths = build_paths(repository_root=ROOT, runtime_root=runtime)
    service = TaskService(config, paths, start_executor=False)
    task_id = service.submit(
        storyboard, seed=seed, storyboard_source="acceptance"
    )["task"]["id"]
    if interrupted:
        service.execute_task(task_id, interrupt_after=3)
        restarted = TaskService(config, paths, start_executor=False)
        restarted.execute_task(task_id)
        service = restarted
    else:
        service.execute_task(task_id)
    output = Path(runtime) / "outputs" / task_id
    return {
        "runtime": runtime,
        "task_id": task_id,
        "output": output,
        "report": json.loads((output / "report.json").read_text(encoding="utf-8")),
    }


def main() -> int:
    config = load_generation_config()
    storyboard = (
        ROOT / "data" / "storyboards" / "rainy_rooftop.txt"
    ).read_text(encoding="utf-8")
    seed = 20261201
    full = run_generation(config, storyboard, seed, interrupted=False)
    resumed = run_generation(config, storyboard, seed, interrupted=True)

    checks: dict[str, bool] = {
        "task_id_equal": full["task_id"] == resumed["task_id"],
        "report_equal": (
            (full["output"] / "report.json").read_bytes()
            == (resumed["output"] / "report.json").read_bytes()
        ),
        "generation_log_equal": (
            (full["output"] / "generation_log.json").read_bytes()
            == (resumed["output"] / "generation_log.json").read_bytes()
        ),
        "contact_sheet_equal": (
            (full["output"] / "contact_sheet.png").read_bytes()
            == (resumed["output"] / "contact_sheet.png").read_bytes()
        ),
    }
    pixel_checks = []
    for full_frame in sorted((full["output"] / "frames").glob("*.png")):
        resumed_frame = resumed["output"] / "frames" / full_frame.name
        full_pixels = np.asarray(Image.open(full_frame))
        resumed_pixels = np.asarray(Image.open(resumed_frame))
        pixel_checks.append(np.array_equal(full_pixels, resumed_pixels))
    raw_checks = [
        path.read_bytes()
        == (resumed["output"] / "raw" / path.name).read_bytes()
        for path in sorted((full["output"] / "raw").glob("*.png"))
    ]
    checks["all_frames_pixel_equal"] = all(pixel_checks) and bool(pixel_checks)
    checks["all_raw_frames_equal"] = all(raw_checks) and bool(raw_checks)
    report = full["report"]
    recomputable = (
        report["consistency"]["character"]["threshold"]
        == config["consistency"]["character_distance_max"]
        and report["consistency"]["tone"]["adjacent_threshold_deg"]
        == config["consistency"]["adjacent_hue_distance_max_deg"]
        and report["style"]["all_frames_in_constraints"]
    )
    checks["metrics_recomputable_and_style_valid"] = bool(recomputable)
    checks["execution_completed"] = (
        report["conclusion"]["failed_shot_count"] == 0
        and len(report["generation"]["frames"]) == 7
    )

    result = {
        "passed": all(checks.values()),
        "seed": seed,
        "task_id": full["task_id"],
        "checks": checks,
        "artifacts": {
            "full_runtime": full["runtime"],
            "resumed_runtime": resumed["runtime"],
            "full_report_sha256": file_sha256(full["output"] / "report.json"),
            "resumed_report_sha256": file_sha256(
                resumed["output"] / "report.json"
            ),
            "full_log_sha256": file_sha256(
                full["output"] / "generation_log.json"
            ),
            "resumed_log_sha256": file_sha256(
                resumed["output"] / "generation_log.json"
            ),
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
