"""Deterministic sample declarations, content manifests, and event stream."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 20261130


def _digest(seed: int, material_id: str, excerpt: str) -> str:
    payload = f"{seed}|{material_id}|{excerpt}".encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _material(
    material_id: str,
    case_no: str,
    trial_stage: str,
    material_type: str,
    security_level: str,
    formed_at: str,
    version_no: int,
    parties: list[str],
    excerpt: str,
    predecessor_id: str | None = None,
) -> dict[str, Any]:
    return {
        "material_id": material_id,
        "case_no": case_no,
        "trial_stage": trial_stage,
        "material_type": material_type,
        "security_level": security_level,
        "formed_at": formed_at,
        "version_no": version_no,
        "parties": parties,
        "excerpt": excerpt,
        "declared_predecessor_id": predecessor_id,
    }


def _build_materials(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    suffix = f"样本批次-{seed}-{rng.randrange(1000, 9999)}"
    case_a = "C-2026-001"
    case_b = "C-2026-002"
    case_c = "C-2026-003"
    case_d = "C-2026-004"
    parties_a = ["张三", "李四"]
    parties_b = ["王五", "赵六"]
    parties_c = ["陈七", "周八"]
    parties_d = ["孙九", "吴十"]

    materials = [
        _material(
            "a-complaint-v1",
            case_a,
            "first_instance",
            "complaint",
            "internal",
            "2026-01-02T09:00:00Z",
            1,
            parties_a,
            f"{suffix} 张三诉李四案起诉状初稿",
        ),
        _material(
            "a-complaint-v2",
            case_a,
            "first_instance",
            "complaint",
            "internal",
            "2026-02-10T10:30:00Z",
            2,
            parties_a,
            f"{suffix} 张三诉李四案起诉状补正稿",
        ),
        _material(
            "a-evidence-v1",
            case_a,
            "first_instance",
            "evidence",
            "internal",
            "2026-01-03T08:00:00Z",
            1,
            parties_a,
            f"{suffix} 合同、转账记录及证人说明",
        ),
        _material(
            "a-hearing-v1",
            case_a,
            "first_instance",
            "hearing_record",
            "internal",
            "2026-01-20T14:00:00Z",
            1,
            parties_a,
            f"{suffix} 第一次庭审笔录",
        ),
        _material(
            "a-judgment-v1",
            case_a,
            "first_instance",
            "judgment",
            "internal",
            "2026-02-20T16:00:00Z",
            1,
            parties_a,
            f"{suffix} 一审裁判文书原稿",
        ),
        _material(
            "a-judgment-v2",
            case_a,
            "first_instance",
            "judgment",
            "internal",
            "2026-03-05T11:00:00Z",
            2,
            parties_a,
            f"{suffix} 一审裁判文书补正稿",
        ),
        _material(
            "a-service-v1",
            case_a,
            "first_instance",
            "service_proof",
            "public",
            "2026-02-21T09:00:00Z",
            1,
            parties_a,
            f"{suffix} 送达回证（非必备材料）",
        ),
        _material(
            "b-appeal-v1",
            case_b,
            "second_instance",
            "appeal_petition",
            "internal",
            "2026-01-05T09:00:00Z",
            1,
            parties_b,
            f"{suffix} 王五、赵六二审上诉状",
        ),
        _material(
            "b-evidence-v1",
            case_b,
            "second_instance",
            "evidence",
            "internal",
            "2026-01-06T09:00:00Z",
            1,
            parties_b,
            f"{suffix} 二审补充证据清单",
        ),
        _material(
            "b-hearing-v1",
            case_b,
            "second_instance",
            "hearing_record",
            "internal",
            "2026-02-02T10:00:00Z",
            1,
            parties_b,
            f"{suffix} 二审庭审笔录",
        ),
        _material(
            "b-judgment-v1",
            case_b,
            "second_instance",
            "judgment",
            "confidential",
            "2026-03-01T15:00:00Z",
            1,
            parties_b,
            f"{suffix} 二审裁判文书（机密）",
        ),
        _material(
            "c-retrial-app-v1",
            case_c,
            "retrial",
            "retrial_application",
            "public",
            "2026-01-10T09:00:00Z",
            1,
            parties_c,
            f"{suffix} 陈七、周八再审申请书",
        ),
        _material(
            "c-evidence-v1",
            case_c,
            "retrial",
            "evidence",
            "internal",
            "2026-01-11T09:00:00Z",
            1,
            parties_c,
            f"{suffix} 再审证据卷宗",
        ),
        _material(
            "c-evidence-v2",
            case_c,
            "retrial",
            "evidence",
            "internal",
            "2026-03-20T09:00:00Z",
            2,
            parties_c,
            f"{suffix} 再审追加证据卷宗",
            predecessor_id="c-evidence-v1",
        ),
        _material(
            "c-judgment-v1",
            case_c,
            "retrial",
            "judgment",
            "internal",
            "2026-02-15T09:00:00Z",
            1,
            parties_c,
            f"{suffix} 再审裁判文书",
        ),
        _material(
            "d-complaint-v1",
            case_d,
            "first_instance",
            "complaint",
            "public",
            "2026-01-15T09:00:00Z",
            1,
            parties_d,
            f"{suffix} 孙九诉吴十案起诉状",
        ),
        _material(
            "d-evidence-v1",
            case_d,
            "first_instance",
            "evidence",
            "internal",
            "2026-02-01T09:00:00Z",
            1,
            parties_d,
            f"{suffix} 一审证据卷宗（晚形成）",
        ),
        _material(
            "d-evidence-v2",
            case_d,
            "first_instance",
            "evidence",
            "internal",
            "2026-01-31T09:00:00Z",
            2,
            parties_d,
            f"{suffix} 一审证据卷宗（版本号回退冲突）",
        ),
        _material(
            "d-hearing-v1",
            case_d,
            "first_instance",
            "hearing_record",
            "internal",
            "2026-02-03T09:00:00Z",
            1,
            parties_d,
            f"{suffix} 一审庭审笔录",
        ),
        _material(
            "d-judgment-v1",
            case_d,
            "first_instance",
            "judgment",
            "internal",
            "2026-02-20T09:00:00Z",
            1,
            parties_d,
            f"{suffix} 一审裁判文书",
        ),
    ]
    for material in materials:
        material["content_digest"] = _digest(
            seed, material["material_id"], material["excerpt"]
        )
    return materials


def _v1_record(material: dict[str, Any]) -> dict[str, Any]:
    record = {
        "record_id": material["material_id"],
        "case_no": material["case_no"],
        "trial_stage": material["trial_stage"],
        "material_type": material["material_type"],
        "security_level": material["security_level"],
        "formed_at": material["formed_at"],
        "version_no": material["version_no"],
        "content_digest": material["content_digest"],
        "parties": material["parties"],
    }
    if material["declared_predecessor_id"]:
        record["predecessor_id"] = material["declared_predecessor_id"]
    return record


def _v2_declaration(material: dict[str, Any]) -> dict[str, Any]:
    algorithm, digest_value = material["content_digest"].split(":", 1)
    declaration = {
        "case": {
            "number": material["case_no"],
            "stage": {"code": material["trial_stage"]},
        },
        "material": {
            "id": material["material_id"],
            "type": material["material_type"],
            "version": {"number": material["version_no"]},
            "formedAt": material["formed_at"],
            "digest": {
                "algorithm": algorithm,
                "value": digest_value,
            },
            "level": material["security_level"],
            "people": material["parties"],
        },
    }
    if material["declared_predecessor_id"]:
        declaration["material"]["replaces"] = material[
            "declared_predecessor_id"
        ]
    return declaration


def _v3_document(material: dict[str, Any]) -> dict[str, Any]:
    document = {
        "document": {
            "id": material["material_id"],
            "category": material["material_type"],
            "revision": material["version_no"],
        },
        "secrecy": {"level": material["security_level"]},
        "timeline": {"formed_at": material["formed_at"]},
        "integrity": {"sha256": material["content_digest"]},
        "participants": [
            {"name": name, "role": "party"} for name in material["parties"]
        ],
    }
    if material["declared_predecessor_id"]:
        document["previous_version_id"] = material[
            "declared_predecessor_id"
        ]
    return document


def build_sample_documents(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    materials = _build_materials(seed)
    by_case: dict[str, list[dict[str, Any]]] = {}
    for material in materials:
        by_case.setdefault(material["case_no"], []).append(material)

    v1_materials = by_case["C-2026-001"] + by_case["C-2026-004"]
    v2_materials = by_case["C-2026-002"]
    v3_materials = by_case["C-2026-003"]

    schema_v1 = {
        "schema_version": "v1",
        "records": [_v1_record(item) for item in v1_materials]
        + [
            {
                "record_id": "bad-v1-missing-case",
                "trial_stage": "first_instance",
                "material_type": "evidence",
                "security_level": "internal",
                "formed_at": "2026-01-01T00:00:00Z",
                "version_no": 1,
                "content_digest": "sha256:" + "0" * 64,
                "parties": ["测试"],
            }
        ],
    }
    schema_v2 = {
        "schema_version": "v2",
        "declarations": [_v2_declaration(item) for item in v2_materials]
        + [
            {
                "case": {
                    "number": "C-2026-BAD",
                    "stage": {"code": "second_instance"},
                },
                "material": {
                    "id": "bad-v2-missing-type",
                    "version": {"number": 1},
                    "formedAt": "2026-01-01T00:00:00Z",
                    "digest": {
                        "algorithm": "sha256",
                        "value": "0" * 64,
                    },
                    "level": "internal",
                    "people": ["测试"],
                },
            }
        ],
    }
    c_docs = [_v3_document(item) for item in v3_materials]
    c_docs.append(
        {
            "document": {
                "id": "bad-v3-invalid-time",
                "category": "evidence",
                "revision": 99,
            },
            "secrecy": {"level": "internal"},
            "timeline": {"formed_at": "not-a-time"},
            "integrity": {"sha256": "sha256:" + "0" * 64},
            "participants": [{"name": "测试", "role": "party"}],
        }
    )
    schema_v3 = {
        "schema_version": "v3",
        "dossiers": [
            {
                "case": {
                    "identifier": "C-2026-003",
                    "phase": "retrial",
                },
                "documents": c_docs,
            }
        ],
    }

    events = [
        {
            "event_id": "ev-001",
            "event_type": "archive",
            "logical_time": "2026-03-10T09:00:00Z",
            "sequence": 10,
            "case_no": "C-2026-001",
            "trial_stage": "first_instance",
            "material_ids": [
                "a-complaint-v1",
                "a-evidence-v1",
                "a-hearing-v1",
                "a-judgment-v1",
                "a-service-v1",
            ],
        },
        {
            "event_id": "ev-002",
            "event_type": "replace",
            "logical_time": "2026-03-12T09:00:00Z",
            "sequence": 20,
            "case_no": "C-2026-001",
            "trial_stage": "first_instance",
            "material_type": "complaint",
            "old_material_id": "a-complaint-v1",
            "new_material_id": "a-complaint-v2",
        },
        {
            "event_id": "ev-003",
            "event_type": "replace",
            "logical_time": "2026-03-13T09:00:00Z",
            "sequence": 30,
            "case_no": "C-2026-001",
            "trial_stage": "first_instance",
            "material_type": "judgment",
            "old_material_id": "a-judgment-v1",
            "new_material_id": "a-judgment-v2",
        },
        {
            "event_id": "ev-004",
            "event_type": "withdraw",
            "logical_time": "2026-03-14T09:00:00Z",
            "sequence": 40,
            "case_no": "C-2026-001",
            "trial_stage": "first_instance",
            "material_type": "service_proof",
            "material_id": "a-service-v1",
        },
        {
            "event_id": "ev-005",
            "event_type": "archive",
            "logical_time": "2026-03-15T09:00:00Z",
            "sequence": 50,
            "case_no": "C-2026-002",
            "trial_stage": "second_instance",
            "material_ids": [
                "b-appeal-v1",
                "b-evidence-v1",
                "b-hearing-v1",
                "b-judgment-v1",
            ],
        },
        {
            "event_id": "ev-006",
            "event_type": "archive",
            "logical_time": "2026-03-25T09:00:00Z",
            "sequence": 60,
            "case_no": "C-2026-003",
            "trial_stage": "retrial",
            "material_ids": [
                "c-retrial-app-v1",
                "c-evidence-v1",
                "c-judgment-v1",
            ],
        },
        {
            "event_id": "ev-007",
            "event_type": "archive",
            "logical_time": "2026-03-28T09:00:00Z",
            "sequence": 70,
            "case_no": "C-2026-004",
            "trial_stage": "first_instance",
            "material_ids": [
                "d-complaint-v1",
                "d-evidence-v1",
                "d-evidence-v2",
                "d-hearing-v1",
                "d-judgment-v1",
            ],
        },
        {
            "event_id": "ev-008",
            "event_type": "retrial_append",
            "logical_time": "2026-04-01T09:00:00Z",
            "sequence": 80,
            "case_no": "C-2026-003",
            "trial_stage": "retrial",
            "material_ids": ["c-evidence-v2"],
        },
    ]

    content_manifest = {
        "seed": seed,
        "materials": [
            {
                "material_id": item["material_id"],
                "case_no": item["case_no"],
                "trial_stage": item["trial_stage"],
                "material_type": item["material_type"],
                "content_digest": item["content_digest"],
                "excerpt": item["excerpt"],
            }
            for item in materials
        ],
    }
    return {
        "schema_v1": schema_v1,
        "schema_v2": schema_v2,
        "schema_v3": schema_v3,
        "events": {
            "stream_version": 1,
            "seed": seed,
            "events": events,
        },
        "content_manifest": content_manifest,
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_sample_set(
    out_dir: str | Path,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    documents = build_sample_documents(seed)
    files = {
        "schema_v1.json": documents["schema_v1"],
        "schema_v2.json": documents["schema_v2"],
        "schema_v3.json": documents["schema_v3"],
        "events.json": documents["events"],
        "content_manifest.json": documents["content_manifest"],
    }
    for filename, value in files.items():
        _write_json(output / filename, value)
    sample_manifest = {
        "seed": seed,
        "files": {
            filename: {
                "sha256": _file_sha256(output / filename),
                "bytes": (output / filename).stat().st_size,
            }
            for filename in files
        },
        "case_clearance": "internal",
        "queries": [
            {
                "case_no": "C-2026-001",
                "party": "张三",
                "material_type": "complaint",
            },
            {
                "case_no": "C-2026-002",
                "party": "王五",
                "material_type": "judgment",
            },
            {
                "case_no": "C-2026-003",
                "party": "陈七",
                "material_type": "evidence",
            },
        ],
    }
    _write_json(output / "sample_manifest.json", sample_manifest)
    return sample_manifest


def declaration_paths(data_dir: str | Path) -> list[Path]:
    root = Path(data_dir)
    return [
        root / "schema_v1.json",
        root / "schema_v2.json",
        root / "schema_v3.json",
    ]


def load_events(path: str | Path) -> list[dict[str, Any]]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(value, list):
        return value
    events = value.get("events")
    if not isinstance(events, list):
        raise ValueError("event stream must be an array or contain an events array")
    return events


def load_content_manifest(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))

