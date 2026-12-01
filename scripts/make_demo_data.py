#!/usr/bin/env python3
"""生成验收用人工构造样本集（确定性随机种子，可重复生成）。

构造场景（向量维度 12，阈值 0.88）：
- medical_invoice 医疗发票（常见）：6 张来源发票，每张 4 条转录
  （含完全相同的转录副本与小幅扰动），形成 6 个大小为 4 的重复组；
- accident_certificate 事故证明（次常见）：3 份来源证明共享大段模板特征，
  每份 4 条转录，跨来源高相似合并为 1 个大小 14、含 3 个来源单证的大组；
- scene_photo_caption 现场照片说明（稀有）：PHO-001 两条近重复成组，PHO-002 独立；
- process_record 流程记录（最稀有）：PRC-001 两条完全相同副本成组。

另生成 samples_with_bad_rows.json，包含空标签 / 维度不一致 / 非法向量 / 缺编号坏样本。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DIM = 12


def unit(vector: np.ndarray) -> np.ndarray:
    arr = np.asarray(vector, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    return arr / norm if norm > 0 else arr


def noisy_copy(base: np.ndarray, sigma: float, rng: np.random.Generator) -> list[float]:
    noise = rng.normal(0.0, 1.0, size=base.shape)
    noise = noise / np.linalg.norm(noise) * sigma
    return [round(float(x), 6) for x in unit(base + noise)]


def exact_copy(base: np.ndarray) -> list[float]:
    return [round(float(x), 6) for x in base]


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261202)
    samples: list[dict] = []
    counter = 0

    def add(vector: list[float], event_type: str, source_doc_id: str) -> None:
        nonlocal counter
        counter += 1
        samples.append(
            {
                "sample_id": f"S{counter:03d}",
                "vector": vector,
                "event_type": event_type,
                "source_doc_id": source_doc_id,
            }
        )

    # 1) 医疗发票：6 个来源单证 × 4 条转录（前两条为完全相同副本）
    for doc_index in range(1, 7):
        source = f"INV-{doc_index:03d}"
        base = unit(rng.normal(0.0, 1.0, size=DIM))
        base_vec = exact_copy(base)
        add(base_vec, "medical_invoice", source)
        add(base_vec, "medical_invoice", source)
        add(noisy_copy(base, 0.10, rng), "medical_invoice", source)
        add(noisy_copy(base, 0.18, rng), "medical_invoice", source)

    # 2) 事故证明：共享模板 T + 来源特有分量，3 份 × 4 条转录
    template = unit(np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.3, 0.3, 0.2, 0.2, 0.1, 0.1]))
    for doc_index in range(1, 4):
        source = f"ACC-{doc_index:03d}"
        doc_part = unit(rng.normal(0.0, 1.0, size=DIM))
        base = unit(3.2 * template + 0.7 * doc_part)
        base_vec = exact_copy(base)
        add(base_vec, "accident_certificate", source)
        add(noisy_copy(base, 0.06, rng), "accident_certificate", source)
        add(noisy_copy(base, 0.12, rng), "accident_certificate", source)
        add(noisy_copy(base, 0.20, rng), "accident_certificate", source)

    # 3) 现场照片说明（稀有）：PHO-001 两条近重复；PHO-002 独立
    pho_base_1 = unit(rng.normal(0.0, 1.0, size=DIM))
    add(exact_copy(pho_base_1), "scene_photo_caption", "PHO-001")
    add(noisy_copy(pho_base_1, 0.12, rng), "scene_photo_caption", "PHO-001")
    pho_base_2 = unit(rng.normal(0.0, 1.0, size=DIM))
    add(exact_copy(pho_base_2), "scene_photo_caption", "PHO-002")

    # 4) 流程记录（最稀有）：PRC-001 两条完全相同副本
    prc_base = unit(rng.normal(0.0, 1.0, size=DIM))
    add(exact_copy(prc_base), "process_record", "PRC-001")
    add(exact_copy(prc_base), "process_record", "PRC-001")

    manifest = {
        "dataset_name": "claims_text_features_demo",
        "description": "人工构造的理赔单证文本特征样本：含近重复组、同源多转录与稀有事件",
        "vector_dim": DIM,
        "samples": samples,
    }
    main_path = DATA_DIR / "samples_claims.json"
    main_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"写入 {main_path}: {len(samples)} 条样本")

    # 5) 坏样本演示清单
    bad_rng = np.random.default_rng(77)
    good_vec = exact_copy(unit(bad_rng.normal(0.0, 1.0, size=DIM)))
    bad_samples = [
        {
            "sample_id": "BAD-001",
            "vector": good_vec,
            "event_type": "medical_invoice",
            "source_doc_id": "INV-BAD-01",
        },
        {
            "sample_id": "BAD-002",
            "vector": good_vec,
            "event_type": "medical_invoice",
            "source_doc_id": "INV-BAD-01",
        },
        {
            "sample_id": "BAD-003",
            "vector": good_vec,
            "event_type": "   ",
            "source_doc_id": "INV-BAD-02",
        },
        {
            "sample_id": "BAD-004",
            "vector": [round(float(x), 4) for x in unit(bad_rng.normal(size=9))],
            "event_type": "accident_certificate",
            "source_doc_id": "ACC-BAD-01",
        },
        {
            "sample_id": "BAD-005",
            "vector": [0.1, 0.2, "not-a-number", 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 0.2, 0.3],
            "event_type": "medical_invoice",
            "source_doc_id": "INV-BAD-03",
        },
        {
            "sample_id": "",
            "vector": good_vec,
            "event_type": "process_record",
            "source_doc_id": "PRC-BAD-01",
        },
        {
            "sample_id": "BAD-007",
            "vector": exact_copy(unit(bad_rng.normal(0.0, 1.0, size=DIM))),
            "event_type": "scene_photo_caption",
            "source_doc_id": "PHO-BAD-01",
        },
    ]
    bad_manifest = {
        "dataset_name": "claims_bad_rows_demo",
        "description": "包含空标签、维度不一致、非法向量、缺编号的坏样本",
        "vector_dim": DIM,
        "samples": bad_samples,
    }
    bad_path = DATA_DIR / "samples_with_bad_rows.json"
    bad_path.write_text(json.dumps(bad_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"写入 {bad_path}: {len(bad_samples)} 条记录（含坏样本）")


if __name__ == "__main__":
    main()
