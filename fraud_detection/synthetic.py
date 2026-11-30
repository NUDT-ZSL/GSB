"""Deterministic synthetic insurance-claim data generator."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

import numpy as np


CASE_HEADER = [
    "case_id",
    "accident_date",
    "report_date",
    "accident_type",
    "claim_amount",
    "region",
    "policy_age_days",
    "injury_flag",
    "claim_count_12m",
]

PARTICIPANT_HEADER = [
    "participant_id",
    "entity_type",
    "name",
    "id_tail",
    "region",
]

RELATION_HEADER = [
    "relation_id",
    "case_id",
    "participant_id",
    "relation_type",
    "relation_source",
    "amount",
    "relation_date",
]

LABEL_HEADER = [
    "label_id",
    "subject_type",
    "subject_id",
    "label",
    "ring_id",
    "label_source",
    "label_date",
]


@dataclass(frozen=True)
class DataPaths:
    cases: Path
    participants: Path
    relations: Path
    labels: Path

    @classmethod
    def from_dir(cls, input_dir: Path) -> "DataPaths":
        return cls(
            cases=input_dir / "cases.csv",
            participants=input_dir / "participants.csv",
            relations=input_dir / "relations.csv",
            labels=input_dir / "fraud_labels.csv",
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "cases": str(self.cases),
            "participants": str(self.participants),
            "relations": str(self.relations),
            "fraud_labels": str(self.labels),
        }


def _write_csv(path: Path, header: list[str], rows: Iterable[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _iso(value: date) -> str:
    return value.isoformat()


def _person_name(index: int) -> str:
    surnames = [
        "张",
        "王",
        "李",
        "赵",
        "陈",
        "刘",
        "杨",
        "黄",
        "周",
        "吴",
        "徐",
        "孙",
        "胡",
        "朱",
        "高",
        "林",
        "何",
        "郭",
        "马",
        "罗",
        "梁",
        "宋",
        "郑",
        "谢",
        "韩",
        "唐",
        "冯",
        "于",
        "董",
        "萧",
    ]
    given_names = [
        "伟",
        "芳",
        "娜",
        "敏",
        "静",
        "丽",
        "强",
        "磊",
        "军",
        "洋",
        "勇",
        "艳",
        "杰",
        "涛",
        "明",
        "超",
        "秀兰",
        "霞",
        "平",
        "刚",
        "建国",
        "志强",
        "海燕",
        "文博",
        "雨欣",
        "浩然",
        "子涵",
        "俊杰",
        "欣怡",
        "嘉豪",
    ]
    return surnames[index % len(surnames)] + given_names[(index * 11) % len(given_names)]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_synthetic_data(input_dir: Path, seed: int = 20261130) -> dict[str, object]:
    """Generate a fixed, self-contained insurance fraud benchmark.

    The data contains three planted fraud rings, one normal benchmark population,
    deliberate participant/relation duplicates, and malformed input records.
    """

    input_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    participants: list[dict[str, object]] = []
    participant_ids: set[str] = set()

    def add_participant(
        participant_id: str,
        entity_type: str,
        name: str,
        id_tail: str,
        region: str,
    ) -> None:
        if participant_id in participant_ids:
            raise ValueError(f"duplicate synthetic participant id: {participant_id}")
        participant_ids.add(participant_id)
        participants.append(
            {
                "participant_id": participant_id,
                "entity_type": entity_type,
                "name": name,
                "id_tail": id_tail,
                "region": region,
            }
        )

    regions = ["华东", "华南", "华北", "西南"]
    accidents = ["rear_end", "side_collision", "scrape", "injury", "rollover", "hit_run"]
    ring_specs = [
        {"ring_id": "RING-A", "prefix": "A", "size": 10},
        {"ring_id": "RING-B", "prefix": "B", "size": 8},
        {"ring_id": "RING-C", "prefix": "C", "size": 8},
    ]

    core_participants: dict[str, dict[str, str]] = {}
    ring_core = {
        "A": {
            "shop": "SHOP_A",
            "hospital": "HOSP_A",
            "surveyor": "SURV_A",
            "shop_name": "宏远汽修厂",
            "hospital_name": "安康骨科医院",
            "surveyor_name": "李强",
        },
        "B": {
            "shop": "SHOP_B",
            "hospital": "HOSP_B",
            "surveyor": "SURV_B",
            "shop_name": "德胜汽车维修中心",
            "hospital_name": "仁和医院",
            "surveyor_name": "王海",
        },
        "C": {
            "shop": "SHOP_C",
            "hospital": "HOSP_C",
            "surveyor": "SURV_C",
            "shop_name": "金源汽修厂",
            "hospital_name": "明德医院",
            "surveyor_name": "陈勇",
        },
    }

    for prefix, spec in ring_core.items():
        add_participant(spec["shop"], "repair_shop", spec["shop_name"], f"{prefix}731", "华东")
        add_participant(
            spec["hospital"],
            "hospital",
            spec["hospital_name"],
            f"{prefix}220",
            "华东",
        )
        add_participant(
            spec["surveyor"],
            "surveyor",
            spec["surveyor_name"],
            f"88{ord(prefix) - 64}1",
            "华东",
        )
        core_participants[prefix] = spec

    # Intentional duplicate raw entities. They merge by normalised name plus ID tail.
    add_participant("SHOP_A_DUP", "repair_shop", "宏远汽修厂", "A731", "华东")
    add_participant("HOSP_B_DUP", "hospital", "仁和医院", "B220", "华东")

    case_rows: list[dict[str, object]] = []
    relation_rows: list[list[object]] = []
    label_rows: list[list[object]] = []
    relation_counter = 0
    label_counter = 0
    base_date = date(2025, 1, 6)

    def next_relation_id() -> str:
        nonlocal relation_counter
        relation_counter += 1
        return f"REL-{relation_counter:05d}"

    def next_label_id() -> str:
        nonlocal label_counter
        label_counter += 1
        return f"LBL-{label_counter:05d}"

    def add_relation(
        case_id: str,
        participant_id: str,
        relation_type: str,
        relation_source: str,
        amount: object,
        relation_date: str,
    ) -> None:
        relation_rows.append(
            [
                next_relation_id(),
                case_id,
                participant_id,
                relation_type,
                relation_source,
                amount,
                relation_date,
            ]
        )

    person_index = 0

    def new_person(prefix: str, case_suffix: str, entity_type: str, region: str) -> str:
        nonlocal person_index
        person_index += 1
        participant_id = f"{prefix}_{case_suffix}"
        add_participant(
            participant_id,
            entity_type,
            _person_name(person_index + (17 if entity_type == "driver" else 0)),
            f"{1000 + person_index:04d}",
            region,
        )
        return participant_id

    # Ring cases: 10 + 8 + 8 = 26 fraud cases.
    case_number = 0
    for spec in ring_specs:
        prefix = spec["prefix"]
        ring_id = spec["ring_id"]
        core = core_participants[prefix]
        for ring_case_index in range(1, int(spec["size"]) + 1):
            case_number += 1
            case_id = f"CLM-2025-{case_number:04d}"
            region = "华东"
            accident_date = base_date + timedelta(days=case_number * 3 + ring_case_index)
            report_day = 0 if ring_case_index <= 3 else int(rng.integers(0, 3))
            report_date = accident_date + timedelta(days=report_day)
            accident_type = str(
                rng.choice(
                    ["rear_end", "side_collision", "scrape", "injury", "rollover", "hit_run"],
                    p=[0.25, 0.23, 0.15, 0.17, 0.12, 0.08],
                )
            )
            amount = int(rng.integers(15000, 52001))
            injury_flag = 1 if accident_type == "injury" or rng.random() < 0.12 else 0
            claim_count = int(rng.choice([1, 1, 1, 2, 2, 3]))
            policy_age = int(rng.integers(70, 900))
            case_rows.append(
                {
                    "case_id": case_id,
                    "accident_date": _iso(accident_date),
                    "report_date": _iso(report_date),
                    "accident_type": accident_type,
                    "claim_amount": amount,
                    "region": region,
                    "policy_age_days": policy_age,
                    "injury_flag": injury_flag,
                    "claim_count_12m": claim_count,
                }
            )

            owner_id = new_person(f"OWN_{prefix}", f"{ring_case_index:02d}", "owner", region)
            driver_id = new_person(f"DRV_{prefix}", f"{ring_case_index:02d}", "driver", region)
            if ring_case_index == 1:
                label_rows.append(
                    [
                        next_label_id(),
                        "participant",
                        owner_id,
                        "1",
                        ring_id,
                        "investigation",
                        _iso(report_date + timedelta(days=40)),
                    ]
                )

            add_relation(
                case_id,
                owner_id,
                "owner",
                "保单信息",
                amount,
                _iso(report_date),
            )
            add_relation(
                case_id,
                driver_id,
                "driver",
                "事故报案单",
                amount,
                _iso(report_date),
            )

            shop_raw = (
                "SHOP_A_DUP"
                if prefix == "A" and ring_case_index % 2 == 0
                else core["shop"]
            )
            hospital_raw = (
                "HOSP_B_DUP"
                if prefix == "B" and ring_case_index % 2 == 0
                else core["hospital"]
            )
            add_relation(
                case_id,
                shop_raw,
                "repair",
                "维修工单",
                int(amount * float(rng.uniform(0.35, 0.75))),
                _iso(accident_date),
            )
            add_relation(
                case_id,
                core["surveyor"],
                "survey",
                "查勘报告",
                800,
                _iso(report_date),
            )
            if ring_case_index % 2 == 1 or prefix == "A":
                add_relation(
                    case_id,
                    hospital_raw,
                    "treatment",
                    "医院结算单",
                    int(amount * float(rng.uniform(0.12, 0.42))),
                    _iso(accident_date),
                )

            label_rows.append(
                [
                    next_label_id(),
                    "case",
                    case_id,
                    "1",
                    ring_id,
                    "historical_case_label",
                    _iso(report_date + timedelta(days=45)),
                ]
            )

            # Intentional duplicate relation registrations. They merge to one edge and
            # preserve both source values.
            if prefix == "A" and ring_case_index == 2:
                add_relation(
                    case_id,
                    "SHOP_A",
                    "repair",
                    "补充材料",
                    int(amount * 0.5),
                    _iso(accident_date),
                )
            if prefix == "B" and ring_case_index == 2:
                add_relation(
                    case_id,
                    "HOSP_B",
                    "treatment",
                    "补充材料",
                    int(amount * 0.2),
                    _iso(accident_date),
                )

    # Legitimate cases. Several look risky by single-case rules but have no fraud seed.
    for legit_index in range(1, 35):
        case_number += 1
        case_id = f"CLM-2025-{case_number:04d}"
        region = str(rng.choice(regions))
        accident_date = base_date + timedelta(days=case_number * 3 + legit_index)
        report_delay = int(rng.integers(0, 9))
        report_date = accident_date + timedelta(days=report_delay)
        accident_type = str(
            rng.choice(
                accidents,
                p=[0.22, 0.18, 0.14, 0.18, 0.13, 0.15],
            )
        )
        high_amount = rng.random() < 0.20
        amount = int(
            rng.integers(65000, 145001)
            if high_amount
            else rng.integers(6000, 50001)
        )
        injury_flag = 1 if accident_type == "injury" or rng.random() < 0.18 else 0
        claim_count = int(rng.choice([1, 1, 2, 2, 3, 4]))
        policy_age = int(rng.integers(15, 1800))
        case_rows.append(
            {
                "case_id": case_id,
                "accident_date": _iso(accident_date),
                "report_date": _iso(report_date),
                "accident_type": accident_type,
                "claim_amount": amount,
                "region": region,
                "policy_age_days": policy_age,
                "injury_flag": injury_flag,
                "claim_count_12m": claim_count,
            }
        )

        owner_id = new_person("OWN_L", f"{legit_index:02d}", "owner", region)
        driver_id = new_person("DRV_L", f"{legit_index:02d}", "driver", region)
        add_relation(
            case_id,
            owner_id,
            "owner",
            "保单信息",
            amount,
            _iso(report_date),
        )
        add_relation(
            case_id,
            driver_id,
            "driver",
            "事故报案单",
            amount,
            _iso(report_date),
        )

        # Reuse a small pool of non-fraud repair shops/hospitals/surveyors so that
        # legitimate co-occurrence groups also exist in the projection.
        shop_pool = ["SHOP_L1", "SHOP_L2", "SHOP_L3", "SHOP_L4"]
        hospital_pool = ["HOSP_L1", "HOSP_L2", "HOSP_L3"]
        surveyor_pool = ["SURV_L1", "SURV_L2", "SURV_L3", "SURV_L4"]
        shop_id = shop_pool[legit_index % len(shop_pool)]
        hospital_id = hospital_pool[legit_index % len(hospital_pool)]
        surveyor_id = surveyor_pool[legit_index % len(surveyor_pool)]
        add_relation(
            case_id,
            shop_id,
            "repair",
            "维修工单",
            int(amount * float(rng.uniform(0.25, 0.65))),
            _iso(accident_date),
        )
        if legit_index % 3 != 0:
            add_relation(
                case_id,
                hospital_id,
                "treatment",
                "医院结算单",
                int(amount * float(rng.uniform(0.08, 0.30))),
                _iso(accident_date),
            )
        add_relation(
            case_id,
            surveyor_id,
            "survey",
            "查勘报告",
            800,
            _iso(report_date),
        )

    for shop_id, name, tail, region in [
        ("SHOP_L1", "顺达汽修", "L101", "华南"),
        ("SHOP_L2", "安途维修", "L202", "华北"),
        ("SHOP_L3", "远航汽修", "L303", "西南"),
        ("SHOP_L4", "恒信维修", "L404", "华东"),
    ]:
        add_participant(shop_id, "repair_shop", name, tail, region)
    for hospital_id, name, tail, region in [
        ("HOSP_L1", "市第二医院", "L501", "华南"),
        ("HOSP_L2", "华康医院", "L502", "华北"),
        ("HOSP_L3", "同济医院", "L503", "西南"),
    ]:
        add_participant(hospital_id, "hospital", name, tail, region)
    for surveyor_id, name, tail, region in [
        ("SURV_L1", "赵敏", "L601", "华南"),
        ("SURV_L2", "刘洋", "L602", "华北"),
        ("SURV_L3", "孙杰", "L603", "西南"),
        ("SURV_L4", "李强", "8832", "华东"),
    ]:
        add_participant(surveyor_id, "surveyor", name, tail, region)

    # Invalid input chains. They are appended so row numbers remain stable and easy
    # to inspect in the generated CSV files.
    add_relation(
        "CLM-2025-0031",
        "PARTICIPANT_NOT_FOUND",
        "repair",
        "导入批处理",
        12000,
        "2025-05-06",
    )
    add_relation(
        "CLM-2025-0032",
        "SHOP_L1",
        "repair",
        "导入批处理",
        -500,
        "2025-05-07",
    )
    add_relation(
        "CLM-2025-0033",
        "HOSP_L1",
        "treatment",
        "导入批处理",
        9000,
        "2025-02-30",
    )
    add_relation(
        "CLM-2099-9999",
        "SHOP_L2",
        "repair",
        "导入批处理",
        8000,
        "2025-05-08",
    )

    label_rows.append(
        [
            next_label_id(),
            "case",
            "CLM-2099-9999",
            "1",
            "RING-X",
            "import_batch",
            "2025-06-01",
        ]
    )
    label_rows.append(
        [
            next_label_id(),
            "participant",
            "PARTICIPANT_NOT_FOUND",
            "1",
            "RING-X",
            "import_batch",
            "2025-06-01",
        ]
    )

    paths = DataPaths.from_dir(input_dir)
    _write_csv(
        paths.cases,
        CASE_HEADER,
        [[case[column] for column in CASE_HEADER] for case in case_rows],
    )
    _write_csv(
        paths.participants,
        PARTICIPANT_HEADER,
        [[item[column] for column in PARTICIPANT_HEADER] for item in participants],
    )
    _write_csv(paths.relations, RELATION_HEADER, relation_rows)
    _write_csv(paths.labels, LABEL_HEADER, label_rows)

    manifest = {
        "seed": seed,
        "case_rows": len(case_rows),
        "participant_rows": len(participants),
        "relation_rows": len(relation_rows),
        "label_rows": len(label_rows),
        "planted_rings": [spec["ring_id"] for spec in ring_specs],
        "file_sha256": {
            "cases.csv": _file_sha256(paths.cases),
            "participants.csv": _file_sha256(paths.participants),
            "relations.csv": _file_sha256(paths.relations),
            "fraud_labels.csv": _file_sha256(paths.labels),
        },
    }
    (input_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest
