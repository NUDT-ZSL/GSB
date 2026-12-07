"""pytest 公共夹具：在临时目录中以固定种子生成输入与规则。"""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.generate_fixtures import RULES, build_manifests  # noqa: E402


def _write_manifest(path: str, manifest: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False)


@pytest.fixture()
def workspace(tmp_path):
    input_dir = tmp_path / "batch_inputs"
    rules_dir = tmp_path / "rules"
    input_dir.mkdir()
    rules_dir.mkdir()
    manifests = build_manifests()
    for manifest in manifests:
        suffix = f"_{manifest['upload_seq']}" if manifest["upload_seq"] == 0 else ""
        _write_manifest(str(input_dir / f"{manifest['batch_id']}{suffix}.json"), manifest)
    with open(rules_dir / "merge_rules.json", "w", encoding="utf-8") as handle:
        json.dump(RULES, handle, ensure_ascii=False)
    return {
        "root": tmp_path,
        "input_dir": str(input_dir),
        "rules_dir": str(rules_dir),
        "db": str(tmp_path / "state.sqlite3"),
        "report": str(tmp_path / "report.json"),
        "manifests": {item["batch_id"]: item for item in manifests},
    }
