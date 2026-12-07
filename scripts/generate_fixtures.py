"""以固定种子生成巡检终端离线批次清单与合并规则配置。

运行：``python scripts/generate_fixtures.py``

拓扑结构为手工编排的固定场景，终端优先级、上传序号与载荷校验值由
``numpy.random.default_rng(SEED)`` 派生，保证任意机器重跑逐字段一致。
场景覆盖：

* 多终端正常依赖链与同批次旧版本重复上传去重（B03 的 seq=0 旧图像）；
* 多版本择优（canopy_img 1.0.0 / 1.1.0 / 1.2.0）与版本不匹配阻塞（B06）；
* 制品缺失阻塞（B07 依赖不存在的 soil_profile）；
* 跨批次循环依赖（B08 <-> B09）与批次自指回边（B10）；
* 未解决版本冲突（B17 要求 irrigation_map <2.0.0 而 B18 要求 >=2.0.0）；
* 最低版本不达标导致保持待提升（B15 产出 0.9.x 测点记录）。
"""

from __future__ import annotations

import json
import os

import numpy as np

SEED = 20261208
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT_DIR = os.path.join(ROOT, "batch_inputs")
RULES_DIR = os.path.join(ROOT, "rules")


def _artifact(rng: np.random.Generator, name: str, category: str, version: str, batch_id: str) -> dict:
    checksum = f"sha256:{rng.integers(0, 16**12):012x}"
    return {
        "name": name,
        "category": category,
        "version": version,
        "payload": f"payloads/{batch_id}/{name}@{version}.bin",
        "checksum": checksum,
    }


def _dep(artifact: str, version_range: str) -> dict:
    return {"artifact": artifact, "version_range": version_range}


