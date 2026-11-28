"""固定整数种子的确定性样本与解析真值生成器。

样本覆盖四类必需情形：
1. 采样缺口（每节点固定缺失时刻）；
2. 孤儿阶段与跨作业父引用、负时长事件；
3. 同阶段标识多作业时间重叠（争用）；
4. 单作业长尾阶段。

同一组参数（含种子）多次生成结果完全一致。
"""

from __future__ import annotations

from .alignment import align_node
from .common import RESOURCE_TYPES, AlignParams, DeterministicRng, byte_key


DEFAULT_SEED = 20261129
DEFAULT_WINDOW_WIDTH = 10
DEFAULT_DOWNSAMPLE_STEP = 1
DEFAULT_WEIGHT_A = 6
DEFAULT_WEIGHT_B = 4
DEFAULT_CONTENTION_THRESHOLD = 1


# 固定布局：(job_id, stage_id, parent_stage_id, node_id, start, end)
def _stage_layout() -> list[tuple]:
    return [
        # g-a 课题组：j1 在 n0 上的嵌套调用，root 与 j2 同阶段重叠
        ("j1", "root", None, "n0", 0, 40),
        ("j1", "load", "root", "n0", 2, 12),
        ("j1", "compute", "root", "n0", 12, 30),
        ("j1", "store", "root", "n0", 30, 38),
        # g-b 课题组：j2 与 j1 在 n0 同阶段 root 重叠（争用）
        ("j2", "root", None, "n0", 20, 60),
        ("j2", "load", "root", "n0", 22, 32),
        ("j2", "compute", "root", "n0", 32, 50),
        # g-a：j3 在 n1 上与 j4 同阶段 root 重叠（争用），并在 n2 有长尾阶段
        ("j3", "root", None, "n1", 0, 30),
        ("j3", "prep", "root", "n1", 2, 10),
        ("j3", "longtail", "root", "n2", 0, 80),
        # g-b：j4 在 n1 上重叠，且包含三类异常事件
        ("j4", "root", None, "n1", 10, 50),
        ("j4", "prep", "root", "n1", 12, 24),
        ("j4", "orphan_stage", "missing_parent", "n1", 26, 34),
        ("j4", "cross_ref", "j3/root", "n1", 30, 36),
        ("j4", "bad_time", "root", "n1", 40, 36),
    ]


# 每节点采样域（连续时刻中固定位置为缺口）
def _sample_domains() -> dict:
    return {
        "n0": {"start": 0, "end": 60, "gaps": [5, 25, 45]},
        "n1": {"start": 0, "end": 50, "gaps": [8, 28]},
        "n2": {"start": 0, "end": 80, "gaps": [17, 53]},
    }


def _node_meta() -> list[dict]:
    return [
        # n0 配额下调后仍可满足可分配份额（可解决）
        {
            "node_id": "n0",
            "allocatable_share_permille": 780,
            "group_shares_permille": {"g-a": 400, "g-b": 400},
        },
        # n1 可分配份额很高，下调后必然不足（无法仅靠配额解决）
        {
            "node_id": "n1",
            "allocatable_share_permille": 1000,
            "group_shares_permille": {"g-a": 475, "g-b": 475},
        },
        {
            "node_id": "n2",
            "allocatable_share_permille": 700,
            "group_shares_permille": {"g-a": 700, "g-b": 0},
        },
    ]


def _stage_base_values() -> dict:
    # 每类阶段的资源基准值，保证不同阶段资源画像稳定
    return {
        "root": (20, 10, 30, 8),
        "load": (40, 60, 20, 15),
        "compute": (70, 25, 50, 30),
        "store": (15, 70, 25, 40),
        "prep": (35, 20, 45, 10),
        "longtail": (12, 8, 60, 5),
        "orphan_stage": (25, 30, 20, 12),
        "cross_ref": (30, 10, 15, 20),
        "bad_time": (50, 40, 30, 25),
    }


def generate_project(seed: int = DEFAULT_SEED) -> dict:
    rng = DeterministicRng(seed)
    layout = _stage_layout()
    domains = _sample_domains()
    base_values = _stage_base_values()

    groups = [
        {"group_id": "g-a", "name": "课题组A"},
        {"group_id": "g-b", "name": "课题组B"},
    ]
    jobs = [
        {"job_id": "j1", "group_id": "g-a"},
        {"job_id": "j2", "group_id": "g-b"},
        {"job_id": "j3", "group_id": "g-a"},
        {"job_id": "j4", "group_id": "g-b"},
    ]
    job_group = {row["job_id"]: row["group_id"] for row in jobs}

    stage_events = []
    for job_id, stage_id, parent_id, node_id, start, end in layout:
        stage_events.append(
            {
                "job_id": job_id,
                "stage_id": stage_id,
                "parent_stage_id": parent_id,
                "node_id": node_id,
                "start": start,
                "end": end,
            }
        )

    # 生成采样：先完整生成再按固定缺口剔除，保证缺口可复现
    resource_series = []
    for node_id in sorted(domains, key=byte_key):
        domain = domains[node_id]
        gaps = set(domain["gaps"])
        node_stages = [row for row in layout if row[3] == node_id]
        for timestamp in range(domain["start"], domain["end"]):
            if timestamp in gaps:
                continue
            owners = [
                row
                for row in node_stages
                if row[4] <= timestamp < row[5]
            ]
            owners.sort(key=lambda row: (byte_key(row[1]), byte_key(row[0])))
            chosen = owners[0][1] if owners else "root"
            base = base_values.get(chosen, (10, 10, 10, 10))
            jitter = rng.next_int(0, 5)
            values = {}
            for index, resource in enumerate(RESOURCE_TYPES):
                values[resource] = base[index] + jitter + rng.next_int(0, 3)
            resource_series.append({"node_id": node_id, "t": timestamp, "values": values})

    declaration = {
        "seed": seed,
        "nodes": _node_meta(),
        "groups": groups,
        "jobs": jobs,
        "resource_series": resource_series,
        "stage_events": stage_events,
        "align_window_width": DEFAULT_WINDOW_WIDTH,
        "downsample_step": DEFAULT_DOWNSAMPLE_STEP,
        "weight_a": DEFAULT_WEIGHT_A,
        "weight_b": DEFAULT_WEIGHT_B,
        "contention_threshold": 0,
        "quota_step_permille": 10,
    }

    ground_truth = _build_ground_truth(declaration, layout, domains, job_group)
    return {"declaration": declaration, "ground_truth": ground_truth}


