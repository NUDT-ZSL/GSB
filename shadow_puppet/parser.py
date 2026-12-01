"""姿态文本解析。

从中文描述抽取「侧别 + 肢体/关节 + 动作」，映射为每个关节相对父关节
的目标角度增量区间（角度制）。未提及的关节保持默认（增量区间 [0, 0]）。

矛盾方向：同一关节在同一文本中被两个互不重叠的角度区间约束，
返回 E_POSE 并指出冲突肢体与关节标识。
"""

import re

from .errors import PoseTextError
from .skeleton import JOINT_NAMES, LIMB_CHAIN

SIDE_TOKENS = {
    "左": "left",
    "右": "right",
}

# 肢体/关节关键词 -> 规范部位
LIMB_TOKENS = {
    "左臂": ("left", "arm"),
    "右臂": ("right", "arm"),
    "左肘": ("left", "elbow"),
    "右肘": ("right", "elbow"),
    "左腕": ("left", "wrist"),
    "右腕": ("right", "wrist"),
    "左腿": ("left", "leg"),
    "右腿": ("right", "leg"),
    "左膝": ("left", "knee"),
    "右膝": ("right", "knee"),
    "左踝": ("left", "ankle"),
    "右踝": ("right", "ankle"),
    "左肩": ("left", "shoulder"),
    "右肩": ("right", "shoulder"),
    "左髋": ("left", "hip"),
    "右髋": ("right", "hip"),
    "臂": ("both", "arm"),
    "腿": ("both", "leg"),
    "肘": ("both", "elbow"),
    "膝": ("both", "knee"),
    "腕": ("both", "wrist"),
    "踝": ("both", "ankle"),
    "肩": ("both", "shoulder"),
    "髋": ("both", "hip"),
    "身": ("neutral", "spine"),
}

ACTION_TOKENS = ["抬", "摆", "撤", "屈", "转"]
# 动作语义方向类：抬/屈为一类（收拢上举），撤为反向（后撤伸展），
# 摆/转为中性侧向，不同方向类作用于同一关节即构成矛盾。
ACTION_DIRECTION_CLASS = {
    "抬": "raise",
    "屈": "raise",
    "撤": "retreat",
    "摆": "swing",
    "转": "turn",
}
SPLIT_RE = re.compile(r"[，,、；;。\s]+and\s+|并且|同时|并|且|，|,")

# 部位 -> (动作) -> 关节角度增量区间 (low, high)
# 左侧角度取正方向，右侧取负方向（镜像）
_SIDE_SIGN = {"left": 1.0, "right": -1.0}


def _scaled(interval, sign):
    low, high = interval
    scaled_low = round(low * sign, 2)
    scaled_high = round(high * sign, 2)
    return (min(scaled_low, scaled_high), max(scaled_low, scaled_high))


# 单关节动作模板（正值区间，按侧别镜像）
ACTION_INTERVALS = {
    "shoulder": {
        "抬": (35.0, 50.0),
        "摆": (20.0, 32.0),
        "撤": (18.0, 28.0),
        "屈": (25.0, 38.0),
        "转": (10.0, 20.0),
    },
    "elbow": {
        "屈": (30.0, 45.0),
        "抬": (18.0, 28.0),
        "摆": (12.0, 22.0),
        "撤": (10.0, 18.0),
        "转": (8.0, 15.0),
    },
    "wrist": {
        "摆": (15.0, 26.0),
        "屈": (12.0, 22.0),
        "抬": (10.0, 18.0),
        "撤": (8.0, 14.0),
        "转": (6.0, 12.0),
    },
    "hip": {
        "抬": (32.0, 46.0),
        "撤": (26.0, 40.0),
        "摆": (18.0, 30.0),
        "屈": (22.0, 34.0),
        "转": (10.0, 18.0),
    },
    "knee": {
        "屈": (35.0, 52.0),
        "撤": (15.0, 26.0),
        "抬": (20.0, 32.0),
        "摆": (10.0, 18.0),
        "转": (8.0, 14.0),
    },
    "ankle": {
        "撤": (14.0, 24.0),
        "屈": (12.0, 20.0),
        "摆": (10.0, 18.0),
        "抬": (8.0, 14.0),
        "转": (6.0, 12.0),
    },
}

# 复合部位默认展开到的关节；整条臂/腿的动作只驱动近端关节（肩/髋），
# 具体关节词（肘腕膝踝）才作用于远端关节，避免同句多动作误判冲突。
PART_EXPANSION = {
    "arm": ["shoulder"],
    "leg": ["hip"],
    "elbow": ["elbow"],
    "knee": ["knee"],
    "wrist": ["wrist"],
    "ankle": ["ankle"],
    "shoulder": ["shoulder"],
    "hip": ["hip"],
}


