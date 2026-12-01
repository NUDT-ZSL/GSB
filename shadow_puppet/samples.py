"""固定种子样本构造：轮廓掩码、关节树坐标与目标姿态文本。

所有样本文件落盘到 samples/ 目录：
- role_<id>_mask.png        二值轮廓掩码（0/255）
- role_<id>_mask.npy        布尔掩码数组（复核用）
- role_<id>_joints.csv      关节表：id,name,parent,depth,x,y
- role_<id>_joints.npy      关节坐标数组（14,2）
- role_<id>_poses.txt       目标姿态文本（每行一条）
- role_<id>_preview.png     掩码 + 关节真值叠加预览图

同一 seed 重复构造逐字节相同（确定性 rng + 固定文件名）。
"""

import csv
import os

import numpy as np
from PIL import Image

from . import geometry
from .skeleton import (
    BONE_LENGTHS,
    DEPTHS,
    JOINT_NAMES,
    PARENT,
    REST_COORDS,
    SEGMENT_OF_JOINT,
    rest_coords_array,
)

CANVAS_SIZE = 128
REST_RADIUS = 8.0
REST_MARGIN = 1

# 常规姿态文本（业务脚本会逐条生成）
POSE_TEXTS = [
    "抬左臂持刀亮相",
    "右腿后撤侧身",
    "右臂前摆并屈右肘",
    "转身并抬右腿屈膝",
]

# 人工构造的极端角度姿态（验收用：应判越界或错位）
EXTREME_POSES = [
    {"id": "extreme_arm", "text": "左臂平举至身后", "joint": "l_shoulder", "delta": 128.0},
    {"id": "extreme_leg", "text": "右腿高抬过头", "joint": "r_hip", "delta": 165.0},
]


def build_rest_mask(seed=20260705, size=CANVAS_SIZE):
    """构造默认站姿的闭合轮廓掩码。

    以与生成器一致的胶囊体光栅化站姿为基准，叠加固定 rng 的确定性
    边界抖动并做闭合填充，再外扩 declared margin 形成闭合包络，
    保证默认站姿完全贴合、正常姿态落在余量内、极端姿态触发越界。
    """
    rng = np.random.default_rng(seed)
    shape = (size, size)
    coords = rest_coords_array()

    base = _rest_character(shape)

    # 确定性边界抖动：边界像素按 rng 做一格外凸或内凹，形成可区分且仍闭合
    # 的轮廓；内凹不会破坏闭合性（仅薄边界一层），关节真值最后强制保留。
    boundary = geometry._boundary_pixels(base)
    noise = rng.choice([-1, 0, 1], size=shape, p=[0.22, 0.46, 0.32])
    outer_ring = geometry.dilate_mask(base, 1) & ~base
    grow = outer_ring & (noise == 1)
    shrink = boundary & (noise == -1)
    play_area = (base | grow) & ~shrink

    # 闭合填充：修复内部小空洞，保证所有关节真值落在掩码内
    inner = geometry.inner_distance_field(play_area)
    holes = (~play_area) & (inner > 0)
    play_area |= holes

    # 外扩声明余量，形成允许表演姿态活动的闭合轮廓包络
    envelope = geometry.dilate_mask(play_area, REST_MARGIN)
    for name, point in REST_COORDS.items():
        x, y = int(round(point[0])), int(round(point[1]))
        envelope[y, x] = True
        play_area[y, x] = True
    return envelope, play_area


def _rest_character(shape):
    """与生成器全分辨率渲染一致的默认站姿角色区域。"""
    base = np.zeros(shape, dtype=bool)
    # 躯干用较粗胶囊，四肢用统一半径，参数与 generator 全分辨率渲染一致
    torso_pairs = [
        (REST_COORDS["root"], REST_COORDS["spine"], 12.0),
        (REST_COORDS["l_hip"], REST_COORDS["r_hip"], 10.0),
        (REST_COORDS["l_shoulder"], REST_COORDS["r_shoulder"], 9.0),
    ]
    for p1, p2, radius in torso_pairs:
        base |= geometry.capsule_mask(shape, p1, p2, radius)

    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is None:
            continue
        radius = 7.2 if SEGMENT_OF_JOINT[name] != 1 else 12.0
        base |= geometry.capsule_mask(
            shape, REST_COORDS[parent], REST_COORDS[name], radius
        )
        base |= geometry.disk_mask(shape, REST_COORDS[name], radius)
    return base