def _build_ground_truth(declaration: dict, layout: list[tuple], domains: dict, job_group: dict) -> dict:
    from .common import Sample, Stage

    stages = [
        Stage(
            job_id=row[0],
            stage_id=row[1],
            parent_stage_id=row[2],
            node_id=row[3],
            group_id=job_group[row[0]],
            start=row[4],
            end=row[5],
        )
        for row in layout
    ]
    samples = [
        Sample(node_id=row["node_id"], t=row["t"], values=dict(row["values"]))
        for row in declaration["resource_series"]
    ]
    params = AlignParams(declaration["align_window_width"], declaration["downsample_step"])

    expected_accounts = {}
    expected_missing = {}
    for node_id in sorted(domains, key=byte_key):
        account = align_node(node_id, samples, stages, params)
        expected_accounts[node_id] = {
            row["stage_key"]: dict(row["values"]) for row in account["stage_accounts"]
        }
        expected_missing[node_id] = {
            "missing_sample_total": account["missing_sample_total"],
            "missing_values": dict(account["missing_values"]),
            "sample_total": account["sample_total"],
            "node_totals": dict(account["node_totals"]),
            "balanced": account["value_balanced"] and account["count_balanced"],
        }

    expected_tree = {}
    for job_id in sorted({row[0] for row in layout}, key=byte_key):
        job_rows = [row for row in layout if row[0] == job_id]
        valid = [row for row in job_rows if row[5] >= row[4] and _parent_exists(row, job_rows)]
        start = min(row[4] for row in valid)
        end = max(row[5] for row in valid)
        expected_tree[job_id] = {
            "start": start,
            "end": end,
            "total_duration": end - start,
            "root_stage_ids": sorted(
                (row[1] for row in valid if row[2] is None), key=byte_key
            ),
            "stage_self_duration": _self_durations(job_rows),
        }

    expected_contention = [
        {
            "node_id": "n0",
            "stage_id": "root",
            "job_pair": ["j1", "j2"],
            "start": 20,
            "end": 40,
            "duration": 20,
        },
        {
            "node_id": "n1",
            "stage_id": "root",
            "job_pair": ["j3", "j4"],
            "start": 10,
            "end": 30,
            "duration": 20,
        },
    ]

    expected_anomalies = [
        {"code": "E_ORPHAN_STAGE", "job_id": "j4", "stage_id": "orphan_stage"},
        {"code": "E_CROSS_JOB_PARENT", "job_id": "j4", "stage_id": "cross_ref"},
        {"code": "E_NEGATIVE_DURATION", "job_id": "j4", "stage_id": "bad_time"},
    ]

    return {
        "expected_anomalies": expected_anomalies,
        "expected_tree": expected_tree,
        "expected_stage_accounts": expected_accounts,
        "expected_missing": expected_missing,
        "expected_contention": expected_contention,
        "sample_gaps": {node_id: list(domains[node_id]["gaps"]) for node_id in domains},
        "longtail_stage": {"job_id": "j3", "stage_id": "longtail", "node_id": "n2", "duration": 80},
        "expected_quota_status": {"n0": "OK", "n1": "QUOTA_INSUFFICIENT", "n2": "OK"},
    }


def _parent_exists(row: tuple, job_rows: list[tuple]) -> bool:
    parent_id = row[2]
    if parent_id is None:
        return True
    if "/" in str(parent_id):
        return False
    return any(candidate[0] == row[0] and candidate[1] == parent_id for candidate in job_rows)


def _self_durations(job_rows: list[tuple]) -> dict:
    result = {}
    for row in job_rows:
        job_id, stage_id, parent_id, _node, start, end = row
        if end < start or not _parent_exists(row, job_rows):
            result[stage_id] = None
            continue
        child_span = sum(
            candidate[5] - candidate[4]
            for candidate in job_rows
            if (
                candidate[2] == stage_id
                and candidate[3] == _node
                and _parent_exists(candidate, job_rows)
                and candidate[5] >= candidate[4]
            )
        )
        result[stage_id] = (end - start) - child_span
    return result
