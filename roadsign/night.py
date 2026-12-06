"""夜间车灯照射下标志牌面逆反射亮度与最远可见距离估计。"""
from __future__ import annotations

import math

RECOGNITION_THRESHOLD = 10.0  # 辨识阈值（cd/m^2）
REQUIRED_DISTANCE = 120.0     # 夜间要求的最远可见距离（m）

GRADE_LABELS = (
    (250.0, "A"),
    (150.0, "B"),
    (90.0, "C"),
    (0.0, "D"),
)


def luminance(ra, intensity, distance, cos_inc):
    """牌面亮度 L = RA * I * cos(i) / d^2。"""
    d = max(distance, 1e-6)
    return ra * intensity * max(cos_inc, 0.0) / (d * d)


def max_visible_distance(ra, intensity, cos_inc, threshold=RECOGNITION_THRESHOLD):
    """满足辨识阈值的最远可见距离 d_max = sqrt(RA * I * cos / L_th)。"""
    c = max(cos_inc, 1e-6)
    return math.sqrt(ra * intensity * c / threshold)


def grade_of(d_max):
    for limit, label in GRADE_LABELS:
        if d_max >= limit:
            return label
    return "D"


def assess_night(signs, headlamp_intensity,
                 threshold=RECOGNITION_THRESHOLD,
                 required_distance=REQUIRED_DISTANCE):
    """逐标志夜间可见等级与低于阈值清单。"""
    results = []
    for sign in signs:
        cos_inc = max(sign["cos_incidence"], 0.0)
        d_max = max_visible_distance(sign["ra"], headlamp_intensity, cos_inc, threshold)
        lum_req = luminance(sign["ra"], headlamp_intensity, required_distance, cos_inc)
        results.append({
            "sign_id": sign["id"],
            "ra": sign["ra"],
            "cos_incidence": cos_inc,
            "luminance_at_required": lum_req,
            "max_visible_distance": d_max,
            "grade": grade_of(d_max),
            "below_threshold": d_max < required_distance,
            "threshold_item": "night_luminance_threshold",
            "threshold": threshold,
            "required_distance": required_distance,
        })
    return results
