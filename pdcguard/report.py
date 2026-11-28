"""治理与朴素直通基线的逐时刻对比报告（业务要求 6）。"""

from .model import PRIORITY_CLASSES


def _rate(num, den):
    return round(num / den, 6) if den else None


def _class_of(req_id):
    parts = req_id.split(":")
    return parts[2] if len(parts) >= 3 else "normal"


def _aggregate(records):
    """按时刻汇总到达/准入/拒绝/降级与优先业务保通量。"""
    per_tick = {}
    for rec in records:
        tick = rec["tick"]
        slot = per_tick.setdefault(tick, {
            "arrived": 0, "admitted": 0, "rejected": 0, "degraded": 0,
            "completed": 0, "failures": 0, "timeouts": 0,
            "priority_arrived": 0, "priority_admitted": 0, "priority_success": 0,
            "reduction": 0,
        })
        slot["arrived"] += len(rec["arrived"])
        slot["admitted"] += len(rec["admitted"])
        slot["rejected"] += len(rec["rejected"])
        slot["degraded"] += len(rec["degraded"])
        slot["completed"] += rec["completed"]
        slot["failures"] += rec["failures"]
        slot["timeouts"] += rec["timeouts"]
        for cls in PRIORITY_CLASSES:
            slot["priority_arrived"] += rec["arrived_by_class"].get(cls, 0)
            slot["priority_success"] += rec["success_by_class"].get(cls, 0)
        slot["priority_admitted"] += sum(
            1 for req_id in rec["admitted"] if _class_of(req_id) in PRIORITY_CLASSES)
        slot["reduction"] += sum(rec.get("reduction", {}).values())
    return per_tick


def build_report(gov_records, base_records, gov_metrics, base_metrics, chain):
    gov_ticks = _aggregate(gov_records)
    base_ticks = _aggregate(base_records)
    ticks = sorted(set(gov_ticks) | set(base_ticks))

    per_tick = []
    for tick in ticks:
        gov = gov_ticks.get(tick, {})
        base = base_ticks.get(tick, {})
        per_tick.append({
            "tick": tick,
            "governed": {
                "protection_rate": _rate(gov.get("priority_admitted", 0),
                                         gov.get("priority_arrived", 0)),
                "priority_success_rate": _rate(gov.get("priority_success", 0),
                                               gov.get("priority_arrived", 0)),
                "rejection_rate": _rate(gov.get("rejected", 0), gov.get("arrived", 0)),
                "degraded": gov.get("degraded", 0),
                "reduction": gov.get("reduction", 0),
            },
            "baseline": {
                "protection_rate": _rate(base.get("priority_admitted", 0),
                                         base.get("priority_arrived", 0)),
                "priority_success_rate": _rate(base.get("priority_success", 0),
                                               base.get("priority_arrived", 0)),
                "rejection_rate": _rate(base.get("rejected", 0), base.get("arrived", 0)),
            },
        })

    def totals(metrics, with_degrade):
        arrived = sum(node["arrived"] for node in metrics["nodes"].values())
        admitted = sum(node["admitted"] for node in metrics["nodes"].values())
        completed = sum(node["completed"] for node in metrics["nodes"].values())
        out = {
            "arrived": arrived,
            "admitted": admitted,
            "completed": completed,
            "throughput_per_node": {nid: metrics["nodes"][nid]["completed"]
                                    for nid in chain["topo"]},
            "rejection_rate": _rate(arrived - admitted, arrived),
            "priority_protection_rate": _rate(metrics["priority"]["admitted"],
                                              metrics["priority"]["arrived"]),
            "priority_success_rate": _rate(metrics["priority"]["success"],
                                           metrics["priority"]["arrived"]),
        }
        if with_degrade:
            degraded = sum(node["degraded"] for node in metrics["nodes"].values())
            out["degraded"] = degraded
            out["degrade_reduction_per_node"] = dict(metrics["reduction"])
            out["degrade_reduction_total"] = sum(metrics["reduction"].values())
        return out

    return {
        "ticks": [rec["tick"] for rec in per_tick],
        "per_tick": per_tick,
        "governed": totals(gov_metrics, True),
        "baseline": totals(base_metrics, False),
    }


def render_markdown(report):
    lines = []
    lines.append("# 治理 vs 朴素直通基线 对比报告")
    lines.append("")
    lines.append("## 总量账目")
    lines.append("")
    lines.append("| 指标 | 治理 | 基线 |")
    lines.append("| --- | --- | --- |")
    gov, base = report["governed"], report["baseline"]
    rows = [
        ("关口/费控保通率(准入)", gov["priority_protection_rate"], base["priority_protection_rate"]),
        ("关口/费控成功率", gov["priority_success_rate"], base["priority_success_rate"]),
        ("整体拒绝率", gov["rejection_rate"], base["rejection_rate"]),
        ("总到达", gov["arrived"], base["arrived"]),
        ("总完成", gov["completed"], base["completed"]),
    ]
    for name, g, b in rows:
        lines.append("| {} | {} | {} |".format(name, g, b))
    lines.append("| 降级请求数 | {} | - |".format(gov.get("degraded", 0)))
    lines.append("| 降级削减下游负载 | {} | - |".format(gov.get("degrade_reduction_total", 0)))
    lines.append("")
    lines.append("## 各环节吞吐量")
    lines.append("")
    lines.append("| 环节 | 治理 | 基线 |")
    lines.append("| --- | --- | --- |")
    for nid in report["governed"]["throughput_per_node"]:
        lines.append("| {} | {} | {} |".format(
            nid,
            report["governed"]["throughput_per_node"][nid],
            report["baseline"]["throughput_per_node"].get(nid, 0)))
    lines.append("")
    lines.append("## 降级对下游负载削减量")
    lines.append("")
    for nid, value in sorted(report["governed"].get("degrade_reduction_per_node", {}).items()):
        lines.append("- {}: {}".format(nid, value))
    lines.append("")
    lines.append("## 逐时刻对比")
    lines.append("")
    lines.append("| 时刻 | 治理保通率 | 基线成功率 | 治理拒绝率 | 降级数 | 削减量 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for rec in report["per_tick"]:
        lines.append("| {} | {} | {} | {} | {} | {} |".format(
            rec["tick"],
            rec["governed"]["protection_rate"],
            rec["baseline"]["priority_success_rate"],
            rec["governed"]["rejection_rate"],
            rec["governed"]["degraded"],
            rec["governed"]["reduction"]))
    lines.append("")
    return "\n".join(lines)
