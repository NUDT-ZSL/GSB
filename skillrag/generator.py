from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .util import ensure_dir, sha256_file, write_json, write_jsonl


SKILLS: list[dict[str, Any]] = [
    {
        "canonical_id": "SKILL_PLC_DEBUG",
        "name": "PLC 调试",
        "specificity": 4,
        "category": "plc_debug",
        "aliases": ["可编程控制器调试", "PLC 调试", "PLC调试", "工控程序调试", "工控程序联调"],
        "lines": ["汽车焊装线", "锂电池装配线", "包装码垛线"],
    },
    {
        "canonical_id": "SKILL_SERVO_TUNING",
        "name": "伺服调试",
        "specificity": 3,
        "category": "servo_tuning",
        "aliases": ["伺服参数整定", "伺服驱动器调参", "伺服调试", "伺服轴调试"],
        "lines": ["数控雕刻线", "玻璃切割线", "铜箔分切线"],
    },
    {
        "canonical_id": "SKILL_VISION_INSPECTION",
        "name": "视觉检测调试",
        "specificity": 3,
        "category": "vision_inspection",
        "aliases": ["机器视觉调试", "视觉检测调试", "CCD 检测调试", "相机标定调试"],
        "lines": ["3C 外观检测线", "光伏组件检测线", "连接器检测线"],
    },
    {
        "canonical_id": "SKILL_ROBOT_PROGRAMMING",
        "name": "机器人编程",
        "specificity": 3,
        "category": "robot_programming",
        "aliases": ["机器人编程", "机器人示教编程", "机械臂编程", "机器人程序编写", "机械臂示教"],
        "lines": ["车身搬运线", "电商分拣线", "铸件打磨线"],
    },
    {
        "canonical_id": "SKILL_HMI_CONFIG",
        "name": "上位机组态",
        "specificity": 2,
        "category": "hmi_config",
        "aliases": ["上位机组态", "触摸屏组态", "HMI 组态", "人机界面组态"],
        "lines": ["污水处理监控线", "食品灌装线", "锅炉监控线"],
    },
    {
        "canonical_id": "SKILL_NETWORK_CONFIG",
        "name": "工业网络配置",
        "specificity": 3,
        "category": "network_config",
        "aliases": ["工业网络配置", "工业以太网配置", "现场总线组网", "Profinet 组网", "控制网络配置"],
        "lines": ["智能仓储总线", "能源管理环网", "产线控制环网"],
    },
    {
        "canonical_id": "SKILL_SENSOR_CALIBRATION",
        "name": "传感器标定",
        "specificity": 2,
        "category": "sensor_calibration",
        "aliases": ["传感器标定", "传感器校准", "变送器校准", "测量通道标定"],
        "lines": ["制药称重线", "化工计量线", "涂布厚度线"],
    },
    {
        "canonical_id": "SKILL_MOTOR_CONTROL",
        "name": "变频器调试",
        "specificity": 3,
        "category": "motor_control",
        "aliases": ["变频器调试", "电机参数辨识", "驱动器参数优化", "伺服电机调谐"],
        "lines": ["风机传动线", "输送带驱动线", "挤出机传动线"],
    },
    {
        "canonical_id": "SKILL_SAFETY_INTERLOCK",
        "name": "安全联锁调试",
        "specificity": 3,
        "category": "safety_interlock",
        "aliases": ["安全联锁调试", "安全回路验证", "急停回路测试", "安全PLC 验证"],
        "lines": ["冲压安全线", "机器人安全岛", "涂装安全线"],
    },
    {
        "canonical_id": "SKILL_GENERIC_DEBUG",
        "name": "通用设备调试",
        "specificity": 1,
        "category": "generic_debug",
        "aliases": ["通用设备调试", "设备调试", "程序调试", "联机调试", "系统联调"],
        "lines": ["通用装配线", "通用检测线", "通用包装线"],
    },
]

CATEGORY_IDS = [skill["canonical_id"] for skill in SKILLS if skill["category"] != "generic_debug"]
SKILL_BY_ID = {skill["canonical_id"]: skill for skill in SKILLS}

# Skills are grouped so that a job's three skills form a self-contained cohort.
# Evidence from other cohorts has zero overlap, while the intended primary and
# secondary evidence sit at the top of the weighted order inside the cohort.
GROUPS = [
    ["SKILL_PLC_DEBUG", "SKILL_SERVO_TUNING", "SKILL_VISION_INSPECTION"],
    ["SKILL_ROBOT_PROGRAMMING", "SKILL_HMI_CONFIG", "SKILL_NETWORK_CONFIG"],
    ["SKILL_SENSOR_CALIBRATION", "SKILL_MOTOR_CONTROL", "SKILL_SAFETY_INTERLOCK"],
]

