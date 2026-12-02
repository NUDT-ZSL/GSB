"""拼装完成判定：仅依据服务端权威状态与目标容忍闭区间。

判定基准取该学员**最新一张权威快照**（确认时刻最大者）的关节角度；
预测轨迹的中间抖动、空洞等待/补齐都不参与判定。逐关节检查角度是否落在
``[target-tol, target+tol]`` 闭区间内，端点包含；按关卡关节顺序给出
首个未达标关节及其角度与区间边界的差值证据。
"""

from __future__ import annotations

from typing import Any

from .geometry import angle_interval_side, tolerance_bounds


def latest_authoritative_snapshot(
    auth_snapshots: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not auth_snapshots:
        return None
    return sorted(
        auth_snapshots,
        key=lambda snap: (int(snap["tick"]), str(snap["id"])),
    )[-1]


def judge_completion(
    level: dict[str, Any], auth_snapshots: list[dict[str, Any]]
) -> dict[str, Any]:
    """返回固定字段顺序的完成判定与逐关节角度证据。"""
    latest = latest_authoritative_snapshot(auth_snapshots)
    joint_evidence: list[dict[str, Any]] = []
    first_failing: dict[str, Any] | None = None

    if latest is None:
        return {
            "completed": False,
            "basis": {"source": "authoritative_snapshot", "snapshot_id": None, "tick": None, "angles": {}},
            "joint_evidence": [],
            "first_failing_joint": None,
            "authoritative_only": True,
            "advisory": "缺少该学员的服务端权威快照，无法依据权威状态判定拼装完成",
        }

    basis_angles = {
        joint["id"]: float(latest["angles"][joint["id"]])
        for joint in level["joints"]
    }

    for joint in level["joints"]:
        joint_id = joint["id"]
        angle = basis_angles[joint_id]
        lower, upper = tolerance_bounds(joint["target_deg"], joint["tol_deg"])
        side, boundary_delta, outside_distance = angle_interval_side(
            angle, lower, upper
        )
        evidence = {
            "joint_id": joint_id,
            "joint_name": joint["name"],
            "target_deg": float(joint["target_deg"]),
            "tol_deg": float(joint["tol_deg"]),
            "lower_deg": round(lower, 12),
            "upper_deg": round(upper, 12),
            "angle_deg": round(angle, 12),
            "inside": side == "inside",
            "side": side,
            "boundary_delta_deg": round(boundary_delta, 12),
            "outside_distance_deg": round(outside_distance, 12),
        }
        joint_evidence.append(evidence)
        if side != "inside" and first_failing is None:
            first_failing = {
                "joint_id": joint_id,
                "joint_name": joint["name"],
                "angle_deg": round(angle, 12),
                "lower_deg": round(lower, 12),
                "upper_deg": round(upper, 12),
                "side": side,
                "boundary_delta_deg": round(boundary_delta, 12),
                "outside_distance_deg": round(outside_distance, 12),
            }

    completed = first_failing is None
    advisory = None
    if not completed:
        advisory = (
            f"首个未达标关节为 {first_failing['joint_id']}："
            f"角度 {first_failing['angle_deg']} 相对容忍区间边界的差值为 "
            f"{first_failing['boundary_delta_deg']} 度（判定仅基于权威快照 "
            f"{latest['id']} @ tick {latest['tick']}）"
        )

    return {
        "completed": completed,
        "basis": {
            "source": "authoritative_snapshot",
            "snapshot_id": str(latest["id"]),
            "tick": int(latest["tick"]),
            "angles": basis_angles,
        },
        "joint_evidence": joint_evidence,
        "first_failing_joint": first_failing,
        "authoritative_only": True,
        "advisory": advisory,
    }
