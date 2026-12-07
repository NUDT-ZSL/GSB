import numpy as np

from battery_anomaly import config, decision


def test_expected_cost_and_confusion():
    prob = np.array([0.9, 0.8, 0.3, 0.1])
    labels = np.array([1, 0, 1, 0])
    dec = decision.decisions_at(prob, 0.5)
    cm = decision.confusion(labels, dec)
    assert cm == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    ec = decision.expected_cost_matrix(prob)
    np.testing.assert_allclose(ec[:, 0], (1 - prob) * config.COST_FP)
    np.testing.assert_allclose(ec[:, 1], prob * config.COST_FN)


def test_optimal_threshold_beats_fixed_on_asymmetric_cost():
    rng = np.random.default_rng(3)
    labels = np.array([1] * 12 + [0] * 28)
    prob = np.clip(np.where(labels == 1, rng.normal(0.7, 0.15, 40),
                            rng.normal(0.3, 0.15, 40)), 0.01, 0.99)
    search = decision.search_optimal_threshold(prob, labels)
    fixed_cost = decision.total_expected_cost(prob, labels, 0.5)
    assert search.expected_total_cost <= fixed_cost + 1e-9
    assert set(search.confusion) == {"tp", "fp", "fn", "tn"}


def test_stable_ranking_tie_order():
    cell_ids = np.array(["C003", "C001", "C002", "C004"])
    prob = np.array([0.8, 0.8, 0.8, 0.2])
    rank = decision.stable_ranking(cell_ids, prob)
    top = rank.head(3)["cell_id"].tolist()
    assert [str(x) for x in top] == ["C001", "C002", "C003"]
    assert rank.head(3)["tie_group_rank"].nunique() == 1


def test_policy_comparison_labels():
    n = 8
    cell_ids = np.array([f"C{i:03d}" for i in range(1, n + 1)])
    labels = np.array([1, 0, 1, 0, 1, 0, 1, 0])
    raw = np.linspace(0.95, 0.05, n)
    cal = np.clip(raw - 0.1, 0, 1)
    search = decision.search_optimal_threshold(cal, labels)
    frame = decision.build_policy_frame(cell_ids, labels, raw, cal, search)
    comp = decision.compare_policies(frame, search)
    assert set(comp.change_source) - {"三口径一致", "校准偏移", "代价权重",
                                      "排序临界", "校准偏移+代价权重",
                                      "校准偏移+排序临界"} == set()
