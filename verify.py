"""验收脚本：分片拼接复原、续训偏差、通信量核对、固定种子可重复性、版本拒绝。用法: python3 verify.py"""

import json
import os
import shutil
import sys

import torch

from feeding_tp.checkpoint import CheckpointVersionError, load_checkpoint, latest_checkpoint
from feeding_tp.cli import main as cli_main
from feeding_tp.comm import reference_step_bytes
from feeding_tp.config import LOSS_TOLERANCE, MODEL_CONFIG, PARAM_TOLERANCE
from feeding_tp.model import BehaviorModel, replicated_tensor_names
from feeding_tp.report import compare_runs, fault_injection_test
from feeding_tp.sharding import build_shards, verify_reassembly
from feeding_tp.train import run_training

VERIFY_DIR = os.path.join("artifacts", "verify")
PASS, FAIL = "通过", "失败"
results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{PASS if ok else FAIL}] {name} {detail}")


def setup():
    os.makedirs(VERIFY_DIR, exist_ok=True)
    cli_main(["--artifacts", VERIFY_DIR, "prepare-data"])
    for p in (2, 4, 8):
        cli_main(["--artifacts", VERIFY_DIR, "shard", "--parallelism", str(p)])


def test_reassembly():
    snapshot = torch.load(os.path.join(VERIFY_DIR, "init_snapshot.pt"), weights_only=False)
    for p in (2, 4, 8):
        shards, mapping = build_shards(snapshot["state_dict"], MODEL_CONFIG, p)
        ok, max_diff = verify_reassembly(snapshot["state_dict"], shards, mapping)
        check(f"分片拼接恢复原权重 P={p}", ok and max_diff == 0.0, f"max_diff={max_diff}")


def test_resume():
    report = fault_injection_test(
        2, fault_at_step=20, workdir=os.path.join(VERIFY_DIR, "runs", "fault_p2"),
        data_dir=os.path.join(VERIFY_DIR, "data"),
        snapshot_path=os.path.join(VERIFY_DIR, "init_snapshot.pt"),
        mapping_path=os.path.join(VERIFY_DIR, "shards", "p2", "mapping.json"),
        epochs=2)
    ok = (report["max_loss_deviation"] <= LOSS_TOLERANCE
          and report["param_max_abs_diff"] <= PARAM_TOLERANCE
          and report["verdict"] == "可信")
    check("续训损失偏差与参数差在容差内", ok,
          f"loss_dev={report['max_loss_deviation']:.3e} param_diff={report['param_max_abs_diff']:.3e}")
    statuses = {r["status"] for r in report["reduction_status"]}
    check("归约状态记录含中断与重做标记",
          {"interrupted", "redone-after-resume", "reduced"} <= statuses, str(sorted(statuses)))


def test_comm_volume():
    run_dir = os.path.join(VERIFY_DIR, "runs", "comm_p2")
    run_training(2, os.path.join(VERIFY_DIR, "data"),
                 os.path.join(VERIFY_DIR, "init_snapshot.pt"),
                 os.path.join(VERIFY_DIR, "shards", "p2", "mapping.json"),
                 run_dir, epochs=1)
    model = BehaviorModel(MODEL_CONFIG)
    rep_sizes = [dict(model.named_parameters())[n].numel()
                 for n in sorted(replicated_tensor_names(model, MODEL_CONFIG))]
    expected_per_step = reference_step_bytes(MODEL_CONFIG, 2, rep_sizes)
    logged = {}
    with open(os.path.join(run_dir, "comm_rank0.jsonl"), encoding="utf-8") as f:
        for line in f:
            ev = json.loads(line)
            if ev["status"] == "ok":
                logged[ev["step"]] = logged.get(ev["step"], 0) + ev["bytes"]
    ok = bool(logged) and all(v == expected_per_step for v in logged.values())
    check("通信量统计与独立参考一致", ok,
          f"每步参考={expected_per_step}B 实测集合={sorted(set(logged.values()))}")


def test_reproducibility():
    runs = []
    for tag in ("rep_a", "rep_b"):
        run_dir = os.path.join(VERIFY_DIR, "runs", tag)
        run_training(2, os.path.join(VERIFY_DIR, "data"),
                     os.path.join(VERIFY_DIR, "init_snapshot.pt"),
                     os.path.join(VERIFY_DIR, "shards", "p2", "mapping.json"),
                     run_dir, epochs=2)
        with open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8") as f:
            runs.append(json.load(f))
    a, b = runs
    losses_a = [r["loss"] for r in a["rounds"]]
    losses_b = [r["loss"] for r in b["rounds"]]
    check("同并行度重跑损失曲线逐位一致", losses_a == losses_b, f"{losses_a} vs {losses_b}")
    check("同并行度重跑参数分片逐位一致", a["params_sha256"] == b["params_sha256"],
          a["params_sha256"][:16])

    dirs = [os.path.join(VERIFY_DIR, "runs", t) for t in ("rep_a", "rep_b")]
    report1 = compare_runs(dirs, None)
    report2 = compare_runs(dirs, None)
    check("并行对比表与推荐配置可重复",
          report1["recommendation"] == report2["recommendation"]
          and report1["convergence_consistent"] == report2["convergence_consistent"],
          f"推荐P={report1['recommendation']['parallelism']}")


def test_version_reject():
    run_dir = os.path.join(VERIFY_DIR, "runs", "rep_a")
    ckpt_path = latest_checkpoint(os.path.join(run_dir, "checkpoints"))
    payload = torch.load(ckpt_path, weights_only=False)
    payload["version"] = dict(payload["version"], minor=99,
                              sections=dict(payload["version"]["sections"], shards=0))
    bad_dir = os.path.join(VERIFY_DIR, "runs", "bad_version")
    shutil.copytree(run_dir, bad_dir, dirs_exist_ok=True)
    torch.save(payload, latest_checkpoint(os.path.join(bad_dir, "checkpoints")))
    try:
        load_checkpoint(latest_checkpoint(os.path.join(bad_dir, "checkpoints")))
        check("版本不一致拒绝续训", False, "未抛出异常")
    except CheckpointVersionError as exc:
        diffs = " | ".join(exc.diffs)
        ok = any("version.minor" in d for d in exc.diffs) and any("sections.shards" in d for d in exc.diffs)
        check("版本不一致拒绝续训并报告差异位置", ok, diffs)


def test_incomparable_reject():
    run_dir = os.path.join(VERIFY_DIR, "runs", "rep_a")
    fake_dir = os.path.join(VERIFY_DIR, "runs", "fake_snapshot")
    shutil.copytree(run_dir, fake_dir, dirs_exist_ok=True)
    summary_path = os.path.join(fake_dir, "run_summary.json")
    with open(summary_path, encoding="utf-8") as f:
        summary = json.load(f)
    summary["snapshot_hash"] = "0" * 64
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f)
    report = compare_runs([run_dir, fake_dir], None)
    check("快照不一致标记不可比并拒绝推荐",
          (not report["comparable"]) and report["recommendation"] is None, report["note"])


def main():
    setup()
    test_reassembly()
    test_resume()
    test_comm_volume()
    test_reproducibility()
    test_version_reject()
    test_incomparable_reject()
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n验收结果: {len(results) - len(failed)}/{len(results)} 项通过")
    if failed:
        print("未通过项:", *failed, sep="\n  - ")
        sys.exit(1)


if __name__ == "__main__":
    main()
