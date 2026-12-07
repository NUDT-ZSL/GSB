"""加权调度、统一制品合并与版本冲突测试。"""

from arbiter.graph import build_graph, cyclic_batches, detect_cycles
from arbiter.merger import merge_artifacts
from arbiter.parser import load_manifests
from arbiter.scheduler import ready_time_of, run_scheduler

WEIGHTS = {"ready_time": 1.0, "terminal_priority": 3.0, "waited_rounds": 2.0}


def _setup(workspace):
    manifests, duplicates, errors = load_manifests(workspace["input_dir"])
    graph = build_graph(manifests, duplicates, errors)
    cyclic = cyclic_batches(detect_cycles(graph))
    state = run_scheduler(graph, cyclic, weights=WEIGHTS)
    return graph, cyclic, state


def test_scheduler_respects_topological_order(workspace):
    graph, cyclic, state = _setup(workspace)
    position = {batch_id: index for index, batch_id in enumerate(state.merged)}
    # 每个已合并批次的每条依赖，至少有一个合格产出者排在它前面。
    for batch_id in state.merged:
        for dependency in graph.batches[batch_id].depends_on:
            satisfiers = [
                edge.src
                for edge in graph.incoming[batch_id]
                if edge.artifact == dependency.artifact and edge.satisfies
            ]
            assert satisfiers
            assert min(position[src] for src in satisfiers) < position[batch_id]
    # 循环批次与阻塞批次不得进入合并顺序。
    assert state.merged.count("B08") == 0
    assert "B06" not in state.merged
    assert "B07" not in state.merged


def test_clock_and_weight_decomposition(workspace):
    graph, _, state = _setup(workspace)
    assert state.clock == len(state.merged) == len(state.choices)
    for choice in state.choices:
        expected = (
            choice.ready_time
            + 3 * choice.terminal_priority
            + 2 * choice.waited_rounds
        )
        assert choice.score == expected
        assert choice.score_parts == {
            "ready_time": float(choice.ready_time),
            "terminal_priority": float(3 * choice.terminal_priority),
            "waited_rounds": float(2 * choice.waited_rounds),
        }


def test_ready_time_uses_max_predecessor_completion(workspace):
    graph, _, state = _setup(workspace)
    rtime = ready_time_of(graph, "B04", state.completion_time)
    assert rtime == max(
        state.completion_time[node] for node in graph.predecessor_set("B04")
    )


def test_deterministic_order_under_repeat_runs(workspace):
    graph, cyclic, first = _setup(workspace)
    second = run_scheduler(graph, cyclic, weights=WEIGHTS)
    assert first.merged == second.merged
    assert [as_dict(choice) for choice in first.choices] == [
        as_dict(choice) for choice in second.choices
    ]


def as_dict(value):
    from dataclasses import asdict

    return asdict(value)


def test_unified_artifacts_dedup_and_select_latest(workspace):
    graph, _, state = _setup(workspace)
    merged = merge_artifacts(graph, state.merged)
    by_name = {artifact.name: artifact for artifact in merged}

    canopy = by_name["canopy_img"]
    # B11 要求 <1.1.0，B12/B14 要求 >=1.0.0：交集内取最新，即 1.0.0。
    assert canopy.final_version == "1.0.0"
    assert set(canopy.source_batches) == {"B03", "B05", "B12"}
    # 同版本重复上传只保留一份 payload/checksum。
    final_items = [item for item in canopy.payloads]
    assert len(final_items) == 1
    assert canopy.conflict is False

    measure = by_name["measure_points"]
    # B04(1.0.0) 与 B15(0.9.5) 同制品不同版本，消费范围 >=1.0.0 时选 1.0.0。
    assert measure.final_version == "1.0.0"
    assert set(measure.source_batches) == {"B04", "B15"}


def test_unresolved_version_conflict_recorded(workspace):
    graph, _, state = _setup(workspace)
    merged = merge_artifacts(graph, state.merged)
    by_name = {artifact.name: artifact for artifact in merged}
    irrigation = by_name["irrigation_map"]
    # B17 要求 <2.0.0 而唯一产出 B18 为 2.0.0：版本范围交集为空。
    assert irrigation.conflict is True
    assert irrigation.conflict_detail and "回退选择最新版本" in irrigation.conflict_detail


def test_consumers_registered(workspace):
    graph, _, state = _setup(workspace)
    merged = merge_artifacts(graph, state.merged)
    by_name = {artifact.name: artifact for artifact in merged}
    assert set(by_name["base_map"].consumers) == {"B02", "B03", "B05", "B12", "B17", "B18"}
    assert set(by_name["irrigation_map"].consumers) == {"B19", "B20"}
