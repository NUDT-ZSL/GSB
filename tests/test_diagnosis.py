"""就绪/阻塞判定与根因反向追溯测试。"""

from arbiter.diagnosis import diagnose, evaluate_dependencies, trace_root_causes
from arbiter.graph import build_graph, cyclic_batches, detect_cycles
from arbiter.parser import load_manifests
from arbiter.scheduler import run_scheduler


def _setup(workspace):
    manifests, duplicates, errors = load_manifests(workspace["input_dir"])
    graph = build_graph(manifests, duplicates, errors)
    cycles = detect_cycles(graph)
    cyclic = cyclic_batches(cycles)
    state = run_scheduler(graph, cyclic, weights={"ready_time": 1.0, "terminal_priority": 3.0, "waited_rounds": 2.0})
    report = diagnose(graph, cyclic, state.merged_set)
    causes = trace_root_causes(graph, report, cyclic, state.merged_set)
    return graph, cyclic, state, report, causes


def test_cyclic_batches_never_merged(workspace):
    _, cyclic, state, report, _ = _setup(workspace)
    assert cyclic.isdisjoint(state.merged)
    assert all(report[batch_id]["status"] == "cyclic" for batch_id in cyclic)


def test_version_mismatch_block(workspace):
    _, _, _, report, causes = _setup(workspace)
    blocked = report["B06"]["blocked"]
    assert len(blocked) == 1
    item = blocked[0]
    assert item["block_type"] == "version_mismatch"
    assert item["artifact"] == "canopy_img"
    assert item["required_range"] == ">=2.0.0"

    cause = next(item for item in causes if item.batch_id == "B06")
    assert cause.block_type == "version_mismatch"
    assert cause.path[0] == "B06"
    # 最近前置产出者为版本不满足要求的 canopy_img 产出批次。
    assert cause.root_node in {"B03", "B05", "B12"}
    assert cause.root_kind == "version_mismatch_producer"
    assert cause.path_artifacts == ("canopy_img",) * (len(cause.path) - 1)


def test_artifact_missing_block_and_leaf_root(workspace):
    _, _, _, report, causes = _setup(workspace)
    item = report["B07"]["blocked"][0]
    assert item["block_type"] == "artifact_missing"
    assert item["artifact"] == "soil_profile"

    cause = next(item for item in causes if item.batch_id == "B07")
    assert cause.path == ("B07",)
    assert cause.root_node == "B07"
    assert cause.root_kind == "missing_leaf"


def test_transitive_block_traces_to_upstream_root(workspace):
    # B16 依赖 inspection_summary(B14)；B14 依赖 measure_points(B04) 等。
    # 正常情况下 B16 可完成；若其阻塞，根因必须追溯到首个非传递节点而非自身。
    graph, cyclic, state, report, causes = _setup(workspace)
    if report["B16"]["status"] == "blocked":
        cause = next(item for item in causes if item.batch_id == "B16")
        assert len(cause.path) >= 2
        assert cause.root_node != "B16"


def test_cyclic_dependency_blocks_downstream(workspace):
    # B08/B09 互锁：没有批次能在合并中提供 cyclic_alpha/cyclic_beta。
    _, _, _, report, _ = _setup(workspace)
    assert report["B08"]["status"] == "cyclic"
    assert report["B09"]["status"] == "cyclic"


def test_ready_batch_has_empty_block_list(workspace):
    _, _, state, report, _ = _setup(workspace)
    for batch_id in state.merged:
        assert report[batch_id]["status"] == "merged"
        assert report[batch_id]["blocked"] == []


def test_evaluate_dependencies_live_before_merge(workspace):
    manifests, duplicates, errors = load_manifests(workspace["input_dir"])
    graph = build_graph(manifests, duplicates, errors)
    cycles = detect_cycles(graph)
    cyclic = cyclic_batches(cycles)
    # 初始时刻 B02 因 base_map 尚未合并而缺失阻塞。
    blocked = evaluate_dependencies(graph, "B02", set(), cyclic)
    assert blocked and blocked[0].block_type == "artifact_missing"
    # B01 合并后 B02 立即就绪。
    assert evaluate_dependencies(graph, "B02", {"B01"}, cyclic) == []
