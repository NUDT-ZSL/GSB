"""SQLite 持久化、多批次不覆盖与端到端逐项可复现测试。"""

from __future__ import annotations

import pytest

from recsys.config import get_config
from recsys.pipeline import run_pipeline, run_site, run_site_for_batch
from recsys.storage import RecommendationStore


def test_full_pipeline_and_theme_history(dataset, db_path, tmp_path):
    data_dir = tmp_path / "data"
    # 复用固定种子重新落盘一份，保证 pipeline 从磁盘加载路径也被覆盖
    from recsys.data_gen import FIXED_SEED, write_dataset

    written = write_dataset(data_dir, seed=FIXED_SEED)
    assert len(written.resources) == len(dataset.resources)

    _, results, store = run_pipeline(data_dir=data_dir, db_path=db_path)
    assert len(results) == 3

    with store._connect() as conn:
        batch_count = conn.execute("SELECT COUNT(*) AS n FROM batches").fetchone()["n"]
        rec_count = conn.execute("SELECT COUNT(*) AS n FROM recommendations").fetchone()["n"]
        coverage_count = conn.execute("SELECT COUNT(*) AS n FROM theme_coverage").fetchone()["n"]
        gap_count = conn.execute("SELECT COUNT(*) AS n FROM gap_attribution").fetchone()["n"]
        evidence_count = conn.execute("SELECT COUNT(*) AS n FROM recall_evidence").fetchone()["n"]

    assert batch_count == 3
    assert rec_count == sum(len(item.ranked) for item in results)
    assert coverage_count == sum(len(item.report.coverage) for item in results)
    assert gap_count == sum(len(item.report.gaps) for item in results)
    assert evidence_count > 0

    # 按主题回看：法律援助在分散样本批次中为未覆盖
    history = store.theme_history("legal_aid")
    assert history and all(row["theme"] == "legal_aid" for row in history)
    assert any(row["covered"] == 0 and row["cause"] == "resource_shortage" for row in history)


def test_repeated_batches_keep_history(dataset, db_path):
    store = RecommendationStore(db_path)
    config = get_config(dataset.config)
    sample = next(s for s in dataset.demands if s["site_id"] == "S-BATCH-01")

    first = run_site_for_batch(sample, dataset.resources, config, store)
    second = run_site_for_batch(sample, dataset.resources, config, store)
    assert first.site_batch_no == 1
    assert second.site_batch_no == 2

    batches = store.list_batches("S-BATCH-01")
    assert [row["site_batch_no"] for row in batches] == [1, 2]
    # 两批次推荐列表独立存储、内容一致（同配置同种子）
    first_rows = store.get_recommendations("S-BATCH-01", 1)
    second_rows = store.get_recommendations("S-BATCH-01", 2)
    strip_key = lambda rows: [{k: v for k, v in row.items() if k != "batch_id"} for row in rows]
    assert strip_key(first_rows) == strip_key(second_rows)


def test_end_to_end_reproducibility_item_by_item(dataset, tmp_path):
    config = get_config(dataset.config)
    sample = next(s for s in dataset.demands if s["site_id"] == "S-DISP-01")

    first = run_site(sample, dataset.resources, config)
    second = run_site(sample, dataset.resources, config)
    assert first.recommendation_ids() == second.recommendation_ids()
    for left, right in zip(first.ranked, second.ranked):
        assert left.final_score == right.final_score
        assert left.marginal_gain == right.marginal_gain
        assert left.newly_covered_themes == right.newly_covered_themes


def test_regenerated_dataset_is_identical(tmp_path):
    from recsys.data_gen import FIXED_SEED, generate_catalog

    first = generate_catalog(FIXED_SEED)
    second = generate_catalog(FIXED_SEED)
    assert [r.resource_id for r in first] == [r.resource_id for r in second]
    assert [r.base_score for r in first] == [r.base_score for r in second]
    assert [r.themes for r in first] == [r.themes for r in second]
    assert [r.region for r in first] == [r.region for r in second]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
