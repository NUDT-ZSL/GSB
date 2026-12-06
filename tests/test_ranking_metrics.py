from swimret.metrics import build_low_confidence_entry, compute_query_metrics
from swimret.ranking import attribute_shifts, resolve_top_k


def test_top_k_policy_clamping_rules():
    policy = resolve_top_k(5, 56)
    assert policy["effective"] == 5 and not policy["clipped"]

    over = resolve_top_k(100, 56)
    assert over["effective"] == 56 and over["clipped"] is True
    assert "k_exceeds_candidate_count" in over["reasons"]

    zero = resolve_top_k(0, 56)
    assert zero["effective"] == 5 and "invalid_k_below_1" in zero["reasons"]

    negative = resolve_top_k(-3, 56)
    assert negative["effective"] == 5

    non_int = resolve_top_k("5", 56)
    assert non_int["effective"] == 5 and "invalid_k_non_integer" in non_int["reasons"]

    small_n = resolve_top_k(10, 3)
    assert small_n["effective"] == 3 and small_n["clipped"]


def test_metrics_hand_computation():
    labels = {"a": 3, "b": 1, "c": 0, "d": 2}
    order = ["a", "b", "c", "d"]
    metrics = compute_query_metrics(labels, order, k=2)
    # Top2: grades 3,1 -> 2 relevant / 2
    assert metrics["precision_at_k"] == 1.0
    assert metrics["hit_at_k"] == 1.0
    assert metrics["mrr"] == 1.0
    assert metrics["first_relevant_rank"] == 1
    # 全部相关（grade>=1）共 3 个；Top2 命中 2 -> recall 2/3
    assert metrics["recall_at_k"] == round(2 / 3, 6)
    # NDCG@2: DCG = 7/1 + 1/1.585 = 7.631; IDCG ideal [3,2] -> 7 + 3/1.585 = 8.893
    assert 0.8 < metrics["ndcg_at_k"] < 1.0

    bad_order = ["c", "d", "b", "a"]  # 第一名 grade0
    metrics2 = compute_query_metrics(labels, bad_order, k=1)
    assert metrics2["precision_at_k"] == 0.0
    assert metrics2["mrr"] == 1 / 2  # 第二名 d grade2


def test_low_confidence_rule_and_dominant_payload():
    labels = {"x": 1, "y": 3}
    order = ["x", "y"]
    clip_components = {
        "x": {"scores": {"stroke": 1.0, "cycle": 1.0, "split": 0.2, "cadence_turn": 0.5}},
        "y": {"scores": {"stroke": 1.0, "cycle": 1.0, "split": 0.95, "cadence_turn": 0.5}},
    }
    weight_rows = [
        {"field": "stroke", "weight": 0.1},
        {"field": "cycle", "weight": 0.1},
        {"field": "split", "weight": 0.8},
        {"field": "cadence_turn", "weight": 0.0},
    ]
    entry = build_low_confidence_entry("QT", "text", labels, order, clip_components,
                                       weight_rows, k=5)
    assert entry is not None
    assert entry["top1_clip_id"] == "x" and entry["top1_grade"] == 1
    assert entry["best_grade"] == 3 and entry["grade_gap"] == 2
    assert entry["dominant_field"] == "split"
    assert entry["dominant_component_top1"] == 0.2

    ok = build_low_confidence_entry("QO", "text", {"x": 3, "y": 1}, ["x", "y"],
                                    clip_components, weight_rows, k=5)
    assert ok is None


def test_shift_driver_attribution():
    fused_entries = [
        {"clip_id": "a", "rank": 1, "total_score": 0.9,
         "components": {"stroke": 1.0, "cycle": 1.0, "split": 0.8, "cadence_turn": 0.5}},
        {"clip_id": "b", "rank": 2, "total_score": 0.7,
         "components": {"stroke": 0.0, "cycle": 1.0, "split": 0.9, "cadence_turn": 0.5}},
    ]
    equal_order = ["b", "a"]
    weights = {"stroke": 0.5, "cycle": 0.2, "split": 0.3, "cadence_turn": 0.0}
    shifts = attribute_shifts(fused_entries, equal_order, weights,
                              active_fields=["stroke", "cycle", "split"])
    by_clip = {s["clip_id"]: s for s in shifts}
    assert set(by_clip) == {"a", "b"}
    # a 上升：stroke 权重从 .25->.5 且分量 1，|Δcontrib|=.25 最大 -> driver stroke
    assert by_clip["a"]["driver_field"] == "stroke"
    assert by_clip["a"]["moved_up"] is True
    # b 下降：cycle 分量 1，权重 .2->.25 差 -.05；split 分量 .9 权重 .3 vs .25 -> Δ=.045；
    # stroke 分量 0 -> 0；最大绝对差为 cycle 的 .05
    assert by_clip["b"]["driver_field"] == "cycle"