def build_sample(seed=20260705, size=CANVAS_SIZE):
    """构造单个角色样本的全部内存对象。"""
    mask, play_area = build_rest_mask(seed=seed, size=size)
    coords = rest_coords_array()
    return {
        "role_id": "hero",
        "seed": seed,
        "size": size,
        "mask": mask,
        "play_area": play_area,
        "coords": coords,
        "pose_texts": list(POSE_TEXTS),
        "extreme_poses": [dict(item) for item in EXTREME_POSES],
        "declared_margin": REST_MARGIN,
    }


def write_sample(sample, samples_dir):
    """把样本对象落盘为可复核文件，返回写入文件清单。"""
    os.makedirs(samples_dir, exist_ok=True)
    role_id = sample["role_id"]
    prefix = os.path.join(samples_dir, f"role_{role_id}")
    written = []

    mask = sample["mask"]
    np.save(prefix + "_mask.npy", mask)
    written.append(prefix + "_mask.npy")
    image = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    image.save(prefix + "_mask.png")
    written.append(prefix + "_mask.png")

    np.save(prefix + "_play_area.npy", sample["play_area"])
    written.append(prefix + "_play_area.npy")

    coords = sample["coords"]
    np.save(prefix + "_joints.npy", coords)
    written.append(prefix + "_joints.npy")
    with open(prefix + "_joints.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["joint_id", "name", "parent", "depth", "segment", "x", "y"])
        for idx, name in enumerate(JOINT_NAMES):
            writer.writerow(
                [
                    idx,
                    name,
                    PARENT[name] or "",
                    DEPTHS[name],
                    SEGMENT_OF_JOINT.get(name, 0),
                    f"{coords[idx, 0]:.4f}",
                    f"{coords[idx, 1]:.4f}",
                ]
            )
    written.append(prefix + "_joints.csv")

    with open(prefix + "_poses.txt", "w", encoding="utf-8") as handle:
        handle.write("\n".join(sample["pose_texts"]) + "\n")
    written.append(prefix + "_poses.txt")

    preview = _render_preview(mask, coords)
    preview.save(prefix + "_preview.png")
    written.append(prefix + "_preview.png")
    return written


def _render_preview(mask, coords):
    rgb = np.zeros((mask.shape[0], mask.shape[1], 3), dtype=np.uint8)
    rgb[mask] = (60, 60, 78)
    for idx, name in enumerate(JOINT_NAMES):
        x, y = int(round(coords[idx, 0])), int(round(coords[idx, 1]))
        for dy in range(-1, 2):
            for dx in range(-1, 2):
                py, px = y + dy, x + dx
                if 0 <= py < mask.shape[0] and 0 <= px < mask.shape[1]:
                    rgb[py, px] = (255, 210, 90)
    return Image.fromarray(rgb, mode="RGB")


def ensure_samples(samples_dir, seed=20260705):
    """首次运行时构造样本；已存在则直接读回，保证目录始终可用。"""
    sample = build_sample(seed=seed)
    prefix = os.path.join(samples_dir, f"role_{sample['role_id']}")
    required = [
        prefix + "_mask.npy",
        prefix + "_mask.png",
        prefix + "_play_area.npy",
        prefix + "_joints.npy",
        prefix + "_joints.csv",
        prefix + "_poses.txt",
        prefix + "_preview.png",
    ]
    if all(os.path.exists(path) for path in required):
        return load_sample(samples_dir, sample["role_id"])
    write_sample(sample, samples_dir)
    return sample


def load_sample(samples_dir, role_id="hero"):
    prefix = os.path.join(samples_dir, f"role_{role_id}")
    mask = np.load(prefix + "_mask.npy")
    play_area = np.load(prefix + "_play_area.npy")
    coords = np.load(prefix + "_joints.npy")
    with open(prefix + "_poses.txt", encoding="utf-8") as handle:
        pose_texts = [line.strip() for line in handle if line.strip()]
    return {
        "role_id": role_id,
        "seed": 20260705,
        "size": mask.shape[0],
        "mask": mask,
        "play_area": play_area,
        "coords": coords,
        "pose_texts": pose_texts,
        "extreme_poses": [dict(item) for item in EXTREME_POSES],
        "declared_margin": REST_MARGIN,
    }


def bone_length_report():
    return dict(BONE_LENGTHS)
