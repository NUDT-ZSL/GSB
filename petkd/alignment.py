"""师生词表对齐与概率质量处理。

对齐规则（逐序列、逐位置一致适用）：
  1. 重合词（含特殊符号）：按词名建立 teacher_id -> student_id 映射，概率质量直接搬运；
  2. 学生独有词：教师无法提供目标，对齐分布中这些位置填充 0（fill=0 规则）；
  3. 教师独有词：不强制映射到学生特殊符号，其概率质量被裁剪（trim），单独计量；
  4. 裁剪后若剩余质量 > 0，对学生侧分布做重归一化，使其和为 1；
     若剩余质量为 0（极端情况），保留全零并标记 invalid，由调用方掩蔽。
"""

import json
import os

import numpy as np

MAPPING_VERSION = 1

CATEGORY_SHARED = "shared"            # 重合普通词
CATEGORY_SPECIAL = "special"          # 特殊符号
CATEGORY_STUDENT_ONLY = "student_only"
CATEGORY_TEACHER_ONLY = "teacher_only"


def build_mapping(teacher_tokens, student_tokens, seed: int) -> dict:
    t2id_t = {t: i for i, t in enumerate(teacher_tokens)}
    t2id_s = {t: i for i, t in enumerate(student_tokens)}

    shared, special, student_only, teacher_only = [], [], [], []
    teacher_to_student = {}
    student_to_teacher = {}

    for tok, sid in t2id_s.items():
        if tok in t2id_t:
            tid = t2id_t[tok]
            entry = {"token": tok, "teacher_id": tid, "student_id": sid}
            if tok.startswith("[") and tok.endswith("]"):
                special.append(entry)
            else:
                shared.append(entry)
            teacher_to_student[str(tid)] = sid
            student_to_teacher[str(sid)] = tid
        else:
            student_only.append({"token": tok, "student_id": sid})
            student_to_teacher[str(sid)] = None

    for tok, tid in t2id_t.items():
        if tok not in t2id_s:
            teacher_only.append({"token": tok, "teacher_id": tid})
            teacher_to_student[str(tid)] = None

    return {
        "version": MAPPING_VERSION,
        "seed": seed,
        "counts": {
            CATEGORY_SHARED: len(shared),
            CATEGORY_SPECIAL: len(special),
            CATEGORY_STUDENT_ONLY: len(student_only),
            CATEGORY_TEACHER_ONLY: len(teacher_only),
            "teacher_vocab": len(teacher_tokens),
            "student_vocab": len(student_tokens),
        },
        "shared": shared,
        "special": special,
        "student_only": student_only,
        "teacher_only": teacher_only,
        "teacher_to_student": teacher_to_student,
        "student_to_teacher": student_to_teacher,
        "fill_rule": "student_only 位置填充 0；teacher_only 质量裁剪后重归一化",
    }


def save_mapping(mapping: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)


def load_mapping(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def align_teacher_distribution(teacher_probs: np.ndarray, mapping: dict):
    """把教师侧概率分布（教师词表）对齐到学生词表。

    返回 (aligned, stats)：
      aligned: 学生词表上的分布，已按 fill=0 + 重归一化规则处理；
      stats:   trimmed_mass（被裁剪质量）、renorm_mass（重归一化前剩余质量）、valid。
    """
    teacher_probs = np.asarray(teacher_probs, dtype=np.float64)
    n_student = mapping["counts"]["student_vocab"]
    aligned = np.zeros(n_student, dtype=np.float64)

    trimmed_mass = 0.0
    for tid_str, sid in mapping["teacher_to_student"].items():
        tid = int(tid_str)
        if sid is None:
            trimmed_mass += float(teacher_probs[tid])
        else:
            aligned[sid] += teacher_probs[tid]

    renorm_mass = float(aligned.sum())
    valid = renorm_mass > 0.0
    if valid:
        aligned /= renorm_mass

    stats = {
        "trimmed_mass": trimmed_mass,
        "renorm_mass": renorm_mass,
        "valid": valid,
    }
    return aligned, stats


def build_alignment_report(corpus: dict, teacher_logits: np.ndarray,
                           mapping: dict, temperature: float) -> dict:
    """对训练语料逐位置执行对齐，统计各类位置计数、占比与概率质量。"""
    from .distill import softmax  # 延迟导入避免环

    student_to_teacher = mapping["student_to_teacher"]
    n_positions = 0
    n_aligned = 0
    n_student_only = 0
    trimmed_mass_sum = 0.0
    renorm_mass_sum = 0.0

    for split in ("domain_train", "general_train"):
        for seq in corpus[split]:
            for sid in seq:
                n_positions += 1
                tid = student_to_teacher.get(str(sid))
                if tid is None:
                    n_student_only += 1
                    continue
                tprobs = softmax(teacher_logits[int(tid)] / temperature)
                _, stats = align_teacher_distribution(tprobs, mapping)
                trimmed_mass_sum += stats["trimmed_mass"]
                renorm_mass_sum += stats["renorm_mass"]
                n_aligned += 1

    counts = mapping["counts"]
    report = {
        "temperature": temperature,
        "vocab_counts": counts,
        "vocab_proportions": {
            CATEGORY_SHARED: counts[CATEGORY_SHARED] / counts["teacher_vocab"] if counts["teacher_vocab"] else 0.0,
            CATEGORY_SPECIAL: counts[CATEGORY_SPECIAL] / counts["teacher_vocab"] if counts["teacher_vocab"] else 0.0,
            "student_only_of_student": counts[CATEGORY_STUDENT_ONLY] / counts["student_vocab"] if counts["student_vocab"] else 0.0,
            "teacher_only_of_teacher": counts[CATEGORY_TEACHER_ONLY] / counts["teacher_vocab"] if counts["teacher_vocab"] else 0.0,
        },
        "positions": {
            "total": n_positions,
            "aligned": n_aligned,
            "student_only_no_target": n_student_only,
            "aligned_ratio": n_aligned / n_positions if n_positions else 0.0,
            "student_only_ratio": n_student_only / n_positions if n_positions else 0.0,
        },
        "probability_mass": {
            "trimmed_total": trimmed_mass_sum,
            "trimmed_mean_per_aligned_position": (
                trimmed_mass_sum / n_aligned if n_aligned else 0.0
            ),
            "renorm_mass_mean": renorm_mass_sum / n_aligned if n_aligned else 0.0,
        },
    }
    return report
