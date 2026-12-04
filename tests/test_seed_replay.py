"""业务要求 7：固定种子序列生成、回放裁决与逐条可复现性。"""

from __future__ import annotations

import json

from rvs import DEFAULT_SEED
from rvs.replay import run_replay
from rvs.seed import generate_sequence, sequence_verdict_signature


def test_sequence_generation_is_deterministic():
    first = generate_sequence(DEFAULT_SEED)
    second = generate_sequence(DEFAULT_SEED)
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(
        second, sort_keys=True, ensure_ascii=False
    )
    other_seed = generate_sequence(DEFAULT_SEED + 1)
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) != json.dumps(
        other_seed, sort_keys=True, ensure_ascii=False
    )


def test_sequence_contains_required_narrative_and_counts():
    seq = generate_sequence(DEFAULT_SEED)
    sig = sequence_verdict_signature(seq)
    conflicts = [item for item in sig if item["httpStatus"] == 409]
    retries = [item for item in sig if item["kind"] == "retry"]
    assert len(conflicts) >= 6  # 固定骨架中的 6 次标志性冲突
    assert len(retries) >= 3
    assert all(item["httpStatus"] == 200 for item in retries)
    # 每个对象都有基线与交错活动
    assert set(seq["objectIds"]) == {"TURBINE-HL-01", "TURBINE-HL-02", "TURBINE-ZZ-03"}
    # 逻辑时间严格递增（按 seq 顺序）
    times = [step["logicalTime"] for step in seq["steps"]]
    assert times == sorted(times) and len(set(times)) == len(times)


def _verdict_signature_from_result(result):
    return [
        (
            record["stepSeq"],
            record["kind"],
            record["httpStatus"],
            record["submittedVersion"],
            record["currentVersion"],
            record.get("previousVersion"),
            record["responseVersion"],
            record["auditId"] is not None,
        )
        for record in result["records"]
    ]


def test_replay_against_fresh_servers_is_item_by_item_identical(live_factory, tmp_path):
    base1, _ = live_factory("run-a")
    base2, _ = live_factory("run-b")

    result1 = run_replay(base_url=base1, seed=DEFAULT_SEED, data_dir=tmp_path / "out1")
    result2 = run_replay(base_url=base2, seed=DEFAULT_SEED, data_dir=tmp_path / "out2")

    sig1 = _verdict_signature_from_result(result1)
    sig2 = _verdict_signature_from_result(result2)
    assert sig1 == sig2  # 同一随机种子下回放结果逐条一致

    summary1, summary2 = result1["summary"], result2["summary"]
    for key in (
        "stepCount",
        "totalHttpRequests",
        "acceptedCount",
        "conflictCount",
        "retryCount",
        "retrySucceededCount",
        "finalVersions",
    ):
        assert summary1[key] == summary2[key]

    assert summary1["verdictMismatchCount"] == 0
    assert summary1["replayDeterministicAgainstSeed"] is True
    assert summary1["finalContentConsistent"] is True
    assert summary1["conflictCount"] >= 6
    assert summary1["retrySucceededCount"] >= 3

    # 结果文件已落盘且可解析
    saved = json.loads((tmp_path / "out1" / "replay_result.json").read_text(encoding="utf-8"))
    assert saved["summary"]["seed"] == DEFAULT_SEED
    assert len(saved["records"]) == summary1["totalHttpRequests"]
    sequence_file = json.loads((tmp_path / "out1" / "sequence.json").read_text(encoding="utf-8"))
    assert sequence_file["seed"] == DEFAULT_SEED


def test_replay_reports_mismatch_when_server_state_diverges(live_factory, tmp_path):
    """同一脚本对“已被推进过”的服务回放时，预期校验应能发现不一致（防护性）。"""
    base, store = live_factory("stale-run")
    # 先手动把 O1 推进到 v9，使脚本基线假设（v1）失效
    from rvs.seed import build_config

    for version in range(1, 9):
        outcome = store.apply_update("TURBINE-HL-01", version, "terminal-perturb",
                                     build_config("TURBINE-HL-01", 4.0 + version * 0.01))
        assert outcome["outcome"] == "accepted"

    result = run_replay(base_url=base, seed=DEFAULT_SEED, data_dir=tmp_path / "out-diverge")
    # 真实裁决仍然合法，但与种子在干净基线上的预期不再逐条吻合
    assert result["summary"]["verdictMismatchCount"] > 0
