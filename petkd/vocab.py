"""师生分词器词表构造。

教师与学生词表刻意不一致：词序不同、各自拥有独有词，特殊符号双方都有。
全部词表由固定种子在本地生成并落盘，可复用。
"""

import json
import os

import numpy as np

SPECIAL_TOKENS = ["[PAD]", "[BOS]", "[EOS]", "[UNK]"]

# 双方共有的领域词（犬猫疾病/护理术语）
SHARED_DOMAIN = ["犬瘟热", "猫鼻支", "驱虫", "疫苗", "绝育", "处方粮", "呕吐", "腹泻"]
# 双方共有的通用词
SHARED_GENERAL = [
    "饮食", "行为", "运动", "睡眠", "训练", "社交",
    "饮水", "体重", "玩耍", "环境", "清洁", "休息",
]
# 教师独有词（学生分词器缺失）
TEACHER_ONLY = ["猫藓", "耳螨", "化毛膏", "禁水", "复诊", "老年粮"]
# 学生独有词（教师分词器缺失）
STUDENT_ONLY = ["应激", "喂药", "皮下注射", "益生菌", "磨牙", "泪痕", "绝育粮", "体温"]

# 领域词（宠物健康）与通用词的归类，用于构造领域/通用语料
DOMAIN_TOKENS = SHARED_DOMAIN + TEACHER_ONLY + STUDENT_ONLY
GENERAL_TOKENS = SHARED_GENERAL

VOCAB_SEED_OFFSET_TEACHER = 101
VOCAB_SEED_OFFSET_STUDENT = 202


def build_vocabs(seed: int) -> dict:
    """按固定种子构造师生词表（词序各自打乱，保证不对齐）。"""
    rng_t = np.random.default_rng(seed + VOCAB_SEED_OFFSET_TEACHER)
    rng_s = np.random.default_rng(seed + VOCAB_SEED_OFFSET_STUDENT)

    teacher_tokens = SPECIAL_TOKENS + SHARED_DOMAIN + SHARED_GENERAL + TEACHER_ONLY
    student_tokens = SPECIAL_TOKENS + SHARED_DOMAIN + SHARED_GENERAL + STUDENT_ONLY

    # 保留特殊符号在头部，仅打乱普通词，模拟两个独立训练的分词器
    t_body = teacher_tokens[len(SPECIAL_TOKENS):]
    s_body = student_tokens[len(SPECIAL_TOKENS):]
    rng_t.shuffle(t_body)
    rng_s.shuffle(s_body)
    teacher_tokens = SPECIAL_TOKENS + t_body
    student_tokens = SPECIAL_TOKENS + s_body

    return {
        "teacher": {"tokens": teacher_tokens},
        "student": {"tokens": student_tokens},
        "meta": {
            "seed": seed,
            "special_tokens": SPECIAL_TOKENS,
            "shared_domain": SHARED_DOMAIN,
            "shared_general": SHARED_GENERAL,
            "teacher_only": TEACHER_ONLY,
            "student_only": STUDENT_ONLY,
            "domain_tokens": DOMAIN_TOKENS,
            "general_tokens": GENERAL_TOKENS,
        },
    }


def save_vocabs(vocabs: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(vocabs, f, ensure_ascii=False, indent=2)


def load_vocabs(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def token_to_id(vocab: dict) -> dict:
    return {tok: i for i, tok in enumerate(vocab["tokens"])}
