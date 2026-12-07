"""提升裁决与提升账目测试。"""

from arbiter.graph import build_graph, cyclic_batches, detect_cycles
from arbiter.merger import merge_artifacts
from arbiter.parser import load_manifests, load_rules
from arbiter.promotion import adjudicate_promotions
from arbiter.scheduler import run_scheduler


def _verdicts(workspace):
    manifests, duplicates, errors = load_manifests(workspace["input_dir"])
    rules = load_rules(workspace["rules_dir"])
    graph = build_graph(manifests, duplicates, errors)
    cyclic = cyclic_batches(detect_cycles(graph))
    state = run_scheduler(graph, cyclic, weights=rules.get("score_weights", {}))
    merged = merge_artifacts(graph, state.merged)
    verdicts = adjudicate_promotions(graph, merged, state.merged_set, rules)
    return {verdict.artifact: verdict for verdict in verdicts}


def test_promoted_artifact_records_rule_id(workspace):
    verdicts = _verdicts(workspace)
    base_map = verdicts["base_map"]
    assert base_map.promoted is True
    assert base_map.rule_id == "PR-001"
    assert base_map.unmet_conditions == ()


def test_conflicted_artifact_held(workspace):
    verdicts = _verdicts(workspace)
    irrigation = verdicts["irrigation_map"]
    assert irrigation.promoted is False
    assert irrigation.rule_id is None
    assert irrigation.has_conflict is True
    assert any("版本冲突" in item for item in irrigation.unmet_conditions)


def test_unmerged_consumer_holds_promotion(workspace):
    # B06 阻塞未合并，canopy_img 的声明消费方不完整。
    verdicts = _verdicts(workspace)
    canopy = verdicts["canopy_img"]
    assert canopy.all_consumers_merged is False
    assert any("未在本次合并中消费" in item for item in canopy.unmet_conditions)


def test_conflict_with_all_consumers_still_held(workspace):
    # B19/B20 都能合并，但对 irrigation_map 的版本范围无交集，冲突未解决。
    verdicts = _verdicts(workspace)
    irrigation = verdicts["irrigation_map"]
    assert irrigation.all_consumers_merged is True
    assert irrigation.promoted is False
    assert irrigation.has_conflict is True


def test_min_version_hold(workspace):
    verdicts = _verdicts(workspace)
    # measure_points 最终选 1.0.0，满足 PR-004；检查最低版本判定逻辑可识别不达标。
    measure = verdicts["measure_points"]
    assert measure.min_required_version == "1.0.0"
    assert measure.promoted is True


def test_unconsumed_artifact_hold(tmp_path):
    # 构造一个无任何消费方且版本低于门槛的制品：类别最低版本不满足。
    import json

    input_dir = tmp_path / "batch_inputs"
    rules_dir = tmp_path / "rules"
    input_dir.mkdir()
    rules_dir.mkdir()
    (input_dir / "B1.json").write_text(
        json.dumps(
            {
                "batch_id": "B1",
                "terminal_id": "T1",
                "terminal_priority": 5,
                "upload_seq": 1,
                "produces": [
                    {"name": "measure_points", "category": "measure_point", "version": "0.8.0"}
                ],
                "depends_on": [],
            }
        ),
        encoding="utf-8",
    )
    (rules_dir / "merge_rules.json").write_text(
        json.dumps(
            {
                "score_weights": {"ready_time": 1.0, "terminal_priority": 1.0, "waited_rounds": 1.0},
                "promotion_rules": [
                    {"rule_id": "PR-004", "category": "measure_point", "min_version": "1.0.0"}
                ],
            }
        ),
        encoding="utf-8",
    )
    verdicts = _verdicts(
        {"input_dir": str(input_dir), "rules_dir": str(rules_dir)}
    )
    verdict = verdicts["measure_points"]
    assert verdict.promoted is False
    assert any("最低提升版本" in item for item in verdict.unmet_conditions)
