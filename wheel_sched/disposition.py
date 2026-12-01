"""缺陷处置建议与优先复核清单。

处置动作三档（对已入方案轮对）：
- 立即更换：安全关键裂纹类且等级>=3，或严重等级 4，或轮廓指标触达运用限度；
- 限速跟踪：严重等级>=3、风险分超过阈值或等待过长；
- 下次窗口复查：其余低风险轮对。
对因数据异常隔离或资源不可行而未入方案的轮对，给出兜底处置与原因。

优先复核清单按 risk_score = wait_min * priority_weight 降序，
该乘积与方案目标等待分量中的单轮贡献完全一致，可逐项反推核对。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .model import PlanRow, ResourceModel, WheelJob, risk_score
from .timeutil import iso_at


ACTION_REPLACE = "立即更换"
ACTION_SPEED_LIMIT = "限速跟踪"
ACTION_REVIEW_NEXT = "下次窗口复查"
ACTION_DATA_HOLD = "待数据核实"
ACTION_RESOURCE_FALLBACK = "立即更换（窗口无资源兜底）"


@dataclass
class Disposition:
    wheel_id: str
    action: str
    reason: str
    risk_score: Optional[float]
    wait_min: Optional[int]

    def to_dict(self) -> dict:
        return {
            "wheel_id": self.wheel_id,
            "action": self.action,
            "reason": self.reason,
            "risk_score": self.risk_score,
            "wait_min": self.wait_min,
        }


def decide_for_scheduled(
    job: WheelJob, row: PlanRow, res: ResourceModel
) -> Disposition:
    risk = risk_score(job, row.wait_min)
    profile_critical = bool(job.profile_alert and _profile_at_limit(job))
    reasons: list[str] = []

    # 第一档：安全关键裂纹 + 高等级，或危急等级，或轮廓触限且高等级 -> 立即更换。
    if job.primary_type in res.safety_types and job.severity >= 3:
        return Disposition(
            job.wheel_id,
            ACTION_REPLACE,
            f"安全关键类型 {job.primary_type} 严重等级 {job.severity} 达高风险，建议立即更换轮对",
            risk,
            row.wait_min,
        )
    if job.severity >= 4:
        return Disposition(
            job.wheel_id,
            ACTION_REPLACE,
            f"严重程度等级 {job.severity}（危急），建议立即更换",
            risk,
            row.wait_min,
        )
    if profile_critical and job.severity >= 3:
        return Disposition(
            job.wheel_id,
            ACTION_REPLACE,
            f"轮廓测量超过运用限度且严重等级 {job.severity}，建议立即更换",
            risk,
            row.wait_min,
        )

    # 第二档：存在任一升级因素 -> 限速跟踪（修复前限速、加密探测）。
    escalate = False
    if job.severity >= 3:
        escalate = True
        reasons.append(f"严重等级 {job.severity}")
    if profile_critical:
        escalate = True
        reasons.append("轮廓指标达到/超过运用限度")
    if risk >= res.risk_speed_limit:
        escalate = True
        reasons.append(f"风险分 {risk:.2f} >= 阈值 {res.risk_speed_limit}")
    if row.wait_min >= res.long_wait_min:
        escalate = True
        reasons.append(f"计划等待 {row.wait_min} 分钟 >= {res.long_wait_min}")
    if job.confidence == "low" and job.severity >= 2:
        reasons.append("演化倾向低置信度（自身历史不足两条）")
        escalate = True

    if escalate:
        return Disposition(
            job.wheel_id,
            ACTION_SPEED_LIMIT,
            "；".join(reasons) + "，处置为限速跟踪并加密探测",
            risk,
            row.wait_min,
        )
    return Disposition(
        job.wheel_id,
        ACTION_REVIEW_NEXT,
        f"严重等级 {job.severity}、风险分 {risk:.2f}、等待 {row.wait_min} 分钟均在低位，安排下次窗口复查",
        risk,
        row.wait_min,
    )


def _profile_at_limit(job: WheelJob) -> bool:
    p = job.profile or {}
    if p.get("rim_thickness_mm") is not None and p.get("limit_rim_thickness_mm") is not None:
        if float(p["rim_thickness_mm"]) <= float(p["limit_rim_thickness_mm"]):
            return True
    if p.get("tread_wear_mm") is not None and p.get("limit_tread_wear_mm") is not None:
        if float(p["tread_wear_mm"]) >= float(p["limit_tread_wear_mm"]):
            return True
    if p.get("diameter_diff_mm") is not None and p.get("limit_diameter_diff_mm") is not None:
        if float(p["diameter_diff_mm"]) >= float(p["limit_diameter_diff_mm"]):
            return True
    if p.get("flat_depth_mm") is not None and p.get("limit_flat_depth_mm") is not None:
        if float(p["flat_depth_mm"]) >= float(p["limit_flat_depth_mm"]):
            return True
    return False


def decide_for_excluded(
    wheel_id: str,
    status: str,
    severity: Optional[int],
    reason: str,
) -> Disposition:
    if status == "quarantined":
        return Disposition(
            wheel_id,
            ACTION_DATA_HOLD,
            f"异常记录已隔离：{reason}；补全/核实数据后再定级处置",
            None,
            None,
        )
    if severity is not None and severity >= 3:
        return Disposition(
            wheel_id,
            ACTION_RESOURCE_FALLBACK,
            f"缺陷严重等级 {severity} 但窗口内无可行资源：{reason}；按安全兜底立即更换并协调外协",
            None,
            None,
        )
    return Disposition(
        wheel_id,
        ACTION_REVIEW_NEXT,
        f"窗口内资源不可行：{reason}；建议调整资源后纳入下一窗口复查",
        None,
        None,
    )


def build_review_list(
    jobs: dict[str, WheelJob],
    rows: list[PlanRow],
    res: ResourceModel,
) -> list[dict]:
    """生成按风险分降序的优先复核清单（含可反推核对的全部因子）。"""
    entries: list[dict] = []
    for row in rows:
        job = jobs[row.wheel_id]
        risk = risk_score(job, row.wait_min)
        entries.append(
            {
                "rank": 0,
                "wheel_id": row.wheel_id,
                "primary_type": job.primary_type,
                "severity": job.severity,
                "wait_min": row.wait_min,
                "severity_coef": job.severity_coef,
                "evolution_rate": job.evolution_rate,
                "evolution_weight": job.evolution_weight,
                "confidence": job.confidence,
                "priority_weight": job.priority_weight,
                "risk_score": risk,
                "risk_check": round(row.wait_min * job.priority_weight, 4),
                "station_id": row.station_id,
                "start_iso": None,
            }
        )
    entries.sort(key=lambda item: (-item["risk_score"], item["wheel_id"]))
    for rank, entry in enumerate(entries, start=1):
        entry["rank"] = rank
        entry["priority_review"] = rank <= res.review_top_n
        row = next(r for r in rows if r.wheel_id == entry["wheel_id"])
        entry["start_iso"] = iso_at(res.window_start, row.start_min)
    return entries
