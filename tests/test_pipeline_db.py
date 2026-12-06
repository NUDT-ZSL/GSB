import json

from swimret.pipeline import run_pipeline
from swimret.storage import load_query_account, list_query_ids


def test_full_pipeline_artifacts_db_and_lookback(tmp_path):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    account = run_pipeline(data_dir=data_dir, out_dir=out_dir, seed=20261207,
                          top_k=5, bootstrap_repeats=16)
    assert (data_dir / "swim_clips.json").exists()
    for name in ("normalization_report.json", "query_parses.json", "components.json",
                 "weights.json", "rankings.json", "metrics.json", "run_account.json",
                 "swim_retrieval.sqlite3"):
        assert (out_dir / name).exists(), name

    metrics_doc = json.loads((out_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics_doc["summary"]["labeled_query_count"] == 14
    assert set(metrics_doc["summary"]["low_confidence_query_ids"]) == {"Q13", "Q14"}

    qids = list_query_ids(out_dir / "swim_retrieval.sqlite3")
    assert "Q01" in qids and "QE1" in qids and "QE2" in qids
    q03 = load_query_account(out_dir / "swim_retrieval.sqlite3", "Q03")
    assert q03["status"] == "ok"
    assert len(q03["ranking"]["top_k"]) == 5
    assert q03["metrics"]["ndcg_at_k"] >= 0.9
    qe1 = load_query_account(out_dir / "swim_retrieval.sqlite3", "QE1")
    assert qe1["status"] == "E_QUERY" and qe1["raw_text"] == ""

    by_query = out_dir / "by_query" / "Q01.json"
    assert by_query.exists()


def test_rerun_same_input_accounts_identical(tmp_path):
    data_dir = tmp_path / "data"
    out_a = tmp_path / "out_a"
    out_b = tmp_path / "out_b"
    run_pipeline(data_dir=data_dir, out_dir=out_a, seed=20261207, bootstrap_repeats=16)
    run_pipeline(data_dir=data_dir, out_dir=out_b, seed=20261207, bootstrap_repeats=16)
    for name in ("weights.json", "rankings.json", "metrics.json", "components.json",
                 "normalization_report.json", "query_parses.json"):
        assert (out_a / name).read_bytes() == (out_b / name).read_bytes(), name

    # 同一输出目录重复执行（同 run_id）后 SQLite 回读仍与 JSON 一致
    out_same = tmp_path / "out_same"
    run_pipeline(data_dir=data_dir, out_dir=out_same, seed=20261207, bootstrap_repeats=16)
    first_weights = (out_same / "weights.json").read_text(encoding="utf-8")
    run_pipeline(data_dir=data_dir, out_dir=out_same, seed=20261207, bootstrap_repeats=16)
    assert (out_same / "weights.json").read_text(encoding="utf-8") == first_weights
    account = load_query_account(out_same / "swim_retrieval.sqlite3", "Q07")
    assert abs(account["weights"]["sum_weight"] - 1.0) < 1e-9
    assert len(account["ranking"]["ranking"]) == 56
