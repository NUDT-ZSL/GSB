"""按固定整数种子生成地热站隔行监测素材。

生成的每段素材包含：
- 隔行帧序列 ``<clip>_interlaced.npy``：形状 (N,H,W) uint8，
  0-based 偶数行为奇场（1-based 奇数行），奇数行为偶场；
- 按场序真值组装的参照帧 ``<clip>_reference.npy``：验收逐像素基准；
- 场流 ``<clip>_fieldstream.npy``：48 个半高场图像（审计用）；
- 逐帧运动幅度 CSV；
- 清单 manifest、分段场序标记 markers.csv（含注入错误标记段）、
  真值 truth.json 与标记修订单 marker_revision.json。

行序约定（与 config/field_config.json 一致）：
    odd_first 组装：recon[0::2] = 奇场 O；recon[1::2] = 偶场 E
    even_first 组装：recon[0::2] = 偶场 E；recon[1::2] = 奇场 O
生成器先产出按场时间连续的半高场流 F[0..2N-1]，真值参照帧恒为
weave(F[2i], F[2i+1])（较早场放在偶数行位）；真实场序标签决定
较早场落在隔行数组的哪个行槽。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .common import dump_json, resolve, write_csv

CLIP_SPECS: list[dict[str, Any]] = [
    {
        "clip_id": "wall_static",
        "title": "静止井壁构造样本",
        "role": "static_wall_sample",
        "kind": "wall",
        "truth_order": "odd_first",
        "seed_offset": 101,
        "drift_pattern": [1],  # 每个场时间的全局纵向位移（场行），恒定慢漂移
        "streak_count": 0,
    },
    {
        "clip_id": "flush_fast",
        "title": "快速冲刷构造样本",
        "role": "fast_flush_sample",
        "kind": "flush",
        "truth_order": "odd_first",
        "seed_offset": 202,
        "drift_pattern": [2, 3, 4, 2, 3, 4],  # 强冲刷下的快速全局运动
        "streak_count": 18,
    },
    {
        "clip_id": "scale_scratch",
        "title": "结垢横纹与错误场序标记片段",
        "role": "injected_wrong_marker_clip",
        "kind": "scratch",
        "truth_order": "even_first",
        "seed_offset": 303,
        "drift_pattern": [1, 1, 2, 1],  # 运动量在阈值附近逐帧交替
        "streak_count": 7,
        "inject_segment": {"frame_start": 6, "frame_end": 22, "wrong_order": "odd_first"},
        "scratch_tall_row": 58,  # 高场景画布中的标志性横纹行，沿注入区间穿越视口
    },
]

MARKER_ROWS: list[dict[str, Any]] = [
    {"clip_id": "wall_static", "seg_id": "wall_static#full", "frame_start": 0, "frame_end": 24,
     "declared_field_order": "odd_first", "is_injected_wrong": 0, "note": "静止井壁样本，标记与真值一致"},
    {"clip_id": "flush_fast", "seg_id": "flush_fast#full", "frame_start": 0, "frame_end": 24,
     "declared_field_order": "odd_first", "is_injected_wrong": 0, "note": "快速冲刷样本，标记与真值一致"},
    {"clip_id": "scale_scratch", "seg_id": "scale_scratch#head", "frame_start": 0, "frame_end": 6,
     "declared_field_order": "even_first", "is_injected_wrong": 0, "note": "注入片段之前，标记正确"},
    {"clip_id": "scale_scratch", "seg_id": "scale_scratch#inj", "frame_start": 6, "frame_end": 22,
     "declared_field_order": "odd_first", "is_injected_wrong": 1,
     "note": "注入的错误场序标记：声明 odd_first，真值为 even_first"},
    {"clip_id": "scale_scratch", "seg_id": "scale_scratch#tail", "frame_start": 22, "frame_end": 24,
     "declared_field_order": "even_first", "is_injected_wrong": 0, "note": "注入片段之后，标记正确"},
]

REVISION: dict[str, Any] = {
    "revision_id": "MARKER-REV-001",
    "title": "场序标记复核修订单",
    "changes": [
        {
            "clip_id": "scale_scratch",
            "seg_id": "scale_scratch#inj",
            "frame_start": 6,
            "frame_end": 22,
            "revised_field_order": "even_first",
            "reason": "双假设残差裁定与真值一致：该段真实场序为 even_first，原 odd_first 为注入的错误标记",
        }
    ],
}


def _smooth_separable(img: np.ndarray, taps: tuple[float, ...] = (1.0, 2.0, 1.0)) -> np.ndarray:
    """确定性可分离轻度平滑（边缘复制填充），用于柔化合成边缘。"""
    kernel = np.asarray(taps, dtype=np.float64)
    kernel = kernel / kernel.sum()
    radius = len(kernel) // 2

    def conv1(a: np.ndarray, axis: int) -> np.ndarray:
        pad_width = [(0, 0)] * a.ndim
        pad_width[axis] = (radius, radius)
        padded = np.pad(a, pad_width, mode="edge")
        out = np.zeros_like(a, dtype=np.float64)
        for k, weight in enumerate(kernel):
            sl = [slice(None)] * a.ndim
            sl[axis] = slice(k, k + a.shape[axis])
            out += weight * padded[tuple(sl)]
        return out

    return conv1(conv1(img, axis=0), axis=1)


def _shift_replicate(img: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """内容平移 (dy,dx)（out[y,x]=img[y-dy,x-dx]），越界用边缘像素复制。"""
    h, w = img.shape
    if dy == 0 and dx == 0:
        return img.copy()
    pad_y, pad_x = max(abs(dy), 0), max(abs(dx), 0)
    padded = np.pad(img, ((pad_y, pad_y), (pad_x, pad_x)), mode="edge")
    y0, x0 = pad_y - dy, pad_x - dx
    return padded[y0:y0 + h, x0:x0 + w]


def _draw_ring(canvas: np.ndarray, yy: np.ndarray, xx: np.ndarray,
               cy: float, cx: float, ry: float, rx: float,
               value: float, width: float = 0.10) -> None:
    """在半高场坐标上画井筒同心椭圆轮廓（纵向半径按重建帧 2 倍行距补偿）。"""
    r = np.sqrt(((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2)
    band = np.exp(-((r - 1.0) / width) ** 2)
    canvas[:] = canvas * (1.0 - 0.85 * band) + value * (0.85 * band)


def _mottle(h_total: int, w: int, rng: np.random.Generator) -> np.ndarray:
    """沿移动方向拉长的低频井壁斑驳。"""
    low = rng.normal(0.0, 1.0, size=(max(2, h_total // 6), max(2, w // 8)))
    up = np.repeat(np.repeat(low, 6, axis=0), 8, axis=1)
    out = np.zeros((h_total, w), dtype=np.float64)
    out[:min(up.shape[0], h_total), :min(up.shape[1], w)] = \
        up[:h_total, :w]
    return _smooth_separable(out, taps=(1, 4, 6, 4, 1))


def _build_tall_base(kind: str, ht: int, h: int, w: int,
                     rng: np.random.Generator,
                     scratch_tall_row: int | None) -> np.ndarray:
    """渲染沿井筒方向延展的高场景画布（场行坐标 ht×w）。

    每个场是该画布上高度 h 的视口裁剪，随固定漂移序列沿井筒移动，
    因此长程运动不会把结构移出画布，且相邻场严格相差整数行平移。
    """
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    yyt, xxt = np.mgrid[0:ht, 0:w].astype(np.float64)
    base = np.full((ht, w), 104.0, dtype=np.float64)
    base += _mottle(ht, w, rng) * 15.0
    base += rng.normal(0.0, 2.6, size=(ht, w))

    cx = w * 0.5
    # 沿井筒纵深重复的同心轮廓（井圈/套管环）
    cy = 12.0
    while cy < ht + 24:
        _draw_ring(base, yyt, xxt, cy, cx, ry=19.0, rx=54.0, value=168.0, width=0.055)
        _draw_ring(base, yyt, xxt, cy, cx, ry=15.5, rx=44.0, value=52.0, width=0.075)
        _draw_ring(base, yyt, xxt, cy, cx, ry=10.5, rx=30.0, value=150.0, width=0.07)
        inner = np.sqrt(((yyt - cy) / 8.0) ** 2 + ((xxt - cx) / 22.0) ** 2)
        hole = np.clip((1.15 - inner) / 0.35, 0.0, 1.0)
        base = base * (1.0 - hole * 0.9) + 34.0 * (hole * 0.9)
        cy += 26.0

    # 水平结垢层理带（沿移动方向分布的多条横纹）
    for idx, row in enumerate(range(3, ht, 6)):
        if 0 <= row < ht:
            base[row, :] += 22.0 if idx % 3 else 30.0
            if row + 1 < ht:
                base[row + 1, :] -= 14.0
    for row in range(12, ht, 19):
        base[row:row + 2, :] += 12.0

    if kind == "flush":
        for row in range(6, ht, 11):
            base[row:row + 2, :] += 10.0

    if scratch_tall_row is not None:
        row = int(scratch_tall_row)
        # 标志性“横纹划痕/结垢脊”：亮芯 + 紧邻暗线，是运维争议的那一段横纹
        if 0 <= row < ht:
            base[row, :] = base[row, :] * 0.25 + 205.0 * 0.75
        if row + 1 < ht:
            base[row + 1, :] = base[row + 1, :] * 0.35 + 42.0 * 0.65
        if row - 1 >= 0:
            base[row - 1, :] += 14.0

    base = _smooth_separable(base, taps=(1.0, 2.0, 1.0))
    return np.clip(base, 0.0, 255.0)


def _make_streaks(count: int, h: int, w: int, rng: np.random.Generator,
                  fast: bool) -> list[dict[str, float]]:
    streaks = []
    for _ in range(count):
        speed = float(rng.integers(2, 6)) if fast else float(rng.integers(1, 3))
        streaks.append({
            "x": float(rng.integers(2, w - 2)),
            "y0": float(rng.uniform(-6, h + 6)),
            "length": float(rng.uniform(7, 18) if fast else rng.uniform(5, 12)),
            "width": float(rng.uniform(0.8, 2.2)),
            "speed": speed * (1.0 if rng.random() > 0.15 else -1.0),
            "amp": float(rng.uniform(45, 105) if fast else rng.uniform(25, 55)),
            "phase": float(rng.uniform(0, 2 * np.pi)),
        })
    return streaks


def _render_field(crop: np.ndarray, t: int,
                  streaks: list[dict[str, float]], h: int, w: int,
                  rng: np.random.Generator) -> np.ndarray:
    field = crop.astype(np.float64, copy=True)
    if streaks:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
        for st in streaks:
            yc = st["y0"] + st["speed"] * t
            yc = yc % (h + 2 * st["length"]) - st["length"]
            pulse = 0.75 + 0.25 * np.sin(0.9 * t + st["phase"])
            gy = np.exp(-((yy - yc) ** 2) / (2.0 * (st["length"] / 3.2) ** 2))
            gx = np.exp(-((xx - st["x"]) ** 2) / (2.0 * (st["width"] + 0.6) ** 2))
            field += st["amp"] * pulse * gy * gx
        field += rng.normal(0.0, 0.8, size=(h, w))
    return np.clip(np.rint(field), 0, 255).astype(np.uint8)


def _weave(even_slot: np.ndarray, odd_slot: np.ndarray) -> np.ndarray:
    """把两个 h×W 场交织成 H×W 帧：even_slot→0-based 偶数行，odd_slot→奇数行。"""
    n, h, w = even_slot.shape
    out = np.empty((n, 2 * h, w), dtype=np.uint8)
    out[:, 0::2, :] = even_slot
    out[:, 1::2, :] = odd_slot
    return out


def generate_clip(root: Path, cfg: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    frame_cfg = cfg["frame"]
    h, w = int(frame_cfg["height"]) // 2, int(frame_cfg["width"])
    n_frames = int(cfg.get("clip_frames", 24))
    seed = int(cfg["generation_seed"]) + int(spec["seed_offset"])
    rng = np.random.default_rng(seed)

    scratch_tall_row = spec.get("scratch_tall_row")
    streaks = _make_streaks(spec["streak_count"], h, w, rng, fast=(spec["kind"] == "flush"))

    pattern = spec["drift_pattern"]
    n_field = 2 * n_frames
    d_seq = np.array([pattern[t % len(pattern)] for t in range(n_field)], dtype=np.int64)
    cum_y = np.cumsum(np.concatenate([[0], d_seq[:-1]]))
    cum_x = np.zeros(n_field, dtype=np.int64)

    tall_h = h + int(cum_y.max()) + 8
    tall_base = _build_tall_base(spec["kind"], tall_h, h, w, rng, scratch_tall_row)
    field_stream = np.stack([
        _render_field(tall_base[int(cum_y[t]):int(cum_y[t]) + h, :],
                      t, streaks, h, w, rng)
        for t in range(n_field)
    ], axis=0)  # (2N,h,W)

    f_early = field_stream[0::2]   # F[2i]
    f_late = field_stream[1::2]    # F[2i+1]
    truth_order = spec["truth_order"]
    if truth_order == "odd_first":
        odd_slot, even_slot = f_early, f_late
    else:  # even_first：较早场落在偶行槽（I 的 1-based 偶数行）
        odd_slot, even_slot = f_late, f_early

    interlaced = _weave(odd_slot, even_slot)          # 规范存储布局 O@even, E@odd
    reference = _weave(f_early, f_late)               # 真值场序组装参照帧

    motion_gt = np.array([2.0 * abs(int(d_seq[2 * i])) for i in range(n_frames)],
                         dtype=np.float64)

    scratch_track = None
    if scratch_tall_row is not None:
        scratch_track = []
        for i in range(n_frames):
            view_row = int(scratch_tall_row) - int(cum_y[2 * i])  # 较早场 F[2i] 的视口行
            recon_row = 2 * view_row  # 真值参照中较早场放在偶数行位
            scratch_track.append(recon_row if 0 <= view_row < h else None)

    frames_dir = root / "data" / "frames"
    motion_dir = root / "data" / "motion_gt"
    frames_dir.mkdir(parents=True, exist_ok=True)
    motion_dir.mkdir(parents=True, exist_ok=True)
    cid = spec["clip_id"]
    inter_path = f"data/frames/{cid}_interlaced.npy"
    ref_path = f"data/frames/{cid}_reference.npy"
    fs_path = f"data/frames/{cid}_fieldstream.npy"
    motion_path = f"data/motion_gt/{cid}_motion.csv"
    np.save(root / inter_path, interlaced)
    np.save(root / ref_path, reference)
    np.save(root / fs_path, field_stream)
    write_csv(root / motion_path, [
        {"frame": i, "motion_gt_recon_px": f"{motion_gt[i]:.6f}",
         "global_dy_field_pair": int(d_seq[2 * i]),
         "field_interval_seconds": cfg["field_interval"]["seconds_per_field"]}
        for i in range(n_frames)
    ])

    return {
        "clip_id": cid,
        "title": spec["title"],
        "sample_role": spec["role"],
        "kind": spec["kind"],
        "n_frames": n_frames,
        "height": 2 * h,
        "width": w,
        "dtype": frame_cfg["dtype"],
        "interlaced_path": inter_path,
        "reference_path": ref_path,
        "fieldstream_path": fs_path,
        "motion_gt_path": motion_path,
        "truth_field_order": truth_order,
        "motion_gt": motion_gt.tolist(),
        "scratch_feature": (
            {"tall_scene_row": int(scratch_tall_row),
             "recon_row_track_0based": scratch_track,
             "recon_row_hint": [12, 88],
             "description": "标志性水平横纹/结垢脊位于高场景第 %d 场行，随井筒移动在重建帧中逐帧迁移；"
                            "注入段 frame 6-21 大致落在重建行 12-86 区间" % int(scratch_tall_row)}
            if scratch_tall_row is not None else None
        ),
        "inject_segment": spec.get("inject_segment"),
    }


def generate_all(root: Path | str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root)
    if cfg is None:
        from .common import load_config

        cfg = load_config(root)
    n_frames = int(cfg.get("clip_frames", 24))
    cfg = dict(cfg)
    cfg["clip_frames"] = n_frames

    clip_meta = [generate_clip(root, cfg, spec) for spec in CLIP_SPECS]

    manifest = {
        "schema": "geotherm-interlace-manifest/v1",
        "seed": int(cfg["generation_seed"]),
        "generator": "src/geotherm/synthetic.py",
        "frame": cfg["frame"],
        "field_interval": cfg["field_interval"],
        "marker_table": "data/markers.csv",
        "truth_file": "data/truth.json",
        "revision_file": cfg["data"]["revision"],
        "clips": clip_meta,
    }
    dump_json(manifest, root / "data" / "manifest.json")
    write_csv(root / "data" / "markers.csv", MARKER_ROWS)
    dump_json(REVISION, root / cfg["data"]["revision"])

    truth = {
        "schema": "geotherm-truth/v1",
        "seed": int(cfg["generation_seed"]),
        "frame_shape": [int(cfg["frame"]["height"]), int(cfg["frame"]["width"])],
        "clips": [],
    }
    for meta in clip_meta:
        injected = []
        for row in MARKER_ROWS:
            if row["clip_id"] == meta["clip_id"] and int(row["is_injected_wrong"]) == 1:
                injected.append({
                    "seg_id": row["seg_id"],
                    "frame_start": row["frame_start"],
                    "frame_end": row["frame_end"],
                    "round1_declared": row["declared_field_order"],
                    "truth_order": meta["truth_field_order"],
                    "revised_declared": REVISION["changes"][0]["revised_field_order"]
                    if meta["clip_id"] == REVISION["changes"][0]["clip_id"] else meta["truth_field_order"],
                })
        truth["clips"].append({
            "clip_id": meta["clip_id"],
            "title": meta["title"],
            "sample_role": meta["sample_role"],
            "truth_field_order": meta["truth_field_order"],
            "per_frame_order": [meta["truth_field_order"]] * meta["n_frames"],
            "motion_gt_recon_px": meta["motion_gt"],
            "reference_path": meta["reference_path"],
            "injected_segments": injected,
            "scratch_feature": meta["scratch_feature"],
        })
    dump_json(truth, root / cfg["data"]["truth"])
    return manifest


if __name__ == "__main__":  # pragma: no cover
    from .common import load_config

    generate_all(Path(__file__).resolve().parents[2], load_config())
    print("fixture generated")
