"""依赖图构建、重复上传去重与循环依赖检测测试。"""

import json

import pytest

from arbiter.graph import build_graph, cyclic_batches, detect_cycles
from arbiter.parser import load_manifests


def _graph(workspace):
    manifests, duplicates, errors = load_manifests(workspace["input_dir"])
    return build_graph(manifests, duplicates, errors), duplicates, errors


def test_graph_node_and_edge_counts(workspace):
    graph, _, _ = _graph(workspace)
    # 20 份清单中 B03 有一次旧版本重复上传，去重后为 19 个唯一批次。
    assert graph.node_count == 19
    assert graph.edge_count > 0
    assert all(edge.src in graph.batches and edge.dst in graph.batches for edge in graph.edges)


def test_indegree_and_predecessors(workspace):
    graph, _, _ = _graph(workspace)
    assert graph.indegree["B01"] == 0
    assert graph.predecessor_set("B01") == frozenset()
    assert graph.predecessor_set("B02") == frozenset({"B01"})
    # B04 依赖 tree_catalog(B02) 与 canopy_img（B03/B05/B12 三个产出者）。
    assert graph.predecessor_set("B04") == frozenset({"B02", "B03", "B05", "B12"})
    assert graph.indegree["B04"] == 4


def test_duplicate_upload_dedup(workspace):
    graph, duplicates, _ = _graph(workspace)
    assert len(duplicates) == 1
    duplicate = duplicates[0]
    assert duplicate.batch_id == "B03"
    assert duplicate.kept_seq == 1 and duplicate.discarded_seq == 0
    canopy_versions = {
        str(producer.version)
        for _, producer in graph.producers["canopy_img"]
    }
    # 旧版本 0.9.0 被丢弃，图中只保留 1.0.0 / 1.1.0 / 1.2.0。
    assert canopy_versions == {"1.0.0", "1.1.0", "1.2.0"}


def test_cycles_detected_with_sides(workspace):
    graph, _, _ = _graph(workspace)
    cycles = detect_cycles(graph)
    cyclic = cyclic_batches(cycles)
    assert cyclic == {"B08", "B09", "B10"}

    multi = next(cycle for cycle in cycles if set(cycle.component) == {"B08", "B09"})
    assert "cyclic_alpha" in multi.artifacts and "cyclic_beta" in multi.artifacts
    entries = {entry["batch_id"]: entry for entry in multi.entries}
    assert entries["B08"]["enter_as_src"][0]["edge"] == "B08->B09"
    assert entries["B08"]["enter_as_dst"][0]["side"] == "dst"

    self_loop = next(cycle for cycle in cycles if cycle.component == ("B10",))
    assert self_loop.self_loop is True
    assert self_loop.artifacts == ("self_ref_doc",)
    assert self_loop.entries[0]["enter_as_src"][0]["edge"] == "B10->B10"


def test_missing_artifact_has_no_edge(workspace):
    graph, _, _ = _graph(workspace)
    # B07 依赖不存在的 soil_profile，不产生边，表现为入度 0 的悬挂批次。
    assert graph.indegree["B07"] == 0
    assert "soil_profile" not in graph.producers


def test_parse_error_manifest_is_recorded(tmp_path):
    input_dir = tmp_path / "batch_inputs"
    input_dir.mkdir()
    good = {
        "batch_id": "X1",
        "terminal_id": "T1",
        "terminal_priority": 1,
        "upload_seq": 1,
        "produces": [],
        "depends_on": [],
    }
    bad = {
        "batch_id": "X2",
        "terminal_id": "T2",
        "terminal_priority": 1,
        "upload_seq": 1,
        "produces": [{"name": "a", "category": "c", "version": "bad-version"}],
        "depends_on": [],
    }
    (input_dir / "X1.json").write_text(json.dumps(good), encoding="utf-8")
    (input_dir / "X2.json").write_text(json.dumps(bad), encoding="utf-8")
    manifests, _, errors = load_manifests(str(input_dir))
    assert set(manifests) == {"X1"}
    assert any("X2.json" in item and "bad-version" in item for item in errors)


def test_duplicate_artifact_inside_one_batch_rejected(tmp_path):
    input_dir = tmp_path / "batch_inputs"
    input_dir.mkdir()
    manifest = {
        "batch_id": "X3",
        "terminal_id": "T3",
        "terminal_priority": 1,
        "upload_seq": 1,
        "produces": [
            {"name": "a", "category": "c1", "version": "1.0.0"},
            {"name": "a", "category": "c2", "version": "1.0.1"},
        ],
        "depends_on": [],
    }
    (input_dir / "X3.json").write_text(json.dumps(manifest), encoding="utf-8")
    _, _, errors = load_manifests(str(input_dir))
    assert errors and "重复声明" in errors[0]