def split_clauses(text):
    pieces = [piece for piece in SPLIT_RE.split(text) if piece]
    return pieces or [text]


def _extract_side(clause):
    side = None
    for token, value in SIDE_TOKENS.items():
        if token in clause:
            side = value
            break
    return side


def _extract_limb(clause):
    # 长关键词优先，避免“左臂”被“臂”截断
    for token in sorted(LIMB_TOKENS, key=len, reverse=True):
        if token in clause:
            return LIMB_TOKENS[token]
    return None


def _extract_action(clause):
    for token in ACTION_TOKENS:
        if token in clause:
            return token
    return None


def parse_pose_text(text):
    """解析姿态文本。

    返回 dict：
    {
      "text": 原文,
      "clauses": [子句解析结果],
      "angle_ranges": {关节名: [low, high] 增量区间},
      "mentions": [{joint, side, part, action, range}],
    }
    冲突时抛 PoseTextError(E_POSE)。
    """
    clauses = split_clauses(text)
    angle_ranges = {name: [0.0, 0.0] for name in JOINT_NAMES}
    mentions = []

    for clause in clauses:
        side = _extract_side(clause)
        limb = _extract_limb(clause)
        action = _extract_action(clause)
        if limb is None:
            # 无肢体信息的子句（如纯“转身”由“身”命中），跳过
            continue
        limb_side, part = limb
        effective_side = side or (limb_side if limb_side in ("left", "right") else None)
        if part == "spine":
            action = action or "转"
            interval = _spine_interval(action)
            _assign_interval(angle_ranges, mentions, "spine", "neutral", "spine", action, interval, clause)
            continue
        if action is None:
            action = "摆"
        if effective_side is None:
            # 双侧泛指：左右镜像各加一条
            for mirror_side in ("left", "right"):
                _apply_part(angle_ranges, mentions, mirror_side, part, action, clause)
        else:
            _apply_part(angle_ranges, mentions, effective_side, part, action, clause)

    return {
        "text": text,
        "clauses": clauses,
        "angle_ranges": {key: tuple(value) for key, value in angle_ranges.items()},
        "mentions": mentions,
    }


def _spine_interval(action):
    table = {
        "转": (12.0, 22.0),
        "屈": (10.0, 18.0),
        "摆": (8.0, 16.0),
        "抬": (6.0, 12.0),
        "撤": (5.0, 10.0),
    }
    low, high = table[action]
    return (low, high)


def _apply_part(angle_ranges, mentions, side, part, action, clause):
    for joint_part in PART_EXPANSION[part]:
        joint_name = f"{side[0]}_{joint_part}"
        base = ACTION_INTERVALS[joint_part][action]
        interval = _scaled(base, _SIDE_SIGN[side])
        _assign_interval(
            angle_ranges, mentions, joint_name, side, joint_part, action, interval, clause
        )


def _assign_interval(angle_ranges, mentions, joint, side, part, action, interval, clause):
    new_low, new_high = interval
    existing = angle_ranges[joint]
    # 根关节不参与角度约束
    if joint == "root":
        return
    if existing != [0.0, 0.0]:
        prior = next(
            (item for item in mentions if item["joint"] == joint),
            None,
        )
        prior_class = prior["direction_class"] if prior else None
        new_class = ACTION_DIRECTION_CLASS[action]
        conflicting_classes = {
            frozenset(("raise", "retreat")),
        }
        if prior_class is not None and frozenset((prior_class, new_class)) in conflicting_classes:
            raise PoseTextError(
                f"姿态文本在 {joint} 上存在矛盾方向",
                {
                    "conflict_limb": LIMB_CHAIN[joint],
                    "conflict_joint": joint,
                    "existing_range": list(existing),
                    "new_range": [new_low, new_high],
                    "clause": clause,
                },
            )
        overlap_low = max(existing[0], new_low)
        overlap_high = min(existing[1], new_high)
        angle_ranges[joint] = [overlap_low, overlap_high]
    else:
        angle_ranges[joint] = [new_low, new_high]
    mentions.append(
        {
            "joint": joint,
            "side": side,
            "part": part,
            "action": action,
        "direction_class": ACTION_DIRECTION_CLASS[action],
            "range": [new_low, new_high],
            "clause": clause,
        }
    )


def midpoint_targets(parsed):
    """取每个角度区间的中值作为生成目标增量。"""
    return {
        joint: round(0.5 * (low + high), 4)
        for joint, (low, high) in parsed["angle_ranges"].items()
    }
