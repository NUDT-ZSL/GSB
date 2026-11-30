"""固定种子的合成多任务指令样本与通用问答验证集。

四类任务：

* ``museum_guide``      博物馆讲解（分类：讲解风格）
* ``era_dating``        文物年代判定（分类：年代区间）
* ``restoration_search`` 文献修复方案检索（分类：修复手段）
* ``general_qa``        通用问答（保持率评估，不参与冲突重加权）

每条样本都带 易/中/难 难度标签与全局唯一 sample_id，生成结果由
``numpy.random.default_rng(seed)`` 完全确定。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .schemas import DIFFICULTIES

TASKS = ["museum_guide", "era_dating", "restoration_search"]
GENERAL_TASK = "general_qa"
ALL_TASKS = TASKS + [GENERAL_TASK]

# 任务专属标记：同一 token 在不同任务中被推向不同的标签方向，
# 从而在共享表示上产生可复现的负余弦梯度冲突。
TASK_MARKERS = {
    "museum_guide": "【讲】",
    "era_dating": "【年】",
    "restoration_search": "【修】",
    "general_qa": "【问】",
}

# 讲解与修复共享“文献展陈”标记，但两个任务把它推向不同标签方向，
# 构造出业务上最关心、可复现的最强冲突对（修复检索 vs 博物馆讲解）。
# 年代判定不使用该共享标记，因此与二者的梯度冲突更弱。
SHARED_DISPUTE_TOKEN = "文献展陈"
DISPUTE_TASKS = ("museum_guide", "restoration_search")

CLASS_LABELS = {
    "museum_guide": ["青铜重器讲解", "书画卷轴讲解", "陶瓷器型讲解"],
    "era_dating": ["先秦", "汉唐", "宋元", "明清"],
    "restoration_search": ["脱酸修复", "装裱补缀", "病害除菌"],
    "general_qa": ["历史常识", "器物常识", "文字常识", "馆藏常识"],
}

LABEL_TO_ID: dict[str, int] = {}
for _task, _labels in CLASS_LABELS.items():
    for _label in _labels:
        LABEL_TO_ID.setdefault(_label, len(LABEL_TO_ID))

_TEMPLATES: dict[str, dict[str, list[str]]] = {
    "museum_guide": {
        "易": ["请讲解这件{obj}的基本特征", "为观众简要介绍{obj}"],
        "中": ["结合{era}背景讲解{obj}的工艺价值", "面向研学团队说明{obj}的历史脉络"],
        "难": ["对比{era}与后世同类器物，系统阐释{obj}的策展叙事"],
    },
    "era_dating": {
        "易": ["判断{obj}所属年代"],
        "中": ["根据{obj}的纹饰与铭文推断制作年代区间"],
        "难": ["结合地层信息、器型演变与材质检测，鉴定{obj}的具体年代"],
    },
    "restoration_search": {
        "易": ["检索{obj}适用的修复手段"],
        "中": ["针对{obj}的{damage}给出修复方案"],
        "难": ["评估{obj}多重病害{damage}的干预顺序并检索修复证据链"],
    },
    "general_qa": {
        "易": ["{obj}属于哪一类常识问题"],
        "中": ["解释与{obj}相关的历史背景知识"],
        "难": ["综合{obj}的史料记载回答跨学科常识问题"],
    },
}

_OBJECTS = {
    "museum_guide": ["青铜鼎", "山水卷轴", "青花梅瓶", "玉琮", "唐三彩马", "漆器食案"],
    "era_dating": ["青铜簋", "陶俑", "青瓷碗", "墓志砖", "鎏金带钩", "竹简"],
    "restoration_search": ["敦煌残卷", "线装古籍", "绢本书画", "碑刻拓片", "泥塑残件", "纸质档案"],
    "general_qa": ["丝绸之路", "二十四节气", "科举制度", "活字印刷", "都城建制", "礼制器物"],
}
_ERAS = ["先秦", "汉唐", "宋元", "明清"]
_DAMAGES = ["酸化脆化", "水渍霉变", "虫蛀缺损", "颜料粉化"]

# 各任务固定的标签偏置：不同任务把共享/标记 token 稳定推向不同标签，
# 形成可复现的跨任务梯度冲突（而非随机噪声）。由难度与序号确定性决定。
_LABEL_PROFILE = {
    "museum_guide": (0, 1, 0),
    "era_dating": (2, 3, 1),
    "restoration_search": (2, 1, 0),
    "general_qa": (1, 2, 3),
}
_DIFFICULTY_ORDER = {"易": 0, "中": 1, "难": 2}


def _make_record(rng: np.random.Generator, task: str, difficulty: str, seq: int) -> dict[str, str]:
    labels = CLASS_LABELS[task]
    preferred = _LABEL_PROFILE[task][_DIFFICULTY_ORDER[difficulty]]
    # 70% 概率取任务-难度固定偏好标签，其余在标签空间内确定性轮转。
    label_index = preferred if rng.random() < 0.7 else (preferred + seq) % len(labels)
    label = labels[label_index]
    obj = _OBJECTS[task][rng.integers(0, len(_OBJECTS[task]))]
    marker = TASK_MARKERS[task]
    template_pool = _TEMPLATES[task][difficulty]
    instruction = template_pool[rng.integers(0, len(template_pool))].format(
        obj=obj,
        era=_ERAS[rng.integers(0, len(_ERAS))],
        damage=_DAMAGES[rng.integers(0, len(_DAMAGES))],
    )
    instruction = f"{marker}{instruction}"
    # 难度越高，输入上下文越长（注入确定性的辅助线索 token）。
    clue_level = {"易": 1, "中": 2, "难": 3}[difficulty]
    clues = " ".join(f"线索{level}:{task[:2]}{level}" for level in range(1, clue_level + 1))
    shared = f" 共享场景:{SHARED_DISPUTE_TOKEN}" if task in DISPUTE_TASKS else ""
    input_text = f"{marker}文物对象:{obj} 难度上下文:{difficulty}{shared} {clues}"
    return {
        "sample_id": f"{task}-{difficulty}-{seq:04d}",
        "task": task,
        "instruction": instruction,
        "input": input_text,
        "output": label,
        "difficulty": difficulty,
    }


def generate_dataset(seed: int, per_difficulty: int = 15) -> list[dict[str, str]]:
    rng = np.random.default_rng(seed)
    records: list[dict[str, str]] = []
    for task in ALL_TASKS:
        seq = 0
        for difficulty in DIFFICULTIES:
            for _ in range(per_difficulty):
                seq += 1
                records.append(_make_record(rng, task, difficulty, seq))
    rng.shuffle(records)
    return records


def generate_validation(seed: int, per_task: int = 15) -> list[dict[str, str]]:
    rng = np.random.default_rng(seed + 9001)
    records: list[dict[str, str]] = []
    for task in ALL_TASKS:
        seq = 0
        for difficulty in DIFFICULTIES:
            for _ in range(max(per_task // 3, 1)):
                seq += 1
                record = _make_record(rng, task, difficulty, seq)
                record["sample_id"] = f"val-{record['sample_id']}"
                records.append(record)
    rng.shuffle(records)
    return records


def write_jsonl(records: list[dict[str, str]], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def inject_bad_records(records: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    """追加三类坏样本，供异常拦截测试，不参与正常训练。"""

    bad = [
        {
            "sample_id": "bad-missing-field-0001",
            "task": "museum_guide",
            "instruction": "缺少 input 字段的样本",
            "output": "青铜重器讲解",
            "difficulty": "易",
        },
        {
            "sample_id": "bad-illegal-difficulty-0002",
            "task": "era_dating",
            "instruction": "难度标签非法的样本",
            "input": "文物对象:青铜簋",
            "output": "先秦",
            "difficulty": "困难",
        },
        {
            "sample_id": "bad-missing-difficulty-0003",
            "task": "restoration_search",
            "instruction": "缺失难度标签的样本",
            "input": "文物对象:敦煌残卷",
            "output": "脱酸修复",
        },
    ]
    rng = np.random.default_rng(seed + 7)
    merged = list(records)
    for record in bad:
        insert_at = int(rng.integers(0, len(merged) + 1))
        merged.insert(insert_at, record)
    return merged


def write_base_config(path: str | Path) -> None:
    config = {
        "model_type": "SmallInstructionModel",
        "hidden_size": 64,
        "bottleneck": 32,
        "max_length": 48,
        "dropout": 0.0,
        "tokenizer": "char_level_v1",
        "device": "cpu",
    }
    Path(path).write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
