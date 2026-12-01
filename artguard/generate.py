"""固定种子的巡检照片与真值生成器。

产出目录（``out``）：

```
photos/view_XX.png            巡检照片（内核运行期输入）
camera.json                   相机内参（合法输入，不含外参真值）
model/artwork_model.json      分区几何模型 + 材料容差 + 关键点名义定义
manifest.json                 数据集清单
truth/                        真值（独立目录，相机运动估计禁止读取）
  poses/view_XX.json          每张照片内外参真值
  keypoints.json              关键点本次作品坐标真值与损伤记录
  masks/ped_view_XX.png       背景行人类别掩码
  masks/tree_view_XX.png      树木类别掩码
  masks/labels_view_XX.png    全类别标签图（部件序号/树/行人）
  generator.json              种子、场景与调度记录
```

同一 ``(seed, scenario)`` 连续两次生成的全部文件逐字节一致。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
from PIL import Image

from .geometry import (
    Mesh,
    deform_point,
    deform_mesh,
    look_at_R_wc,
    pose_from_center_target,
    project_points,
)
from .markers import detect_markers
from .model import ArtworkModel, build_canonical_model
from .render import (
    LABEL_PEDESTRIAN,
    LABEL_TREE,
    RenderObject,
    ground_mesh,
    rasterize,
    save_label_png,
    save_png,
)
from .imgutil import save_rgb


SEED_DAMAGE = 0xD1A6
SEED_CAMERA = 0xCA7E
SEED_CAMERA_PY = 0xCA7F
SEED_ACTOR = 0xA070
SEED_ACTOR_RNG = 0xA071
SEED_BLOCK = 0xB10C
SEED_FOCAL = 0xF0CA


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _transform_mesh(mesh: Mesh, yaw: float, translation: np.ndarray, scale: float = 1.0) -> Mesh:
    c, s = np.cos(yaw), np.sin(yaw)
    rot = np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])
    verts = (mesh.vertices * scale) @ rot.T + np.asarray(translation)
    normals = mesh.vertex_normals @ rot.T
    return Mesh(verts, mesh.faces.copy(), normals, name=mesh.name)


def _tree_objects(rng: random.Random, pos: np.ndarray, scale: float) -> list[RenderObject]:
    """确定性程序化树木：树干 + 多团树冠，全部标签为 LABEL_TREE。"""
    from .geometry import cylinder_mesh, sphere_mesh

    objs: list[RenderObject] = []
    trunk_h = rng.uniform(2.4, 3.2) * scale
    tv, tf, tn = cylinder_mesh(
        pos + np.array([0.0, 0.0, 0.0]),
        pos + np.array([0.0, trunk_h, 0.0]),
        0.16 * scale, 0.09 * scale, segments=10,
    )
    objs.append(RenderObject(Mesh(tv, tf, tn, "trunk"), LABEL_TREE, (0.30, 0.20, 0.12),
                             metalness=0.0, smooth=True, kind="matte", grain=0.08))
    greens = [(0.15, 0.36, 0.15), (0.20, 0.44, 0.17), (0.26, 0.50, 0.20), (0.18, 0.40, 0.22)]
    for k in range(4):
        center = pos + np.array([
            rng.uniform(-0.9, 0.9) * scale,
            trunk_h + rng.uniform(-0.2, 0.9) * scale,
            rng.uniform(-0.9, 0.9) * scale,
        ])
        radius = rng.uniform(0.85, 1.45) * scale
        sv, sf, sn = sphere_mesh(center, radius, seg_u=14, seg_v=9)
        objs.append(RenderObject(Mesh(sv, sf, sn, "canopy"), LABEL_TREE,
                                 greens[k % len(greens)], metalness=0.0, smooth=True,
                                 kind="matte", grain=0.10))
    return objs


def _pedestrian_objects(rng: random.Random, pos: np.ndarray, yaw: float, scale: float) -> list[RenderObject]:
    """简化人形（腿/躯干/头/臂），全部标签为 LABEL_PEDESTRIAN。"""
    from .geometry import box_mesh, cylinder_mesh, sphere_mesh

    clothing = rng.choice([
        (0.13, 0.18, 0.34), (0.68, 0.14, 0.14), (0.42, 0.43, 0.47),
        (0.72, 0.63, 0.48), (0.10, 0.46, 0.48), (0.85, 0.55, 0.12),
    ])
    pants = (0.12, 0.13, 0.17)
    skin = (0.78, 0.60, 0.47)
    raw: list[tuple[Mesh, tuple, dict]] = []
    for sx in (-0.11, 0.11):
        v, f, n = cylinder_mesh((sx, 0.06, 0.0), (sx * 0.8, 0.86, 0.02), 0.085, 0.075, segments=10)
        raw.append((Mesh(v, f, n, "leg"), pants, {"metalness": 0.0, "kind": "matte", "smooth": True}))
    v, f, n = box_mesh((0.0, 1.16, 0.0), (0.44, 0.62, 0.27))
    raw.append((Mesh(v, f, n, "torso"), clothing, {"metalness": 0.0, "kind": "matte", "smooth": False}))
    v, f, n = sphere_mesh((0.0, 1.62, 0.0), 0.135, seg_u=14, seg_v=9)
    raw.append((Mesh(v, f, n, "head"), skin, {"metalness": 0.0, "kind": "matte", "smooth": True}))
    for sx in (-1.0, 1.0):
        v, f, n = cylinder_mesh((0.25 * sx, 1.42, 0.0), (0.31 * sx, 0.95, 0.06), 0.06, 0.05, segments=8)
        raw.append((Mesh(v, f, n, "arm"), clothing, {"metalness": 0.0, "kind": "matte", "smooth": True}))
    objs = []
    for mesh, color, kw in raw:
        tm = _transform_mesh(mesh, yaw, np.asarray(pos, dtype=float), scale)
        objs.append(RenderObject(tm, LABEL_PEDESTRIAN, color, grain=0.05, **kw))
    return objs


def _visible_kp_ids(model: ArtworkModel, cameras: list[dict], width: int, height: int,
                    min_views: int = 2) -> set[str]:
    """按正面朝向与入画条件估计每个关键点在多少个环绕视角可见（不依赖真值掩码）。"""
    visible: set[str] = set()
    for kp in model.points:
        count = 0
        for cam in cameras:
            if cam.get("kind") != "orbit":
                continue
            uv, _ = project_points(kp.xyz[None, :], cam["K"], R_wc=cam["R_wc"], C=cam["C"])
            u, v = float(uv[0, 0]), float(uv[0, 1])
            if not (16 < u < width - 16 and 16 < v < height - 16):
                continue
            to_cam = cam["C"] - kp.xyz
            to_cam_n = to_cam / max(float(np.linalg.norm(to_cam)), 1e-9)
            if float(kp.normal @ to_cam_n) > 0.05:
                count += 1
        if count >= min_views:
            visible.add(kp.kp_id)
    return visible


def _probe_robust_keypoints(
    model: ArtworkModel, cameras: list[dict], seed: int, width: int, height: int, supersample: int
) -> set[str]:
    """第一遍无损伤渲染并实际跑标靶检测，返回在足够多环绕视角中稳定检出的关键点。"""
    need = max(2, min(3, len(cameras)))
    hits: dict[str, int] = {kp.kp_id: 0 for kp in model.points}
    for cam in cameras:
        rgb, _labels = _render_view(
            model, [], cam, int(cam["index"]), int(seed), width, height, supersample, blocked=False
        )
        for det in detect_markers(rgb, model):
            hits[det.kp_id] = hits.get(det.kp_id, 0) + 1
    return {kid for kid, count in hits.items() if count >= need}


def _choose_damages(model: ArtworkModel, seed: int, scenario: str,
                    cameras: list[dict] | None = None, width: int = 1280, height: int = 960,
                    robust_ids: set[str] | None = None) -> list[dict]:
    rng = random.Random(seed ^ SEED_DAMAGE)
    if scenario == "baseline":
        return []
    by_zone: dict[str, list] = {}
    for kp in model.points:
        by_zone.setdefault(kp.zone_id, []).append(kp)
    geometric_visible = _visible_kp_ids(model, cameras or [], width, height) if cameras else {k.kp_id for k in model.points}
    pool = robust_ids if robust_ids is not None else geometric_visible
    damages: list[dict] = []
    plan = {"Z_STEEL": 2, "Z_ALLOY": 2, "Z_BRONZE": 2}
    for zone_id, count in plan.items():
        candidates = [kp for kp in by_zone[zone_id] if kp.kp_id in pool]
        if len(candidates) < count:
            candidates = [kp for kp in by_zone[zone_id] if kp.kp_id in geometric_visible]
        if len(candidates) < count:
            candidates = list(by_zone[zone_id])
        rng.shuffle(candidates)
        for kp in candidates[:count]:
            tol = model.zones[zone_id].tolerance_m
            magnitude = tol * rng.uniform(3.2, 7.5)
            sign = -1.0 if rng.random() < 0.7 else 1.0
            damages.append({
                "kp_id": kp.kp_id,
                "center": kp.xyz.tolist(),
                "normal": kp.normal.tolist(),
                "radius": rng.uniform(0.22, 0.34),
                "displacement": round(sign * magnitude, 6),
                "kind": "dent" if sign < 0 else "peel_lift",
            })
    # 两个容差内的微小扰动（不应超差，用于检验误报），且不与大损伤点重复
    selected_ids = {d["kp_id"] for d in damages}
    extra_pool = [kp for kp in model.points if kp.kp_id in pool and kp.kp_id not in selected_ids]
    if len(extra_pool) < 2:
        extra_pool = [kp for kp in model.points if kp.kp_id not in selected_ids]
    extras = rng.sample(extra_pool, min(2, len(extra_pool)))
    for kp in extras:
        magnitude = rng.uniform(0.0012, 0.0028)
        damages.append({
            "kp_id": kp.kp_id,
            "center": kp.xyz.tolist(),
            "normal": kp.normal.tolist(),
            "radius": rng.uniform(0.15, 0.22),
            "displacement": round(-magnitude, 6),
            "kind": "minor_within_tolerance",
        })
    return damages


def _frame_camera(C, T, model, K, W, H, rng) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """调整相机距离保证作品整体入画并留边。"""
    C = np.asarray(C, dtype=float)
    T = np.asarray(T, dtype=float)
    all_verts = np.vstack([p.mesh.vertices for p in model.parts])
    for _ in range(8):
        R = look_at_R_wc(C, T)
        uv, _ = project_points(all_verts, K, R_wc=R, C=C)
        margin_x = 0.07 * W
        margin_y = 0.06 * H
        if (uv[:, 0].min() > margin_x and uv[:, 0].max() < W - margin_x
                and uv[:, 1].min() > margin_y and uv[:, 1].max() < H - margin_y):
            return R, C, K
        direction = C - T
        C = T + direction * 1.18
        C[1] = max(C[1], 0.9)
    return look_at_R_wc(C, T), C, K


def _build_cameras(model: ArtworkModel, seed: int, n_good: int, W: int, H: int, f_global: float):
    rng = np.random.default_rng(seed ^ SEED_CAMERA)
    py = random.Random(seed ^ SEED_CAMERA_PY)
    cameras = []
    base_az = py.uniform(0.0, 2 * np.pi)
    for i in range(n_good):
        az = base_az + i * (2 * np.pi / n_good) + py.uniform(-0.18, 0.18)
        radius = py.uniform(6.9, 9.2)
        cy = py.uniform(1.15, 2.05)
        C = np.array([radius * np.cos(az), cy, radius * np.sin(az)])
        T = np.array([py.uniform(-0.15, 0.15), py.uniform(2.55, 2.95), py.uniform(-0.15, 0.15)])
        f = f_global
        K = np.array([[f, 0.0, W / 2.0], [0.0, f, H / 2.0], [0.0, 0.0, 1.0]])
        R, C, K = _frame_camera(C, T, model, K, W, H, rng)
        cameras.append({
            "index": i, "kind": "orbit", "C": C, "T": T, "R_wc": R, "K": K,
            "azimuth_deg": float(np.degrees(az) % 360.0), "radius": float(np.linalg.norm(C[:2])),
            "f_px": float(f_global),
        })
    return cameras


def _render_view(
    model: ArtworkModel,
    damages: list[dict],
    camera: dict,
    view_index: int,
    seed: int,
    W: int, H: int,
    supersample: int,
    blocked: bool = False,
):
    """渲染单个视角，返回 (rgb_target, labels_target, objects_meta)。"""
    py = random.Random(seed ^ (SEED_ACTOR + view_index * 7919))
    rng = np.random.default_rng(seed ^ (SEED_ACTOR_RNG + view_index * 104729))
    R, C, K = camera["R_wc"], camera["C"], camera["K"]

    objects: list[RenderObject] = []
    blobs: list[dict] = []

    # 地面
    objects.append(RenderObject(ground_mesh(90.0), 0, (0.50, 0.49, 0.46),
                                metalness=0.0, smooth=False, kind="ground", grain=0.05,
                                shadow_blobs=blobs))

    # 雕塑部件（应用本次损伤变形）
    for code, part in enumerate(model.parts, start=1):
        deformed = deform_mesh(part.mesh, damages)
        objects.append(RenderObject(
            deformed, label=code, albedo=part.albedo, metalness=part.metalness,
            shininess=part.shininess, smooth=(part.part_id not in ("P01", "P07")),
            kind="metal", grain=0.03,
        ))
        top_y = float(part.mesh.vertices[:, 1].max())
        cx = float(part.mesh.vertices[:, 0].mean())
        cz = float(part.mesh.vertices[:, 2].mean())
        height = max(top_y, 0.6)
        blobs.append({
            "cx": cx + 0.55 * height * 0.35, "cz": cz - 0.46 * height * 0.35,
            "rx": 0.9 + height * 0.10, "rz": 0.9 + height * 0.10,
            "angle": 0.3, "strength": 0.30,
        })

    # 关键点标靶（位于变形后的实际表面）
    damage_by_kp = {d["kp_id"]: d for d in damages}
    for kp in model.points:
        actual = deform_point(kp.xyz, damages)
        n = kp.normal
        part_code = model.part_index(kp.part_id) + 1
        from .geometry import disc_mesh
        bv, bf, bn = disc_mesh(actual + n * 0.004, n, kp.radius * 1.35, segments=26)
        objects.append(RenderObject(Mesh(bv, bf, bn, "marker_back"), part_code, (0.96, 0.96, 0.94),
                                    unlit=True, smooth=True, kind="marker"))
        cv, cf, cn = disc_mesh(actual + n * 0.008, n, kp.radius, segments=26)
        objects.append(RenderObject(Mesh(cv, cf, cn, "marker"), part_code,
                                    tuple(c / 255.0 for c in kp.color),
                                    unlit=True, smooth=True, kind="marker"))

    # 背景树木与行人（确定性布局）。环绕视角把演员布置在相机侧向/远景，
    # 使其频繁入画但不大面积遮挡作品关键点；遮挡视角沿视线放置专用阻挡物。
    right_axis = R[0]
    fwd_axis = R[2]

    def side_ground_pos(lat_lo: float, lat_hi: float, dep_lo: float, dep_hi: float) -> np.ndarray:
        sign = py.choice([-1.0, 1.0])
        lateral = sign * py.uniform(lat_lo, lat_hi)
        depth = py.uniform(dep_lo, dep_hi)
        pos = right_axis * lateral + fwd_axis * depth
        pos[1] = 0.0
        return pos

    if blocked:
        # 少量环境演员
        for _ in range(py.randint(1, 2)):
            az = py.uniform(0, 2 * np.pi)
            rad = py.uniform(10.0, 15.0)
            pos = np.array([rad * np.cos(az), 0.0, rad * np.sin(az)])
            objects.extend(_tree_objects(py, pos, py.uniform(0.9, 1.2)))
        # 沿相机→作品视线放置一棵大树 + 一名行人，造成大面积遮挡
        T = camera["T"]
        sight = T - C
        sight_len = max(float(np.linalg.norm(sight)), 1e-6)
        d_tree = py.uniform(2.0, 2.8)
        tree_pos = C + sight * (d_tree / sight_len)
        tree_pos[1] = 0.0
        objects.extend(_tree_objects(py, tree_pos, py.uniform(1.5, 1.9)))
        d_ped = py.uniform(3.0, 3.6)
        ped_pos = C + sight * (d_ped / sight_len)
        ped_pos[0] += py.uniform(-0.25, 0.25)
        ped_pos[2] += py.uniform(-0.25, 0.25)
        ped_pos[1] = 0.0
        objects.extend(_pedestrian_objects(py, ped_pos, py.uniform(0, 2 * np.pi), py.uniform(1.0, 1.1)))
    else:
        # 侧向树木（画面两侧）
        for _ in range(py.randint(2, 3)):
            pos = side_ground_pos(3.1, 4.6, -0.6, 2.6)
            objects.extend(_tree_objects(py, pos, py.uniform(0.8, 1.12)))
        # 远景树木（画面深处，尺度较小）
        for _ in range(py.randint(1, 2)):
            az = py.uniform(0, 2 * np.pi)
            rad = py.uniform(11.0, 16.0)
            pos = np.array([rad * np.cos(az), 0.0, rad * np.sin(az)])
            objects.extend(_tree_objects(py, pos, py.uniform(0.9, 1.2)))
        # 侧向行人
        for _ in range(py.randint(2, 3)):
            pos = side_ground_pos(2.9, 4.3, -1.2, 1.6)
            yaw = py.uniform(0, 2 * np.pi)
            scale = py.uniform(0.92, 1.06)
            objects.extend(_pedestrian_objects(py, pos, yaw, scale))
            blobs.append({"cx": pos[0] + 0.2, "cz": pos[2] - 0.2, "rx": 0.45, "rz": 0.35,
                          "angle": 0.0, "strength": 0.28})

    ss = max(1, int(supersample))
    K_ss = K.copy()
    K_ss[0, 0] *= ss
    K_ss[1, 1] *= ss
    K_ss[0, 2] = W * ss / 2.0
    K_ss[1, 2] = H * ss / 2.0
    res = rasterize(objects, R, C, K_ss, W * ss, H * ss, shade=True)

    rgb_img = Image.fromarray(res.rgb, mode="RGB").resize((W, H), Image.LANCZOS)
    rgb_target = np.asarray(rgb_img, dtype=np.uint8)
    lab_img = Image.fromarray(res.labels.astype(np.uint8), mode="L").resize((W, H), Image.NEAREST)
    labels_target = np.asarray(lab_img, dtype=np.int32)
    return rgb_target, labels_target


def generate_dataset(
    seed: int,
    out_dir: str | Path,
    scenario: str = "current",
    n_good_views: int = 6,
    with_blocked_view: bool = True,
    width: int = 1280,
    height: int = 960,
    supersample: int = 2,
) -> dict:
    """生成完整数据集与真值，返回清单摘要。"""
    out = Path(out_dir)
    photos_dir = out / "photos"
    model_dir = out / "model"
    truth_dir = out / "truth"
    pose_dir = truth_dir / "poses"
    mask_dir = truth_dir / "masks"
    for d in (photos_dir, model_dir, pose_dir, mask_dir):
        d.mkdir(parents=True, exist_ok=True)

    model = build_canonical_model()
    model.save(model_dir / "artwork_model.json")
    focal_rng = random.Random(int(seed) ^ SEED_FOCAL)
    f_global = focal_rng.uniform(1050.0, 1250.0)
    cameras = _build_cameras(model, int(seed), n_good_views, width, height, f_global)
    if scenario == "baseline":
        damages = []
    else:
        robust_ids = _probe_robust_keypoints(
            model, cameras, int(seed), width, height, supersample
        )
        damages = _choose_damages(
            model, int(seed), scenario, cameras, width, height, robust_ids=robust_ids
        )

    if with_blocked_view:
        py = random.Random(int(seed) ^ SEED_BLOCK)
        az = py.uniform(0, 2 * np.pi)
        radius = py.uniform(4.8, 5.6)
        C = np.array([radius * np.cos(az), py.uniform(1.35, 1.75), radius * np.sin(az)])
        T = np.array([0.0, py.uniform(2.55, 2.85), 0.0])
        f = f_global
        K = np.array([[f, 0.0, width / 2.0], [0.0, f, height / 2.0], [0.0, 0.0, 1.0]])
        R, C, K = _frame_camera(C, T, model, K, width, height, np.random.default_rng(seed))
        cameras.append({
            "index": len(cameras), "kind": "blocked", "C": C, "T": T, "R_wc": R, "K": K,
            "azimuth_deg": float(np.degrees(az) % 360.0), "radius": float(np.linalg.norm(C[:2])),
            "f_px": float(f_global),
        })

    view_records = []
    for cam in cameras:
        vi = int(cam["index"])
        blocked = cam["kind"] == "blocked"
        rgb, labels = _render_view(
            model, damages, cam, vi, int(seed), width, height, supersample, blocked=blocked
        )
        # 遮挡视角自检：若标靶仍过多，不做复杂重试（布局已保证大面积遮挡）；
        # 这里仅记录检测数，验收会核对 E_POSE。
        dets = detect_markers(rgb, model)
        photo_path = photos_dir / f"view_{vi:02d}.png"
        save_rgb(rgb, photo_path)

        ped_mask = (labels == LABEL_PEDESTRIAN).astype(np.uint8) * 255
        tree_mask = (labels == LABEL_TREE).astype(np.uint8) * 255
        save_png(ped_mask, mask_dir / f"ped_view_{vi:02d}.png")
        save_png(tree_mask, mask_dir / f"tree_view_{vi:02d}.png")
        save_label_png(labels, mask_dir / f"labels_view_{vi:02d}.png")

        uv_true, _ = project_points(
            np.array([kp.xyz for kp in model.points]), cam["K"], R_wc=cam["R_wc"], C=cam["C"]
        )
        pose_truth = {
            "view_index": vi,
            "kind": cam["kind"],
            "image": f"photos/view_{vi:02d}.png",
            "width": width,
            "height": height,
            "K": cam["K"].tolist(),
            "C_world": [round(float(v), 6) for v in cam["C"]],
            "R_wc": np.round(cam["R_wc"], 9).tolist(),
            "target_world": [round(float(v), 6) for v in cam["T"]],
            "azimuth_deg": round(cam["azimuth_deg"], 3),
            "camera_radius_m": round(cam["radius"], 4),
            "focal_px": round(cam["f_px"], 2),
            "keypoint_projection_uv": {
                kp.kp_id: [round(float(uv_true[i, 0]), 3), round(float(uv_true[i, 1]), 3)]
                for i, kp in enumerate(model.points)
            },
            "detected_marker_count_after_render": len(dets),
        }
        _write_json(pose_dir / f"view_{vi:02d}.json", pose_truth)
        view_records.append({
            "view_index": vi, "kind": cam["kind"],
            "image": pose_truth["image"],
            "detected_markers": len(dets),
        })

    kp_truth = []
    for kp in model.points:
        actual = deform_point(kp.xyz, damages)
        related = [d for d in damages if d["kp_id"] == kp.kp_id]
        kp_truth.append({
            "kp_id": kp.kp_id,
            "part_id": kp.part_id,
            "zone_id": kp.zone_id,
            "nominal_xyz": [round(float(v), 6) for v in kp.xyz],
            "xyz_true": [round(float(v), 6) for v in actual],
            "normal": [round(float(v), 6) for v in kp.normal],
            "damage": related[0] if related else None,
        })
    _write_json(truth_dir / "keypoints.json", {
        "format": "artguard-keypoint-truth",
        "format_version": 1,
        "artwork_id": model.artwork_id,
        "seed": int(seed),
        "scenario": scenario,
        "keypoints": kp_truth,
    })
    _write_json(truth_dir / "generator.json", {
        "format": "artguard-generator-truth",
        "format_version": 1,
        "seed": int(seed),
        "scenario": scenario,
        "width": width,
        "height": height,
        "supersample": supersample,
        "damages": damages,
        "views": view_records,
        "notice": "真值文件仅供独立验收核对，相机运动估计运行期禁止读取本目录。",
    })
    _write_json(out / "camera.json", {
        "format": "artguard-camera",
        "format_version": 1,
        "width": width,
        "height": height,
        "K": [[float(v) for v in row] for row in cameras[0]["K"]],
        "note": "所有视角使用相同内参（固定焦距巡检相机）；外参真值见 truth/，运行期不得读取。",
    })
    _write_json(out / "manifest.json", {
        "format": "artguard-inspection-dataset",
        "format_version": 1,
        "artwork_id": model.artwork_id,
        "artwork_name": model.name,
        "seed": int(seed),
        "scenario": scenario,
        "n_views": len(cameras),
        "photos_dir": "photos",
        "camera_file": "camera.json",
        "model_file": "model/artwork_model.json",
        "truth_dir": "truth",
    })
    return {
        "out_dir": str(out),
        "seed": seed,
        "scenario": scenario,
        "n_views": len(cameras),
        "views": view_records,
        "n_damages": len(damages),
    }
