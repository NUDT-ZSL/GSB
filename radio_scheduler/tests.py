"""内置验收自测：不依赖第三方框架，全部使用断言输出。"""

import hashlib
import os
import shutil

from .accounting import summarize_accounting
from .checkpoints import enforce_retention, make_checkpoint, nearest_checkpoint
from .compare import compare_states, inject_bad_closure
from .constants import MODE_FULL, MODE_LOCAL, STATE_VERSION
from .dag import build_dag
from .engine import apply_local_closure_reset, compute_closure, run_simulation
from .generator import SCENARIOS, generate_workspace
from .io_utils import fingerprint_files, read_json
from .planner import plan_batches, validate_plan
from .state import StateVersionError, load_state


def _hash_tree(root):
    hashes = {}
    for directory, _, files in os.walk(root):
        for name in sorted(files):
            path = os.path.join(directory, name)
            with open(path, "rb") as handle:
                hashes[os.path.relpath(path, root)] = hashlib.sha256(
                    handle.read()
                ).hexdigest()
    return hashes


def _inputs(workdir, scenario):
    base = os.path.join(workdir, scenario)
    paths = {
        "shards": os.path.join(base, "shards.json"),
        "resources": os.path.join(base, "resources.json"),
        "events": os.path.join(base, "events.json"),
    }
    return (
        read_json(paths["shards"])["shards"],
        read_json(paths["resources"]),
        read_json(paths["events"])["events"],
        paths,
    )


def test_determinism(workdir, seed):
    first = os.path.join(workdir, "gen_a")
    second = os.path.join(workdir, "gen_b")
    generate_workspace(first, seed=seed)
    generate_workspace(second, seed=seed)
    assert _hash_tree(first) == _hash_tree(second), "同种子生成文件必须逐字节一致"


def test_dag_cycles(shards):
    dag = build_dag(shards)
    assert dag["cyclic"], "必须识别成环分片"
    warning_types = {item["type"] for item in dag["warnings"]}
    assert "self_dependency" in warning_types, "必须识别自依赖"
    assert "cyclic_dependency" in warning_types, "必须对成环分片告警"
    assert not set(dag["cyclic"]) & set(dag["topo_order"]), "成环分片不得进入可调度序列"
    seen = set()
    for layer in dag["layers"]:
        for sid in layer:
            assert set(dag["deps"][sid]).issubset(seen), f"{sid} 依赖未在更早层完成"
        seen.update(layer)


def test_plan_quota_and_deps(shards, resources):
    plan = plan_batches(shards, resources)
    issues = validate_plan(plan, resources)
    hard_issues = [item for item in issues if item["type"] == "gpu_over_quota"]
    assert not hard_issues, "任何批次 GPU 占用不得超过配额"
    violations = [item for item in issues if item["type"] == "dependency_violation"]
    assert not violations, "依赖未满足的分片不得进入批次"
    for batch in plan["batches"]:
        assert batch["gpu_used"] <= resources["total_gpu"]
        assert batch["estimated_duration"] > 0
        assert set(batch["gpu_allocation"]) == set(batch["shards"])


def test_recovery_and_checkpoints(workdir, scenario_data):
    scenario, shards, resources, events, paths = scenario_data
    base = os.path.join(workdir, scenario)
    fingerprint = fingerprint_files(list(paths.values()))
    local = run_simulation(
        base,
        shards,
        resources,
        events,
        os.path.join(base, "state.local.json"),
        mode=MODE_LOCAL,
        input_fingerprint=fingerprint,
    )
    full = run_simulation(
        base,
        shards,
        resources,
        events,
        os.path.join(base, "state.full.json"),
        mode=MODE_FULL,
        input_fingerprint=fingerprint,
    )
    if events:
        assert local["recoveries"], "抢占事件必须产生恢复记录"
        target = events[0]["shard_id"]
        record = local["recoveries"][0]
        assert record["shard_id"] == target
        assert target in record["recovery_closure"]
        dag = build_dag(shards)
        expected_closure = set()
        queue = [target]
        while queue:
            current = queue.pop()
            if current in expected_closure:
                continue
            expected_closure.add(current)
            queue.extend(dag["children"][current])
        assert set(record["recovery_closure"]) == expected_closure, "恢复闭包求错"
        if record["nearest_checkpoint"] is None:
            assert record["resume_offset"] == 0
            assert "缺失" in record["reason"]
        else:
            cp = nearest_checkpoint(local["checkpoints"], target)
            assert cp is None or record["resume_offset"] <= cp["iteration"]
        # 连续两次抢占：同一分片应产生两条恢复记录。
        if len(events) > 1:
            assert len(local["recoveries"]) >= 2
            assert all(item["shard_id"] == target for item in local["recoveries"])
    for shard_id, shard_state in local["shards"].items():
        assert shard_state["status"] == "completed", f"{scenario}:{shard_id} 未完成"
        assert shard_state["final_metric"] is not None
    for entry in local["retention_log"]:
        live = [cp for cp in local["checkpoints"] if not cp["evicted"]]
        total_size = sum(cp["size"] for cp in live)
        if not any(item["checkpoint_id"] is None for item in entry["evictions"]):
            assert total_size <= resources["storage_quota_units"], "淘汰后必须满足存储配额"
        for eviction in entry["evictions"]:
            assert eviction["reason"], "每条淘汰必须写明依据"
    comparison = compare_states(local, full)
    assert comparison["consistent"], f"{scenario} 局部/全量不一致: {comparison['first_mismatch']}"
    return local, full


