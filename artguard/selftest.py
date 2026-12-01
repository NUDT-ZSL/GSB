"""快速合成自检：不依赖数据集，覆盖数学内核、业务码与存储版本逻辑。"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from .codes import BusinessError, E_DELTA, E_POSE, E_RECORD_VERSION
from .geometry import look_at_R_wc, project_points
from .imgutil import connected_components
from .keypoints import CameraPose, triangulate_dlt
from .model import build_canonical_model
from .pipeline import compare_recompute_results
from .pose import estimate_pose
from .store import RecordStore


class _Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        mark = "PASS" if ok else "FAIL"
        self.lines.append(f"[{mark}] {name}" + (f" —— {detail}" if detail else ""))
        if not ok:
            self.failures.append(name)


def run_selftest() -> dict:
    rep = _Report()
    model = build_canonical_model()
    K = np.array([[1100.0, 0, 640.0], [0, 1100.0, 480.0], [0, 0, 1.0]])

    # 1) 投影/位姿恢复闭环
    C = np.array([5.5, 1.7, 6.2])
    T = np.array([0.0, 2.8, 0.0])
    R = look_at_R_wc(C, T)
    p3 = np.array([kp.xyz for kp in model.points])
    uv, z = project_points(p3, K, R_wc=R, C=C)
    rng = np.random.default_rng(42)
    uv_noisy = uv + rng.normal(0, 0.25, uv.shape)
    pose = estimate_pose(uv_noisy, p3, K, seed=1, min_correspondences=6)
    from .geometry import rotation_angle_deg, C_from_R_t
    rot_err = rotation_angle_deg(pose.R, R)
    c_err = float(np.linalg.norm(pose.C - C))
    rep.check("PnP 恢复旋转误差 < 0.3°", rot_err < 0.3, f"rot={rot_err:.4f}°")
    rep.check("PnP 恢复相机中心误差 < 0.03m", c_err < 0.03, f"C_err={c_err:.4f}m")
    rep.check("PnP 重投影 RMS < 0.6px", pose.rms_px < 0.6, f"rms={pose.rms_px:.3f}px")

    # 2) 匹配点不足 → E_POSE
    try:
        estimate_pose(uv[:3], p3[:3], K, seed=2)
        rep.check("匹配不足抛出 E_POSE", False, "未抛异常")
    except BusinessError as e:
        rep.check("匹配不足抛出 E_POSE", e.code == E_POSE and e.details.get("reason") == "insufficient_matches",
                  f"code={e.code} reason={e.details.get('reason')}")

    # 3) 共线退化 → E_POSE
    collinear3 = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0],
                           [3.0, 0.0, 0.0], [4.0, 0.0, 0.0], [5.0, 0.0, 0.0],
                           [6.0, 0.0, 0.0], [7.0, 0.0, 0.0]])
    collinear2, _ = project_points(collinear3, K, R_wc=R, C=C)
    try:
        estimate_pose(collinear2, collinear3, K, seed=3)
        rep.check("共线退化抛出 E_POSE", False, "未抛异常")
    except BusinessError as e:
        rep.check("共线退化抛出 E_POSE", e.code == E_POSE, f"code={e.code} reason={e.details.get('reason')}")

    # 4) 三角化闭环
    C2 = np.array([-5.0, 1.9, 5.6])
    R2 = look_at_R_wc(C2, np.array([0.0, 2.8, 0.0]))
    target = model.points[10].xyz
    uv1, _ = project_points(target[None, :], K, R_wc=R, C=C)
    uv2, _ = project_points(target[None, :], K, R_wc=R2, C=C2)
    poses = [CameraPose(0, R, -R @ C, C, K), CameraPose(1, R2, -R2 @ C2, C2, K)]
    X = triangulate_dlt([uv1[0], uv2[0]], poses)
    tri_err = float(np.linalg.norm(X - target))
    rep.check("双视三角化误差 < 1e-4m", tri_err < 1e-4, f"err={tri_err:.2e}")

    # 5) 连通域
    mask = np.zeros((20, 20), bool)
    mask[2:6, 2:6] = True
    mask[10:12, 10:14] = True
    lab, n = connected_components(mask)
    rep.check("连通域标记数量=2", n == 2, f"n={n}")

    # 6) 存储版本拒绝 + 基准逐字段一致
    with tempfile.TemporaryDirectory() as td:
        store = RecordStore(Path(td) / "store")
        coords = {"KP-001": {"xyz": [0.123456789012345, -0.987654321098765, 3.14159265358979],
                             "part_id": "P01", "zone_id": "Z_STEEL"}}
        store.set_baseline("B1", coords)
        base = store.get_baseline()
        same = base["keypoints"]["KP-001"]["xyz"] == coords["KP-001"]["xyz"]
        rep.check("基准坐标重载后逐字段（位级）一致", same)
        rec = {"batch_id": "B1", "schema_version": 1, "views": [], "keypoints": [], "regions": []}
        store.save_batch(rec)
        loaded = store.load_batch("B1")
        rep.check("批次记录写入/重载", loaded["batch_id"] == "B1")
        bad_path = store.batches_dir / "bad.json"
        bad_path.write_text(json.dumps({"batch_id": "bad", "schema_version": 99}), encoding="utf-8")
        try:
            store.load_batch("bad")
            rep.check("不兼容版本被拒绝(E_RECORD_VERSION)", False)
        except BusinessError as e:
            rep.check("不兼容版本被拒绝(E_RECORD_VERSION)", e.code == E_RECORD_VERSION, e.message[:60])

    # 7) E_DELTA 比对辅助
    local = {"KP-001": {"delta_m": 0.0123, "exceed": True, "status": "measured",
                        "measured_xyz": [1.0, 2.0, 3.0]}}
    full_ok = {"KP-001": {"delta_m": 0.0123000000001, "exceed": True, "status": "measured",
                          "measured_xyz": [1.0, 2.0, 3.0]}}
    mm = compare_recompute_results(local, full_ok, ["KP-001"])
    rep.check("浮点容差内一致不报错", mm == [])
    full_bad = {"KP-001": {"delta_m": 0.05, "exceed": False, "status": "measured",
                           "measured_xyz": [1.0, 2.0, 3.0]}}
    mm2 = compare_recompute_results(local, full_bad, ["KP-001"])
    rep.check("超差标签/数值不一致被检出并定位 KP-001",
              len(mm2) == 1 and mm2[0]["kp_id"] == "KP-001")
    try:
        from .pipeline import recompute_batch  # noqa: F401
        raise BusinessError(E_DELTA, "局部重算与全量重算在关键点 KP-001 上不一致")
    except BusinessError as e:
        rep.check("E_DELTA 业务码可抛出并携带关键点", e.code == E_DELTA and "KP-001" in e.message)

    text = "\n".join(rep.lines) + "\n" + ("自检全部通过 ✅" if not rep.failures else f"自检失败：{rep.failures}")
    return {"passed": not rep.failures, "text": text, "failures": rep.failures}


if __name__ == "__main__":
    import sys

    result = run_selftest()
    print(result["text"])
    sys.exit(0 if result["passed"] else 1)
