"""逐帧核验结果的整体趋势摘要与最差帧定位。"""

import numpy as np


def build_trend(frame_reports: list[dict]) -> dict:
    """
    汇总星空背景清晰度、航天器边缘锐度、光晕亮度适宜性随帧序变化，
    并给出各维度最差帧索引与不达标帧清单。
    """
    frames = [r["frame"] for r in frame_reports]
    bg_clarity = [r["input_sharpness"]["background"] for r in frame_reports]
    edge_sharp = [
        r["verification"]["checks"]["edge_sharpness_ratio"]["value"]
        for r in frame_reports
    ]
    halo_mae = [
        r["verification"]["checks"]["halo_mean_abs_error"]["value"]
        for r in frame_reports
    ]
    halo_bad = [
        r["verification"]["checks"]["halo_bad_area_ratio"]["value"]
        for r in frame_reports
    ]
    passed = [bool(r["verification"]["passed"]) for r in frame_reports]

    def worst_min(series):
        idx = int(np.argmin(series))
        return {"frame": frames[idx], "value": float(series[idx])}

    def worst_max(series):
        idx = int(np.argmax(series))
        return {"frame": frames[idx], "value": float(series[idx])}

    failed_frames = [
        {"frame": frames[i], "reasons": frame_reports[i]["verification"]
         ["fail_reasons"]}
        for i, ok in enumerate(passed) if not ok
    ]
    return {
        "n_frames": len(frames),
        "series": {
            "frame_index": frames,
            "background_sharpness": [float(v) for v in bg_clarity],
            "edge_sharpness_ratio": [float(v) for v in edge_sharp],
            "halo_mean_abs_error": [float(v) for v in halo_mae],
            "halo_bad_area_ratio": [float(v) for v in halo_bad],
            "passed": passed,
        },
        "worst_frames": {
            "background_sharpness": worst_min(bg_clarity),
            "edge_sharpness_ratio": worst_min(edge_sharp),
            "halo_brightness": worst_max(halo_mae),
            "halo_bad_area": worst_max(halo_bad),
        },
        "failed_frames": failed_frames,
        "n_failed": len(failed_frames),
        "pass_rate": float(sum(passed) / max(len(passed), 1)),
    }