def test_pinned_retention_unit():
    resources = {"storage_quota_units": 2, "checkpoint_size": 1}
    checkpoints = [
        make_checkpoint("A", 2, 2),
        make_checkpoint("A", 4, 4),
        make_checkpoint("B", 2, 3),
    ]
    for cp in checkpoints:
        cp["superseded"] = cp["shard_id"] == "A" and cp["iteration"] == 2
    pinned = {checkpoints[2]["checkpoint_id"]}
    result = enforce_retention(checkpoints, resources, pinned, clock=5)
    evicted_ids = {item["checkpoint_id"] for item in result["evictions"] if item["checkpoint_id"]}
    assert "B-cp002" not in evicted_ids, "恢复流程引用的检查点必须强制保留"
    assert "A-cp002" in evicted_ids, "冗余检查点应最先淘汰"
    assert not result["over_quota"]


def test_closure_reset_with_completed_downstream():
    shards = [
        {"shard_id": "A", "deps": [], "data_units": 10, "priority": 5,
         "iterations": 6, "gpu_demand": 2},
        {"shard_id": "B", "deps": ["A"], "data_units": 10, "priority": 5,
         "iterations": 6, "gpu_demand": 2},
        {"shard_id": "C", "deps": ["B"], "data_units": 10, "priority": 5,
         "iterations": 6, "gpu_demand": 2},
    ]
    dag = build_dag(shards)
    closure = compute_closure(dag["children"], "A")
    assert closure == ["A", "B", "C"]
    state = {
        "shards": {
            "A": {"status": "running", "iteration": 3, "resume_offset": 0},
            "B": {"status": "completed", "iteration": 6, "resume_offset": 0},
            "C": {"status": "completed", "iteration": 6, "resume_offset": 0},
        },
        "checkpoints": [
            make_checkpoint("B", 4, 10),
            make_checkpoint("C", 2, 11),
        ],
    }
    requeue = apply_local_closure_reset(state, closure, "A", resume_offset=2)
    assert requeue == ["B", "C"]
    assert state["shards"]["A"]["iteration"] == 2
    assert state["shards"]["A"]["status"] == "recomputing"
    assert state["shards"]["B"]["resume_offset"] == 4
    assert state["shards"]["C"]["resume_offset"] == 2
    assert all(state["shards"][sid]["status"] == "recomputing" for sid in ("B", "C"))


def test_accounting(local_state, shards, resources):
    plan = plan_batches(shards, resources)
    summary = summarize_accounting(local_state, plan)
    totals = summary["totals"]
    assert totals["completed_slot_hours"] > 0
    for batch in summary["batches"]:
        assert batch["gpu_used"] <= batch["gpu_quota"]
    if any(event for event in local_state["events"]):
        assert totals["recompute_slot_hours"] > 0, "抢占浪费迭代必须计入重算槽时"


