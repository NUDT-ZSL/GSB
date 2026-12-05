"""命令行入口：运行完整管线并把帧、诊断视图与核对报告落盘。

用法：
    python -m infrared_trail.demo
输出目录：infrared_trail/outputs/
"""

import json
import os

import numpy as np

from .config import CONFIG
from .pipeline import acceptance_report


def _to_jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return obj


def main():
    out_dir = os.path.join(os.path.dirname(__file__), "outputs")
    os.makedirs(out_dir, exist_ok=True)
    report = acceptance_report(CONFIG)
    base = report.pop("base")

    # 落盘观测帧、恢复帧、诊断视图
    for f in range(CONFIG.n_frames):
        obs = base["sample"].observed[f]
        res = base["restored"][f]
        sharp = base["sample"].sharp[f]
        stacked = np.concatenate([obs, res, sharp], axis=1).astype(np.uint8)
        from PIL import Image
        Image.fromarray(stacked).save(
            os.path.join(out_dir, f"frame_{f:02d}_obs_restored_sharp.png"))
        base["diag_images"][f].save(
            os.path.join(out_dir, f"diagnostic_{f:02d}.png"))

    # 去卷积迭代/终止/残差与清晰度清单
    deconv_log = {}
    for f, metas in base["metas"].items():
        deconv_log[f] = [
            {"iterations": m.iterations, "stop_reason": m.stop_reason,
             "residual_energy": m.residual_energy,
             "lambda_reg": m.lambda_reg,
             "noise_level": m.noise_level} for m in metas]
    # 逐帧剪影质心与位移向量（NCC 位移，退化时回退质心差）
    displacement_log = {}
    for f, segs in enumerate(base["segments"]):
        displacement_log[f] = [
            {"centroid": [float(seg.centroid[0]), float(seg.centroid[1])],
             "displacement": [float(seg.ncc_shift[0]),
                              float(seg.ncc_shift[1])],
             "area": int(seg.area), "merged": bool(seg.merged)}
            for seg in segs]
    # 逐轨迹逐帧位置、速度与 PSF 方向/长度
    track_log = {}
    for t in base["tracks"]:
        psf_map = base["psf"][t.track_id]
        track_log[t.track_id] = {
            "total_frames": len(t.positions),
            "positions": {str(f): [float(p) for p in t.positions[f]]
                          for f in sorted(t.positions)},
            "psf": {str(f): {
                "angle_deg": float(np.degrees(psf_map[f]["angle"])),
                "length_px": float(psf_map[f]["length"])}
                for f in sorted(psf_map)}}
    residual_regions = {}
    for f, blocks in base["quality"].items():
        residual_regions[f] = [
            {"bbox": b.bbox, "sharpness": b.sharpness,
             "gradient_energy": b.gradient_energy, "cause": b.cause}
            for b in blocks if b.cause in ("kernel_bias",
                                           "noise_amplification")]

    payload = _to_jsonable({
        "config": CONFIG.__dict__,
        "centroid": report["centroid"],
        "tracks": report["tracks"],
        "psf": report["psf"],
        "ssim": report["ssim"],
        "deterministic": report["deterministic"],
        "crossing": report["crossing"],
        "recompute": report["recompute"],
        "diagnostics_pass": report["diagnostics_pass"],
        "displacements": displacement_log,
        "track_positions": track_log,
        "deconv_log": deconv_log,
        "residual_regions": residual_regions})
    with open(os.path.join(out_dir, "report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)

    print("=== 夜间红外拖影分析验收报告 ===")
    c = report["centroid"]
    print(f"质心: 平均偏差 {c['mean_err']:.3f}px, 最大 {c['max_err']:.3f}px,"
          f" 超容差 {len(c['violations'])} 处")
    for t in report["tracks"]:
        print(f"轨迹 est{t['est_id']}->真值{t['truth_id']}({t['name']}): "
              f"{t['n_frames']}帧, 均误 {t['mean_err']:.3f}, "
              f"叠压帧 {t['merged_frames']}")
    for p in report["psf"]:
        print(f"PSF {p['name']}: 方向均误 {p['mean_angle_err']:.2f}°, "
              f"长度均误 {p['mean_len_err']:.2f}px, "
              f"超限 {len(p['violations'])} 处")
    print(f"SSIM: 恢复 {report['ssim']['restored']:.4f} vs "
          f"未处理 {report['ssim']['observed']:.4f} -> "
          f"提升={report['ssim']['improved']}")
    print(f"确定性逐字节一致: {report['deterministic']['byte_identical']}; "
          f"交叉判两条轨迹: {report['crossing']['ok']}")
    rc = report["recompute"]
    print(f"局部重算: 受影响帧 {rc['affected_frames']}, "
          f"恢复帧像素差 {rc['restored_pixel_diff']}, "
          f"未受影响帧差异 {rc['untouched_frame_diff']}, "
          f"一致={rc['pixel_consistent']}, 差异环节 {rc['differing_stages']}")
    print(f"诊断视图自检全部通过: {report['diagnostics_pass']}")
    print(f"报告与图像已写入: {out_dir}")


if __name__ == "__main__":
    main()