def build_manifests() -> list[dict]:
    rng = np.random.default_rng(SEED)
    terminals = [f"T{index:02d}" for index in range(1, 13)]
    priorities = {terminal: int(rng.integers(1, 11)) for terminal in terminals}

    def manifest(batch_id: str, terminal: str, produces: list[dict], depends: list[dict], seq: int = 1) -> dict:
        return {
            "batch_id": batch_id,
            "terminal_id": terminal,
            "terminal_priority": priorities[terminal],
            "upload_seq": seq,
            "produces": [
                _artifact(rng, item["name"], item["category"], item["version"], batch_id)
                for item in produces
            ],
            "depends_on": depends,
        }

    manifests = [
        manifest("B01", "T01", [{"name": "base_map", "category": "base_map", "version": "1.0.0"}], []),
        manifest(
            "B02",
            "T02",
            [{"name": "tree_catalog", "category": "tree_catalog", "version": "1.0.0"}],
            [_dep("base_map", ">=1.0.0")],
        ),
        manifest(
            "B03",
            "T03",
            [{"name": "canopy_img", "category": "canopy_image", "version": "1.0.0"}],
            [_dep("base_map", ">=1.0.0")],
        ),
        manifest(
            "B04",
            "T04",
            [{"name": "measure_points", "category": "measure_point", "version": "1.0.0"}],
            [_dep("tree_catalog", ">=1.0.0"), _dep("canopy_img", ">=1.0.0")],
        ),
        manifest(
            "B05",
            "T05",
            [{"name": "canopy_img", "category": "canopy_image", "version": "1.1.0"}],
            [_dep("base_map", ">=1.0.0")],
        ),
        manifest(
            "B06",
            "T06",
            [{"name": "pest_report", "category": "report", "version": "1.0.0"}],
            [_dep("canopy_img", ">=2.0.0")],
        ),
        manifest(
            "B07",
            "T07",
            [{"name": "replant_plan", "category": "plan", "version": "1.0.0"}],
            [_dep("soil_profile", ">=1.0.0")],
        ),
        manifest(
            "B08",
            "T08",
            [{"name": "cyclic_alpha", "category": "report", "version": "1.0.0"}],
            [_dep("cyclic_beta", "*")],
        ),
        manifest(
            "B09",
            "T09",
            [{"name": "cyclic_beta", "category": "report", "version": "1.0.0"}],
            [_dep("cyclic_alpha", "*")],
        ),
        manifest(
            "B10",
            "T10",
            [{"name": "self_ref_doc", "category": "report", "version": "1.0.0"}],
            [_dep("self_ref_doc", "*")],
        ),
        manifest(
            "B11",
            "T11",
            [{"name": "tree_health", "category": "report", "version": "1.0.0"}],
            [_dep("canopy_img", "<1.1.0")],
        ),
        manifest(
            "B12",
            "T12",
            [{"name": "canopy_img", "category": "canopy_image", "version": "1.2.0"}],
            [_dep("base_map", ">=1.0.0")],
        ),
        # B03 的重复上传：旧版本树冠图像（upload_seq 更小），应被去重丢弃。
        manifest(
            "B03",
            "T03",
            [{"name": "canopy_img", "category": "canopy_image", "version": "0.9.0"}],
            [_dep("base_map", ">=1.0.0")],
            seq=0,
        ),
        manifest(
            "B14",
            "T04",
            [{"name": "inspection_summary", "category": "report", "version": "1.0.0"}],
            [
                _dep("measure_points", ">=1.0.0"),
                _dep("canopy_img", ">=1.0.0"),
                _dep("tree_catalog", ">=1.0.0"),
            ],
        ),
        manifest(
            "B15",
            "T05",
            [{"name": "measure_points", "category": "measure_point", "version": "0.9.5"}],
            [_dep("tree_catalog", ">=1.0.0")],
        ),
        manifest(
            "B16",
            "T06",
            [{"name": "quarterly_audit", "category": "report", "version": "1.0.0"}],
            [_dep("inspection_summary", ">=1.0.0")],
        ),
        # 未解决版本冲突样本：同一制品两个版本、两个消费方的版本范围无交集。
        manifest(
            "B17",
            "T07",
            [{"name": "irrigation_map", "category": "irrigation_map", "version": "1.0.0"}],
            [
                _dep("base_map", ">=1.0.0"),
            ],
        ),
        manifest(
            "B18",
            "T08",
            [{"name": "irrigation_map", "category": "irrigation_map", "version": "2.0.0"}],
            [_dep("base_map", ">=1.0.0")],
        ),
        manifest(
            "B19",
            "T09",
            [{"name": "irrigation_plan_a", "category": "plan", "version": "1.0.0"}],
            [_dep("irrigation_map", "<2.0.0")],
        ),
        manifest(
            "B20",
            "T10",
            [{"name": "irrigation_plan_b", "category": "plan", "version": "1.0.0"}],
            [_dep("irrigation_map", ">=2.0.0")],
        ),
    ]
    return manifests


RULES = {
    "score_weights": {
        "ready_time": 1.0,
        "terminal_priority": 3.0,
        "waited_rounds": 2.0,
    },
    "promotion_rules": [
        {"rule_id": "PR-001", "category": "base_map", "min_version": "1.0.0"},
        {"rule_id": "PR-002", "category": "tree_catalog", "min_version": "1.0.0"},
        {"rule_id": "PR-003", "category": "canopy_image", "min_version": "1.1.0"},
        {"rule_id": "PR-004", "category": "measure_point", "min_version": "1.0.0"},
        {"rule_id": "PR-005", "category": "report", "min_version": "1.0.0"},
        {"rule_id": "PR-006", "category": "plan", "min_version": "1.0.0"},
        {"rule_id": "PR-007", "category": "irrigation_map", "min_version": "2.0.0"},
    ],
}


def main() -> None:
    os.makedirs(INPUT_DIR, exist_ok=True)
    os.makedirs(RULES_DIR, exist_ok=True)
    manifests = build_manifests()
    for manifest in manifests:
        suffix = f"_{manifest['upload_seq']}" if manifest["upload_seq"] == 0 else ""
        path = os.path.join(INPUT_DIR, f"{manifest['batch_id']}{suffix}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
    with open(os.path.join(RULES_DIR, "merge_rules.json"), "w", encoding="utf-8") as handle:
        json.dump(RULES, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"已生成 {len(manifests)} 个批次清单于 {INPUT_DIR}，规则于 {RULES_DIR}（seed={SEED}）")


if __name__ == "__main__":
    main()