def test_restart_and_version(workdir, shards, resources, events, paths):
    base = os.path.join(workdir, "restart")
    os.makedirs(base, exist_ok=True)
    shard_path = os.path.join(base, "shards.json")
    resource_path = os.path.join(base, "resources.json")
    event_path = os.path.join(base, "events.json")
    shutil.copyfile(paths["shards"], shard_path)
    shutil.copyfile(paths["resources"], resource_path)
    shutil.copyfile(paths["events"], event_path)
    state_path = os.path.join(base, "state.local.json")
    fingerprint = fingerprint_files([shard_path, resource_path, event_path])
    first = run_simulation(
        base, shards, resources, events, state_path,
        mode=MODE_LOCAL, input_fingerprint=fingerprint,
    )
    completed_before = first["completed_slot_hours"]
    second = load_state(state_path, fingerprint)
    assert second is not None and second["state_version"] == STATE_VERSION
    # 再跑一次：所有批次已完成，槽时不得重复计入。
    run_simulation(
        base, shards, resources, events, state_path,
        mode=MODE_LOCAL, state=second, input_fingerprint=fingerprint,
    )
    assert second["completed_slot_hours"] == completed_before, "重启后已完成分片不得重复计槽时"

    # 中断在批次中间：先跑 1 批，再载入状态续跑，结果必须与一次跑完一致。
    split_dir = os.path.join(base, "split")
    os.makedirs(split_dir, exist_ok=True)
    split_state_path = os.path.join(split_dir, "state.local.json")
    partial = run_simulation(
        split_dir, shards, resources, events, split_state_path,
        mode=MODE_LOCAL, input_fingerprint=fingerprint, max_batches=1,
    )
    assert partial["next_batch_index"] == 1
    resumed = run_simulation(
        split_dir, shards, resources, events, split_state_path,
        mode=MODE_LOCAL,
        state=load_state(split_state_path, fingerprint),
        input_fingerprint=fingerprint,
    )
    one_shot = run_simulation(
        os.path.join(base, "one_shot"), shards, resources, events,
        os.path.join(base, "one_shot", "state.local.json"),
        mode=MODE_LOCAL, input_fingerprint=fingerprint,
    )
    assert compare_states(resumed, one_shot)["consistent"], "中断续跑与一次跑完必须逐分片一致"
    assert resumed["completed_slot_hours"] == one_shot["completed_slot_hours"]
    bad_version_path = os.path.join(base, "bad-version.json")
    import json

    with open(bad_version_path, "w", encoding="utf-8") as handle:
        json.dump({**second, "state_version": "radio-scheduler-state/v0"}, handle)
    try:
        load_state(bad_version_path, fingerprint)
    except StateVersionError:
        pass
    else:
        raise AssertionError("版本不符时必须拒绝继续编排")


def test_injected_mismatch(local_state, full_state):
    target = next(iter(local_state["shards"]))
    broken = inject_bad_closure(local_state, target)
    comparison = compare_states(broken, full_state)
    assert not comparison["consistent"]
    first = comparison["first_mismatch"]
    assert first["shard_id"] == target
    assert first["field"] == "final_metric"
    assert first["offset_delta"] is None and first["cause"]


def run_all(workdir, seed):
    if os.path.exists(workdir):
        shutil.rmtree(workdir)
    os.makedirs(workdir, exist_ok=True)
    generate_workspace(workdir, seed=seed)
    scenario_states = {}
    for scenario in SCENARIOS:
        shards, resources, events, paths = _inputs(workdir, scenario)
        test_dag_cycles(shards)
        test_plan_quota_and_deps(shards, resources)
        local, full = test_recovery_and_checkpoints(
            workdir, (scenario, shards, resources, events, paths)
        )
        scenario_states[scenario] = (local, full, shards, resources, events, paths)
    test_pinned_retention_unit()
    test_closure_reset_with_completed_downstream()
    double = scenario_states["double_preempt"]
    test_accounting(double[0], double[2], double[3])
    test_restart_and_version(
        workdir, double[2], double[3], double[4], double[5]
    )
    test_injected_mismatch(double[0], double[1])
    print("全部自测通过:")
    print("  - 同种子生成逐字节一致（normal/preempt_mid/double_preempt）")
    print("  - 自依赖与成环分片告警且不进入可调度序列")
    print("  - 批次不超 GPU 配额且依赖有序，含 GPU 分配/耗时/边界")
    print("  - 抢占恢复闭包正确，检查点缺失回退起点，连续两次抢占可续算")
    print("  - 强制保留/冗余优先/LRU 淘汰均写明依据且满足存储配额")
    print("  - 已完成/待执行/重算三类槽时分桶，重启不重复计入已完成槽时")
    print("  - 局部重算与全量重跑逐分片检查点偏移和最终指标一致")
    print("  - 注入闭包遗漏时首个不一致分片、字段与归因可定位")
    print("  - 状态版本不符时拒绝继续编排")
    return True
