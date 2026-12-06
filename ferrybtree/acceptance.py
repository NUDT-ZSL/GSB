"""验收辅助：固定种子重跑逐项一致性核对。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .btree import BTreeConfig
from .pipeline import run_pipeline


JSON_ARTIFACTS = [
    "error_report.json",
    "structural_events.json",
    "tree_snapshots.json",
    "validation_report.json",
    "reference_comparison.json",
    "run_summary.json",
]
JSONL_ARTIFACTS = ["operation_trace.jsonl"]
TEXT_ARTIFACTS = ["tree_structure_final.txt"]
SAMPLE_FILES = [
    "samples/ticket_events.jsonl",
    "samples/operation_script.json",
    "samples/generation_meta.json",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_rerun_check(
    workspace: str | Path,
    seed: int,
    config: BTreeConfig,
    echo: Any | None = None,
) -> dict[str, Any]:
    """以同一固定种子把整条序列在 ``output_recheck/`` 重跑一遍并逐项比对 JSON 产物。"""

    workspace = Path(workspace)
    before_hashes = {
        name: _sha256(workspace / name)
        for name in SAMPLE_FILES
        if (workspace / name).exists()
    }

    run_pipeline(
        workspace,
        seed=seed,
        config=config,
        out_dirname="output_recheck",
        generate=True,
        echo=echo,
    )

    after_hashes = {
        name: _sha256(workspace / name)
        for name in SAMPLE_FILES
        if (workspace / name).exists()
    }

    mismatches: list[dict[str, Any]] = []
    output_a = workspace / "output"
    output_b = workspace / "output_recheck"

    for name in JSON_ARTIFACTS:
        path_a, path_b = output_a / name, output_b / name
        if not path_a.exists() or not path_b.exists():
            mismatches.append({"file": name, "reason": "产物缺失"})
            continue
        payload_a = _load_json(path_a)
        payload_b = _load_json(path_b)
        if name == "run_summary.json":
            payload_a.pop("out_dirname", None)
            payload_b.pop("out_dirname", None)
        if payload_a != payload_b:
            mismatches.append({"file": name, "reason": "JSON 内容逐项不一致"})

    for name in JSONL_ARTIFACTS:
        lines_a = [
            json.loads(line)
            for line in (output_a / name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        lines_b = [
            json.loads(line)
            for line in (output_b / name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if lines_a != lines_b:
            mismatches.append({"file": name, "reason": "JSONL 操作轨迹逐行不一致"})

    for name in TEXT_ARTIFACTS:
        text_a = (output_a / name).read_text(encoding="utf-8")
        text_b = (output_b / name).read_text(encoding="utf-8")
        if text_a != text_b:
            mismatches.append({"file": name, "reason": "文本快照不一致"})

    samples_identical = before_hashes == after_hashes
    if not samples_identical:
        mismatches.append({"file": "samples/*", "reason": "固定种子重新生成的样本字节不一致"})

    report = {
        "check": "fixed_seed_rerun_item_by_item_equality",
        "seed": seed,
        "equal": not mismatches,
        "mismatches": mismatches,
        "compared_artifacts": JSON_ARTIFACTS + JSONL_ARTIFACTS + TEXT_ARTIFACTS,
        "sample_files_regenerated_identical": samples_identical,
        "sample_sha256": after_hashes,
    }
    (output_a / "rerun_check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