TRAIN_JOBS_PER_CATEGORY = 3
HELDOUT_JOBS_PER_CATEGORY = 2
EVIDENCE_VARIANTS = 6
NOISE_SNIPPETS_PER_SPLIT = 8


def _alias(skill_id: str, offset: int) -> str:
    aliases = SKILL_BY_ID[skill_id]["aliases"]
    return aliases[offset % len(aliases)]


def _line(skill_id: str, offset: int) -> str:
    lines = SKILL_BY_ID[skill_id]["lines"]
    return lines[offset % len(lines)]


def _job_skills(index: int) -> tuple[str, str, str]:
    group = GROUPS[(index // 3) % len(GROUPS)]
    position = index % 3
    primary = group[position]
    secondary = group[(position + 1) % len(group)]
    tertiary = group[(position + 2) % len(group)]
    return primary, secondary, tertiary


def _build_job_text(
    split: str,
    index: int,
    variant: int,
    primary: str,
    secondary: str,
    tertiary: str,
    alias_shift: int,
    line_shift: int,
) -> str:
    line = _line(primary, variant + line_shift)
    a1 = _alias(primary, variant + alias_shift)
    a2 = _alias(secondary, variant + alias_shift + 1)
    a3 = _alias(tertiary, variant + alias_shift + 2)
    name = SKILL_BY_ID[primary]["name"]
    if split == "train":
        patterns = [
            f"招聘{name}工程师，负责{line}的{a1}、{a2}与{a3}，要求能说明调试过的产线类型。",
            f"岗位职责：作为{name}工程师，在{line}完成{a1}和{a2}，协同{a3}，记录故障复位与节拍优化过程。",
            f"需要{name}经验，承担{line}的{a1}，配合{a2}与{a3}，可追溯调试产线。",
        ]
    else:
        patterns = [
            f"诚聘{name}工程师，面向{line}开展{a1}与{a2}，并参与{a3}的交接验收。",
            f"作为{name}工程师，负责{line}的{a1}，独立完成{a2}和{a3}，需说明调试过的产线。",
        ]
    return patterns[variant % len(patterns)]


def _snippet_text(
    split: str,
    index: int,
    variant: int,
    primary: str,
    secondary: str,
    tertiary: str,
    alias_shift: int,
    line_shift: int,
) -> tuple[str, str]:
    """Return (text, role)."""
    line = _line(primary, variant + index + line_shift)
    p1 = _alias(primary, variant + alias_shift)
    p2 = _alias(primary, variant + alias_shift + 1)
    p3 = _alias(primary, variant + alias_shift + 2)
    s1 = _alias(secondary, variant + alias_shift + 1)
    t1 = _alias(tertiary, variant + alias_shift + 2)
    other_group = GROUPS[(index // 3 + 1) % len(GROUPS)]
    unrelated = _alias(other_group[0], variant + alias_shift + 3)
    noise_a = _alias(other_group[1], variant + alias_shift + 1)
    noise_b = _alias(other_group[2], variant + alias_shift + 2)
    repeat_count = 3 if index % 2 == 0 else 4
    if variant == 0:
        text = f"在{line}上完成{p1}，复核{p2}，并完成{s1}与{t1}，记录报警复位和节拍优化过程。"
        return text, "primary"
    if variant == 1:
        repeated = "，重复执行".join([p1, p2] + [p3] * (repeat_count - 2))
        text = f"曾负责{line}的{repeated}，配合{s1}与{t1}，复盘停机原因。"
        return text, "secondary"
    if variant == 2:
        text = f"参与{s1}，配合班组长完成交接与点检。"
        return text, "tertiary"
    if variant == 3:
        text = f"在{line}处理{p1}，同时兼顾{unrelated}，整理故障记录。"
        return text, "distractor"
    if variant == 4:
        text = "整理工位 5S 与安全点检记录，未涉及设备程序。"
        return text, "none"
    text = f"了解{noise_a}与{noise_b}，参加过班组培训。"
    return text, "cross_skill"


def generate(seed: int, out_dir: str | Path) -> dict[str, Any]:
    split_dir = ensure_dir(out_dir)
    alias_shift = int(seed) % 5
    line_shift = int(seed) % 3
    jobs: list[dict[str, Any]] = []
    snippets: list[dict[str, Any]] = []
    truth_jobs: dict[str, Any] = {}

    job_counter = 1000
    for split in ("train", "heldout"):
        n_jobs = TRAIN_JOBS_PER_CATEGORY if split == "train" else HELDOUT_JOBS_PER_CATEGORY
        snippet_base = 1 if split == "train" else 1001
        for cat_index, primary in enumerate(CATEGORY_IDS):
            secondary, tertiary = _job_skills(cat_index)[1:]
            job_ids: list[int] = []
            for variant in range(n_jobs):
                job_counter += 1
                job_id = job_counter
                text = _build_job_text(
                    split,
                    cat_index,
                    variant,
                    primary,
                    secondary,
                    tertiary,
                    alias_shift=alias_shift,
                    line_shift=line_shift,
                )
                jobs.append(
                    {
                        "job_id": job_id,
                        "split": split,
                        "category": primary,
                        "category_name": SKILL_BY_ID[primary]["name"],
                        "text": text,
                    }
                )
                job_ids.append(job_id)

            evidence_ids: list[list[int]] = []
            for variant in range(EVIDENCE_VARIANTS):
                sid = snippet_base + cat_index * 10 + variant + 1
                text, role = _snippet_text(
                    split,
                    cat_index,
                    variant,
                    primary,
                    secondary,
                    tertiary,
                    alias_shift=alias_shift,
                    line_shift=line_shift,
                )
                snippets.append(
                    {
                        "snippet_id": sid,
                        "split": split,
                        "category": primary,
                        "role": role,
                        "text": text,
                    }
                )
                if role in ("primary", "secondary"):
                    evidence_ids.append([sid])

            # Every job in this category has the same embedded evidence pair,
            # but the held-out jobs use the held-out snippet bank.
            primary_ev = evidence_ids[0][0]
            secondary_ev = evidence_ids[1][0]
            for job_id in job_ids:
                truth_jobs[str(job_id)] = {
                    "split": split,
                    "category": primary,
                    "expected_skill_ids": [primary, secondary, tertiary],
                    "expected_evidence_ids": [primary_ev, secondary_ev],
                    "expected_evidence_weight_order": [primary_ev, secondary_ev],
                    "expected_duplicate_skill_ids": sorted([primary, secondary, tertiary]),
                }

    for split in ("train", "heldout"):
        base = 201 if split == "train" else 1201
        for i in range(NOISE_SNIPPETS_PER_SPLIT):
            snippets.append(
                {
                    "snippet_id": base + i,
                    "split": split,
                    "category": "NOISE",
                    "role": "none",
                    "text": f"负责班组第{i + 1}次考勤与物料交接，整理安全点检表，未接触控制程序。",
                }
            )

    overlap_probe_text = "工控程序调试需要先做程序调试，随后完成设备调试。"
    ground_truth = {
        "seed": seed,
        "skill_aliases": {skill["canonical_id"]: skill["aliases"] for skill in SKILLS},
        "specificity": {skill["canonical_id"]: skill["specificity"] for skill in SKILLS},
        "category_ids": CATEGORY_IDS,
        "overlap_probe": {
            "text": overlap_probe_text,
            "expected_selected_skill_ids": [
                "SKILL_PLC_DEBUG",
                "SKILL_GENERIC_DEBUG",
                "SKILL_GENERIC_DEBUG",
            ],
            "expected_discarded_alias": "程序调试",
            "expected_discarded_canonical_id": "SKILL_GENERIC_DEBUG",
        },
        "jobs": truth_jobs,
        "weight_formula": {
            "similarity_weight": 0.65,
            "coverage_weight": 0.35,
            "coverage_threshold": 0.5,
            "top_k": 6,
            "max_evidence": 2,
        },
    }

    write_json(split_dir / "skills.json", SKILLS)
    write_jsonl(split_dir / "jobs.jsonl", jobs)
    write_jsonl(split_dir / "resume_snippets.jsonl", snippets)
    write_json(split_dir / "ground_truth.json", ground_truth)

    manifest = {
        "seed": seed,
        "jobs": len(jobs),
        "train_jobs": sum(1 for row in jobs if row["split"] == "train"),
        "heldout_jobs": sum(1 for row in jobs if row["split"] == "heldout"),
        "snippets": len(snippets),
        "skills": len(SKILLS),
        "category_ids": CATEGORY_IDS,
        "files": {},
    }
    for name in ("skills.json", "jobs.jsonl", "resume_snippets.jsonl", "ground_truth.json"):
        manifest["files"][name] = sha256_file(split_dir / name)
    write_json(split_dir / "generation_manifest.json", manifest)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate deterministic synthetic jobs, resumes and truth.")
    parser.add_argument("--seed", type=int, default=42, help="fixed integer seed")
    parser.add_argument("--out", type=Path, default=Path("data"), help="output directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    manifest = generate(args.seed, args.out)
    print(
        f"generated seed={manifest['seed']} jobs={manifest['jobs']} "
        f"snippets={manifest['snippets']} out={args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
