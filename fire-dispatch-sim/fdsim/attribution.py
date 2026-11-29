"""瓶颈段归因：超标警情总时长区间与劣化区间的重叠加权排序。

权重 = 重叠时长 x 劣化程度（阈值 - 区间最低健康值）。
主因段必须为健康采样中实际存在劣化区间的段；无重叠劣化时主因为空。
"""

from .health import overlap_seconds
from .loader import SEGMENTS


def attribute_incident(record, flow, topology, health_report):
    threshold = health_report["threshold"]
    t0 = flow["times"]["t_receive"]
    t1 = flow["times"]["t_feedback_est"]
    ranking = []
    for seg in SEGMENTS:
        weight = 0
        overlaps = []
        for link in topology["segments"][seg]["links"]:
            for interval in health_report["links"][link]["degraded_intervals"]:
                ov = overlap_seconds(t0, t1, interval["start"], interval["end"])
                if ov <= 0:
                    continue
                degree = threshold - interval["min_health"]
                weight += ov * degree
                overlaps.append(
                    {
                        "link": link,
                        "interval": [interval["start"], interval["end"]],
                        "overlap_seconds": ov,
                        "degradation_degree": degree,
                    }
                )
        ranking.append({"segment": seg, "weight": weight, "overlaps": overlaps})
    # 权重降序；并列时距受理台更近（SEGMENTS 顺序）的段在前
    ranking.sort(key=lambda item: -item["weight"])
    primary = ranking[0]["segment"] if ranking and ranking[0]["weight"] > 0 else None
    return {
        "incident_id": record["incident_id"],
        "interval": [t0, t1],
        "primary_segment": primary,
        "ranking": ranking,
    }


def attribute_overtime(records, valid_flows, topology, health_report):
    result = []
    for rec in records:
        if rec["status"] != "overtime":
            continue
        result.append(
            attribute_incident(rec, valid_flows[rec["incident_id"]], topology, health_report)
        )
    return result


def worst_degraded_segment(topology, health_report):
    """劣化区间总时长最长的分段（分流动作的候选段）；无劣化返回 None。"""
    best = None
    for seg in SEGMENTS:
        total = 0
        count = 0
        for link in topology["segments"][seg]["links"]:
            for interval in health_report["links"][link]["degraded_intervals"]:
                total += interval["end"] - interval["start"]
                count += 1
        if total > 0 and (best is None or total > best[1]):
            best = (seg, total, count)
    if best is None:
        return None
    return {"segment": best[0], "degraded_seconds": best[1], "interval_count": best[2]}
