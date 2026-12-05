from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .config import load_config
from .dataset import load_dataset
from .generate import generate_dataset
from .incremental import run_revision_workflow
from .io_utils import canonical_json, read_json, sha256_file, stable_hash, write_json
from .pipeline import run_full_pipeline

COMPARED_REPORTS = [
    "offset_table.json",
    "mapping_table.json",
    "action_alignment.json",
    "switch_list.json",
    "conflict_list.json",
]


def check_generation_reproducible(config_path: str | None, work_root: Path) -> dict[str, Any]:
    gen_a = work_root / "gen_a"
    gen_b = work_root / "gen_b"
    manifest_a = generate_dataset(config_path, gen_a)
    manifest_b = generate_dataset(config_path, gen_b)

    files_a = sorted(p.relative_to(gen_a).as_posix() for p in gen_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(gen_b).as_posix() for p in gen_b.rglob("*") if p.is_file())
    file_list_equal = files_a == files_b

    byte_diffs: list[str] = []
    hash_rows: list[dict[str, str]] = []
    for rel in files_a:
        hash_a = sha256_file(gen_a / rel)
        hash_b = sha256_file(gen_b / rel)
        hash_rows.append({"path": rel, "sha256_run_a": hash_a, "sha256_run_b": hash_b, "identical": hash_a == hash_b})
        if hash_a != hash_b:
            byte_diffs.append(rel)
    return {
        "entry": "generate_dataset(同配置同种子) 连续两次",
        "file_count_a": len(files_a),
        "file_count_b": len(files_b),
        "file_list_equal": bool(file_list_equal),
        "all_files_byte_identical": not byte_diffs and file_list_equal,
        "byte_diff_files": byte_diffs,
        "file_hashes": hash_rows,
        "seed": manifest_a["seed"],
    }


def check_pipeline_reproducible(data_dir: Path, work_root: Path) -> dict[str, Any]:
    out_a = work_root / "run_a"
    out_b = work_root / "run_b"
    run_full_pipeline(data_dir, out_a)
    run_full_pipeline(data_dir, out_b)

    report_rows = []
    all_identical = True
    for name in COMPARED_REPORTS:
        payload_a = read_json(out_a / name)
        payload_b = read_json(out_b / name)
        identical = canonical_json(payload_a) == canonical_json(payload_b)
        all_identical = all_identical and identical
        report_rows.append(
            {
                "report": name,
                "hash_run_a": stable_hash(payload_a),
                "hash_run_b": stable_hash(payload_b),
                "identical": bool(identical),
            }
        )

    dataset = load_dataset(data_dir)
    analysis_a = None
    from .pipeline import analyze_dataset

    analysis = analyze_dataset(dataset)
    demo = dataset["cfg"].get("revision_demo")
    inc_a = run_revision_workflow(
        dataset, analysis, demo["camera_id"], int(demo["revised_start_offset_ms"]), reason=demo.get("reason")
    )
    inc_b = run_revision_workflow(
        dataset, analysis, demo["camera_id"], int(demo["revised_start_offset_ms"]), reason=demo.get("reason")
    )
    inc_identical = canonical_json(inc_a) == canonical_json(inc_b)
    all_identical = all_identical and inc_identical
    report_rows.append(
        {
            "report": "incremental_report.json (局部重算一致性报告)",
            "hash_run_a": stable_hash(inc_a),
            "hash_run_b": stable_hash(inc_b),
            "identical": bool(inc_identical),
        }
    )
    return {
        "entry": "同一素材目录下分析链连续两次重跑",
        "all_reports_item_identical": bool(all_identical),
        "reports": report_rows,
    }


def run_determinism_check(
    config_path: str | None = None,
    output_dir: str | Path | None = None,
    keep_work: bool = False,
) -> dict[str, Any]:
    cfg = load_config(config_path)
    out = Path(output_dir) if output_dir else Path(cfg.get("paths", {}).get("output_dir", "output"))
    if not out.is_absolute():
        from .config import REPO_ROOT

        out = REPO_ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    work_root = Path(tempfile.mkdtemp(prefix="dance-determinism-"))
    try:
        gen_check = check_generation_reproducible(config_path, work_root)
        data_dir = work_root / "gen_a"
        pipe_check = check_pipeline_reproducible(data_dir, work_root)
        report = {
            "schema": "dance-workbench/determinism-report/v1",
            "seed": cfg["seed"],
            "generation_reproducibility": gen_check,
            "pipeline_reproducibility": pipe_check,
            "overall_stable": bool(
                gen_check["all_files_byte_identical"] and pipe_check["all_reports_item_identical"]
            ),
            "compared_outputs": COMPARED_REPORTS + ["incremental_report.json"],
        }
        write_json(out / "determinism_report.json", report)
        if keep_work:
            shutil.copytree(work_root, out / "determinism_work", dirs_exist_ok=True)
        return report
    finally:
        if not keep_work:
            shutil.rmtree(work_root, ignore_errors=True)
