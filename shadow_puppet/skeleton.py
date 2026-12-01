"""皮影角色关节树、默认姿态与前向运动学。

14 个关节：根、脊柱、左右肩肘腕、左右髋膝踝。
关节坐标均为像素坐标 (x, y)，原点在画布左上角。
"""

import math

import numpy as np

ROOT = "root"
SPINE = "spine"
L_SHOULDER = "l_shoulder"
L_ELBOW = "l_elbow"
L_WRIST = "l_wrist"
R_SHOULDER = "r_shoulder"
R_ELBOW = "r_elbow"
R_WRIST = "r_wrist"
L_HIP = "l_hip"
L_KNEE = "l_knee"
L_ANKLE = "l_ankle"
R_HIP = "r_hip"
R_KNEE = "r_knee"
R_ANKLE = "r_ankle"

JOINT_NAMES = [
    ROOT,
    SPINE,
    L_SHOULDER,
    L_ELBOW,
    L_WRIST,
    R_SHOULDER,
    R_ELBOW,
    R_WRIST,
    L_HIP,
    L_KNEE,
    L_ANKLE,
    R_HIP,
    R_KNEE,
    R_ANKLE,
]
JOINT_INDEX = {name: idx for idx, name in enumerate(JOINT_NAMES)}

PARENT = {
    ROOT: None,
    SPINE: ROOT,
    L_SHOULDER: SPINE,
    L_ELBOW: L_SHOULDER,
    L_WRIST: L_ELBOW,
    R_SHOULDER: SPINE,
    R_ELBOW: R_SHOULDER,
    R_WRIST: R_ELBOW,
    L_HIP: ROOT,
    L_KNEE: L_HIP,
    L_ANKLE: L_KNEE,
    R_HIP: ROOT,
    R_KNEE: R_HIP,
    R_ANKLE: R_KNEE,
}

# 每个子关节对应一条肢体段，段编号从 1 开始（越界清单使用）
SEGMENT_OF_JOINT = {
    SPINE: 1,
    L_SHOULDER: 2,
    L_ELBOW: 3,
    L_WRIST: 4,
    R_SHOULDER: 5,
    R_ELBOW: 6,
    R_WRIST: 7,
    L_HIP: 8,
    L_KNEE: 9,
    L_ANKLE: 10,
    R_HIP: 11,
    R_KNEE: 12,
    R_ANKLE: 13,
}

# 关节所属肢体链（错位清单展示用）
LIMB_CHAIN = {
    ROOT: "torso",
    SPINE: "torso",
    L_SHOULDER: "left_arm",
    L_ELBOW: "left_arm",
    L_WRIST: "left_arm",
    R_SHOULDER: "right_arm",
    R_ELBOW: "right_arm",
    R_WRIST: "right_arm",
    L_HIP: "left_leg",
    L_KNEE: "left_leg",
    L_ANKLE: "left_leg",
    R_HIP: "right_leg",
    R_KNEE: "right_leg",
    R_ANKLE: "right_leg",
}

# 默认站立姿态（T/A 之间的自然站姿）关节坐标，128x128 画布
REST_COORDS = {
    ROOT: (64.0, 74.0),
    SPINE: (64.0, 46.0),
    L_SHOULDER: (55.0, 44.0),
    L_ELBOW: (40.0, 55.0),
    L_WRIST: (28.0, 65.0),
    R_SHOULDER: (73.0, 44.0),
    R_ELBOW: (88.0, 55.0),
    R_WRIST: (100.0, 65.0),
    L_HIP: (58.0, 76.0),
    L_KNEE: (55.0, 96.0),
    L_ANKLE: (53.0, 116.0),
    R_HIP: (70.0, 76.0),
    R_KNEE: (73.0, 96.0),
    R_ANKLE: (75.0, 116.0),
}

# 默认相对角度（父->子方向，角度制，+x 为 0，逆时针为正）
DEFAULT_ANGLES = {}
BONE_LENGTHS = {}
for _name, _parent in PARENT.items():
    if _parent is None:
        DEFAULT_ANGLES[_name] = 0.0
        BONE_LENGTHS[_name] = 0.0
        continue
    _px, _py = REST_COORDS[_parent]
    _cx, _cy = REST_COORDS[_name]
    BONE_LENGTHS[_name] = math.hypot(_cx - _px, _cy - _py)
    DEFAULT_ANGLES[_name] = math.degrees(math.atan2(-(_cy - _py), _cx - _px))

MAX_TREE_DEPTH = 3


def rest_coords_array():
    return np.array([REST_COORDS[name] for name in JOINT_NAMES], dtype=np.float64)


def tree_depth(name):
    depth = 0
    while PARENT[name] is not None:
        depth += 1
        name = PARENT[name]
    return depth


DEPTHS = {name: tree_depth(name) for name in JOINT_NAMES}


def check_tree_links():
    """检查关节树是否断链，返回首个断链关节名，无问题返回 None。"""
    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is not None and parent not in JOINT_INDEX:
            return name
    return None


def forward_kinematics(root_xy, relative_angles):
    """依据根坐标与各关节相对角度做前向运动学。

 relative_angles: 关节名 -> 相对父关节的世界系角度（角度制）。
    返回 JOINT_NAMES 顺序的 (14, 2) 坐标数组。
    """
    coords = {}
    root_xy = np.asarray(root_xy, dtype=np.float64)
    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is None:
            coords[name] = root_xy.copy()
            continue
        angle = math.radians(relative_angles[name])
        length = BONE_LENGTHS[name]
        offset = np.array(
            [length * math.cos(angle), -length * math.sin(angle)],
            dtype=np.float64,
        )
        coords[name] = coords[parent] + offset
    return np.array([coords[name] for name in JOINT_NAMES], dtype=np.float64)


def angles_from_coords(coords):
    """由一组关节坐标反算各关节相对父关节的角度。"""
    coords = np.asarray(coords, dtype=np.float64)
    angles = {}
    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is None:
            angles[name] = 0.0
            continue
        child = coords[JOINT_INDEX[name]]
        par = coords[JOINT_INDEX[parent]]
        delta = child - par
        angles[name] = math.degrees(math.atan2(-delta[1], delta[0]))
    return angles


def direction_label(dx, dy):
    """把位移向量映射为 8 方向中文标签。"""
    if math.hypot(dx, dy) < 1e-9:
        return "重合"
    angle = math.degrees(math.atan2(-dy, dx)) % 360.0
    labels = [
        (0.0, "东"),
        (45.0, "东北"),
        (90.0, "北"),
        (135.0, "西北"),
        (180.0, "西"),
        (225.0, "西南"),
        (270.0, "南"),
        (315.0, "东南"),
    ]
    best = min(labels, key=lambda item: min(abs(angle - item[0]), 360.0 - abs(angle - item[0])))
    return best[1]


def chain_names(name):
    """返回从根到指定关节的关节名链路。"""
    chain = []
    current = name
    while current is not None:
        chain.append(current)
        current = PARENT[current]
    chain.reverse()
    return chain
