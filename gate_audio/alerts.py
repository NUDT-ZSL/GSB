"""联动告警建议与水位记录关联标注。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .classify import ClassifiedEvent, LogRecord, _nearest
from .generator import EVENT_KNOCK

ALERT_CONFIDENCE = 0.8
LEVEL_PROXIMITY_S = 10.0


@dataclass
class Alert:
    event: ClassifiedEvent
    level: str
    action: str
    reason: str
    near_water_level_change: bool = False
    level_record_time: float | None = None


def build_alerts(classified: list, level_log: list,
                 confidence_threshold: float = ALERT_CONFIDENCE) -> list:
    alerts = []
    for ce in classified:
        mid_t = (ce.refined.start_s + ce.refined.end_s) / 2.0
        rec, dt = _nearest(level_log, mid_t)
        near_level = rec is not None and dt <= LEVEL_PROXIMITY_S
        if near_level:
            ce.review_priority = True
            ce.evidence.append(
                f"与水位突变记录接近: level @ {rec.time_s:.3f}s, 间隔 {dt:.2f}s，建议优先复核")
        if ce.type != EVENT_KNOCK or ce.confidence < confidence_threshold:
            continue
        crest = ce.acoustic_scores.get("_crest_db", 0.0)
        if crest >= 20.0:
            level, action = "一级", "立即停机检查闸室结构与启闭机固定件，通知检修班组到场"
        elif crest >= 12.0:
            level, action = "二级", "安排当班人员现场巡查敲击部位，复核对应当前水位曲线"
        else:
            level, action = "三级", "记录归档，纳入下一班次重点监听范围"
        reason = (f"高置信度异常敲击（置信度 {ce.confidence:.2f}，"
                  f"峰值超噪声底 {crest:.1f}dB）")
        alerts.append(Alert(
            event=ce, level=level, action=action, reason=reason,
            near_water_level_change=near_level,
            level_record_time=rec.time_s if near_level else None))
    return alerts
