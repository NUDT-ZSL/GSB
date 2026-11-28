"""调用路径树还原、阶段自身耗时与异常事件检出。"""

from __future__ import annotations

from collections import defaultdict

from .common import (
    E_CROSS_JOB_PARENT,
    E_NEGATIVE_DURATION,
    E_ORPHAN_STAGE,
    Stage,
    byte_key,
)


def build_trees(stages: list[Stage]) -> dict:
    """按作业还原调用树并计算阶段自身耗时。

    父阶段自身耗时 = 父区间耗时 - 各直接子阶段区间耗时之和；
    同一作业内子阶段区间互不重叠，因此子阶段耗时不会重复计入父阶段。
    异常阶段（跨作业父引用/孤儿/结束早于开始）不参与树挂载与自身耗时扣减，
    但仍出现在阶段清单中并带异常标记；同一阶段可同时携带多类异常。
    """
    by_job: dict[str, list[Stage]] = defaultdict(list)
    for stage in stages:
        by_job[stage.job_id].append(stage)

    anomalies: list[dict] = []
    trees: dict[str, dict] = {}
    duration_rows: list[dict] = []

    for job_id in sorted(by_job, key=byte_key):
        job_stages = by_job[job_id]
        index = {stage.stage_id: stage for stage in job_stages}
        children: dict[str, list[Stage]] = defaultdict(list)
        roots: list[Stage] = []
        bad_keys: set[str] = set()

        for stage in sorted(job_stages, key=lambda s: byte_key(s.stage_id)):
            parent_ref = stage.parent_stage_id
            parent_issue = None
            parent_message = ""

            if parent_ref is not None:
                if isinstance(parent_ref, str) and "/" in parent_ref:
                    parent_issue = E_CROSS_JOB_PARENT
                    parent_message = f"阶段 {stage.key} 引用了其他作业的父阶段 {parent_ref}"
                else:
                    parent = index.get(parent_ref)
                    if parent is None:
                        parent_issue = E_ORPHAN_STAGE
                        parent_message = f"阶段 {stage.key} 的父阶段 {parent_ref} 在本作业内缺失"
                    elif parent.job_id != job_id:
                        parent_issue = E_CROSS_JOB_PARENT
                        parent_message = f"阶段 {stage.key} 引用了其他作业的父阶段"

            if parent_issue is not None:
                bad_keys.add(stage.key)
                anomalies.append(
                    {
                        "code": parent_issue,
                        "job_id": job_id,
                        "node_id": stage.node_id,
                        "parent_stage_id": parent_ref,
                        "stage_id": stage.stage_id,
                        "message": parent_message,
                    }
                )
            elif parent_ref is None:
                roots.append(stage)
            else:
                children[parent_ref].append(stage)

            if not stage.is_valid_interval:
                bad_keys.add(stage.key)
                if parent_issue is None and parent_ref is not None:
                    # 负时长阶段不参与父阶段自身耗时扣减
                    children[parent_ref].remove(stage)
                anomalies.append(
                    {
                        "code": E_NEGATIVE_DURATION,
                        "job_id": job_id,
                        "node_id": stage.node_id,
                        "parent_stage_id": parent_ref,
                        "stage_id": stage.stage_id,
                        "start": stage.start,
                        "end": stage.end,
                        "message": f"阶段 {stage.key} 结束时刻 {stage.end} 早于开始时刻 {stage.start}",
                    }
                )

        valid = [s for s in job_stages if s.key not in bad_keys]
        job_start = min((s.start for s in valid), default=0)
        job_end = max((s.end for s in valid), default=0)
        job_total = max(0, job_end - job_start)

        def render(node: Stage) -> dict:
            kids = sorted(
                [child for child in children.get(node.stage_id, []) if child.node_id == node.node_id],
                key=lambda s: byte_key(s.stage_id),
            )
            child_span = sum(child.duration for child in kids)
            return {
                "stage_id": node.stage_id,
                "node_id": node.node_id,
                "start": node.start,
                "end": node.end,
                "duration": node.duration,
                "child_duration": child_span,
                "self_duration": node.duration - child_span,
                "children": [render(child) for child in kids],
            }

        tree_roots = [
            render(stage)
            for stage in sorted(roots, key=lambda s: byte_key(s.stage_id))
            if stage.key not in bad_keys
        ]
        trees[job_id] = {
            "job_id": job_id,
            "start": job_start,
            "end": job_end,
            "total_duration": job_total,
            "roots": tree_roots,
        }

        for stage in sorted(job_stages, key=lambda s: byte_key(s.stage_id)):
            kids = [
                child
                for child in children.get(stage.stage_id, [])
                if child.node_id == stage.node_id
            ]
            child_span = sum(child.duration for child in kids)
            if stage.key in bad_keys:
                self_duration = None
            else:
                self_duration = stage.duration - child_span
            duration_rows.append(
                {
                    "job_id": job_id,
                    "stage_id": stage.stage_id,
                    "node_id": stage.node_id,
                    "start": stage.start,
                    "end": stage.end,
                    "duration": stage.duration,
                    "child_duration": 0 if self_duration is None else child_span,
                    "self_duration": self_duration,
                    "anomaly_codes": sorted(
                        {
                            item["code"]
                            for item in anomalies
                            if item["job_id"] == job_id and item["stage_id"] == stage.stage_id
                        }
                    ),
                }
            )

    anomalies.sort(
        key=lambda item: (byte_key(item["code"]), byte_key(item["job_id"]), byte_key(item["stage_id"]))
    )
    return {"trees": trees, "durations": duration_rows, "anomalies": anomalies}
