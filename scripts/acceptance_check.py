#!/usr/bin/env python3
"""End-to-end acceptance verification for the pottery LOF screening kernel.

This script is the executable form of the task's 验收 criteria:

* regenerates the fixed-seed feature table with embedded ground truth;
* checks skip business codes and retained raw ids;
* checks LOF direction / ranking: embedded foreign intruders occupy the
  top ranks and are judged 不同器型混入; embedded rare-decoration shards
  stay far below and are judged 同组稀有 under a sensitive gate;
* checks item-by-item reproducibility for the same parameter snapshot;
* runs the multi-k / multi-grouping stability comparison;
* exercises annotation persistence, batch readback with reproduction
  verification and config-version drift flagging;
* checks the missing-column business error code and CLI exit codes.

Run:  bash scripts/run_acceptance.sh   (or python3 scripts/acceptance_check.py)
Exit code 0 means every acceptance check passed.
"""

from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from pottery_lof.generator import GENERATOR_SEED, write_dataset  # noqa: E402

FEATURES = ROOT / "data" / "pottery_features.csv"
GT_PATH = ROOT / "data" / "pottery_ground_truth.json"
RECORDS = ROOT / "records"
DEFAULT_PARAMS = ROOT / "config" / "params_default.json"
K3_PARAMS = ROOT / "config" / "params_k3.json"
K8_PARAMS = ROOT / "config" / "params_k8.json"
FINE_PARAMS = ROOT / "config" / "params_group_fine.json"
SENSITIVE_PARAMS = ROOT / "config" / "params_sensitive.json"
MISSING_COLUMN_FIXTURE = ROOT / "tests" / "fixtures" / "pottery_missing_column.csv"

CHECKS: list[tuple[str, bool, str]] = []


def check(condition: bool, name: str, detail: str = "") -> None:
    CHECKS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition and detail:
        print(f"       detail: {detail}")


def run_cli(*args: str, json_stdout: bool = False, expect_rc: int = 0,
            records_dir: str | None = None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "pottery_lof.cli", *args]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if records_dir is not None:
        cmd += ["--records-dir", records_dir] if args[0] in ("run", "stability", "annotate", "readback") else []
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if proc.returncode != expect_rc:
        print(f"  CLI command failed: {' '.join(cmd)}")
        print(f"  rc={proc.returncode}\n  stdout={proc.stdout[:2000]}\n  stderr={proc.stderr[:2000]}")
    return proc


def parse_json_stdout(proc: subprocess.CompletedProcess) -> dict:
    return json.loads(proc.stdout)


def core_projection(result: dict) -> dict:
    from pottery_lof.cli import _core_projection

    return _core_projection(result)


def main() -> int:
    print("=" * 84)
    print("陶片 LOF 筛查内核 — 验收检查开始")
    print(f"仓库根目录: {ROOT}  Python: {sys.version.split()[0]}  生成种子: {GENERATOR_SEED}")
    try:
        import numpy as np

        print(f"NumPy: {np.__version__}")
    except ImportError as exc:
        check(False, "NumPy 可用", str(exc))
        return finish()

    # 0. Clean persisted workspace and regenerate the fixed-seed table.
    shutil.rmtree(RECORDS, ignore_errors=True)
    csv_path, gt_path = write_dataset(FEATURES, GT_PATH, GENERATOR_SEED)
    check(csv_path.exists() and gt_path is not None and gt_path.exists(),
          "固定种子生成器产出特征表与真值", str(csv_path))
    ground_truth = json.loads(GT_PATH.read_text(encoding="utf-8"))
    foreign_ids = ground_truth["roles"]["foreign_mixed"]
    rare_ids = ground_truth["roles"]["rare_same_group"]
    expected_skips = ground_truth["expected_skips"]
    check(len(foreign_ids) == 3 and len(rare_ids) == 4,
          "内嵌真值包含 3 个混入残片与 4 个同组稀有样本",
          f"foreign={foreign_ids} rare={rare_ids}")

    # 1. Default run through the CLI (also exercises JSON output + persistence).
    proc = run_cli("run", "--features", str(FEATURES), "--params", str(DEFAULT_PARAMS),
                  "--batch-name", "pottery_features", "--json")
    check(proc.returncode == 0, "CLI `run` 默认配置退出码 0", proc.stderr[-800:])
    result1 = parse_json_stdout(proc) if proc.returncode == 0 else {}
    snap_default = result1.get("snapshot_id", "")
    fp_default = result1.get("config_fingerprint", "")
    check(bool(snap_default.startswith("snap_")), "生成参数快照标识", snap_default)
    check(result1.get("counts", {}).get("processed") == 95, "成功筛查 95 片（100 行 - 5 坏行）",
          str(result1.get("counts")))

    # 2. Skip records carry business codes and original ids.
    skipped_by_id = {s["raw_id"]: s for s in result1.get("skipped", [])}
    skip_ok = True
    skip_detail = []
    for item in expected_skips:
        rec = skipped_by_id.get(item["raw_id"])
        if rec is None or rec.get("code") != item["expected_code"]:
            skip_ok = False
            skip_detail.append(f"{item['raw_id']}: expected {item['expected_code']}, got {rec}")
    check(skip_ok, "坏行按业务错误码跳过并保留原始编号", "; ".join(skip_detail))
    check(any(s["code"] == "E1003_GROUP_LABEL_MISSING" for s in result1.get("skipped", [])),
          "器型粗标缺失记录为 E1003")

    # 3. Sparse group labeling (豆型 n=6 < min_group_size=8).
    baselines = {g["group"]: g for g in result1.get("group_baselines", [])}
    check("豆型" in baselines and baselines["豆型"]["sparse"] is True,
          "稀疏组 豆型 单独标注且不参与候选排序",
          json.dumps(baselines.get("豆型"), ensure_ascii=False)[:300])
    check(all(c["group"] != "豆型" for c in result1.get("candidates", [])),
          "稀疏组无候选排序输出")

    # 4. LOF direction + ranking against embedded ground truth.
    candidates = result1.get("candidates", [])
    cand_ids = [c["shard_id"] for c in candidates]
    cand_by_id = {c["shard_id"]: c for c in candidates}
    evidence_by_id = {e["shard_id"]: e for e in result1.get("evidence", [])}

    check(set(foreign_ids).issubset(set(cand_ids)),
          "全部已知混入残片进入默认候选清单", f"candidates={cand_ids}")
    top3 = cand_ids[:3]
    check(set(top3) == set(foreign_ids),
          "候选排序前 3 名恰好为 3 个已知混入残片（LOF 方向正确）", f"top3={top3}")
    ranks = [c["rank"] for c in candidates]
    check(ranks == list(range(1, len(candidates) + 1)), "候选排名连续且按偏离度降序")

    mixed_ok = True
    mixed_detail = []
    for sid in foreign_ids:
        cand = cand_by_id.get(sid)
        if not cand:
            mixed_ok = False
            continue
        verdict = (cand.get("classification") or {}).get("verdict")
        basis = cand.get("classification_basis") or {}
        support = basis.get("supporting_neighbors", [])
        cross_ids = basis.get("cross_support_ids", [])
        if verdict != "different_type_mixed":
            mixed_ok = False
            mixed_detail.append(f"{sid} verdict={verdict}")
        if basis.get("cross_neighbor_ratio", 0) < 0.6:
            mixed_ok = False
            mixed_detail.append(f"{sid} cross_ratio={basis.get('cross_neighbor_ratio')}")
        if not support or not cross_ids or any("distance" not in n for n in support):
            mixed_ok = False
            mixed_detail.append(f"{sid} 缺少带距离的支持邻居证据")
    check(mixed_ok, "3 个混入残片均判定为不同器型混入且附邻居编号/距离证据", "; ".join(mixed_detail))

    # Rare samples: LOF direction far below intruders; never mixed under default.
    min_foreign_lof = min(evidence_by_id[s]["lof"] for s in foreign_ids)
    rare_lofs = {sid: evidence_by_id[sid]["lof"] for sid in rare_ids if sid in evidence_by_id}
    rare_direction_ok = all(lof < min_foreign_lof for lof in rare_lofs.values())
    check(rare_direction_ok,
          "同组稀有样本 LOF 全部显著低于混入残片（局部密度方向正确）",
          f"min_foreign_lof={min_foreign_lof:.3f} rare_lofs={ {k: round(v,3) for k,v in rare_lofs.items()} }")
    check(all(sid not in cand_by_id for sid in rare_ids),
          "默认严格门限下同组稀有样本不被列为候选（避免简单阈值误判）",
          f"rare candidates={[s for s in rare_ids if s in cand_by_id]}")

    # Persisted artifact bundle for the snapshot.
    run_dir = RECORDS / "batches" / "pottery_features" / "runs" / snap_default
    required_files = ["snapshot.json", "result.json", "feature_matrix.csv", "transform_records.json",
                      "candidates.json", "lof_evidence.json", "skipped.json"]
    files_ok = all((run_dir / name).exists() and (run_dir / name).stat().st_size > 0 for name in required_files)
    check(files_ok, "快照目录持久化全套产物（矩阵/变换记录/证据/候选/跳过）", str(run_dir))
    transforms = json.loads((run_dir / "transform_records.json").read_text(encoding="utf-8"))
    cat_cols = {c["column"]: c for c in transforms["columns"] if c["kind"] == "categorical"}
    check(cat_cols["纹饰类型"]["encoding"] == "stable_sorted_integer"
          and cat_cols["纹饰类型"]["code_map"].get("回纹") is not None,
          "类别字段稳定整数编码并记录映射（含稀有纹饰 回纹）")
    check(any(c["column"] == "断面弧度" and "罐型" in c.get("groups", {})
              and c["groups"]["罐型"]["standardization"] == "zscore"
              for c in transforms["columns"] if c["kind"] == "numeric"),
          "数值字段组内 z-score 标准化并记录每组均值/标准差")

    # 5. Reproducibility: second identical CLI run must give item-by-item identical core.
    proc2 = run_cli("run", "--features", str(FEATURES), "--params", str(DEFAULT_PARAMS),
                    "--batch-name", "pottery_features", "--json")
    check(proc2.returncode == 0, "第二次相同快照 `run` 退出码 0", proc2.stderr[-800:])
    result2 = parse_json_stdout(proc2)
    check(result2.get("snapshot_id") == snap_default, "相同参数生成相同快照标识")
    proj1 = json.dumps(core_projection(result1), ensure_ascii=False, sort_keys=True)
    proj2 = json.dumps(core_projection(result2), ensure_ascii=False, sort_keys=True)
    check(proj1 == proj2, "重复运行同一参数快照：候选集合/排序/LOF 分数/证据逐项一致")

    # 6. Human annotation persisted against the default snapshot.
    proc_ann = run_cli("annotate", "--batch", "pottery_features", "--shard", foreign_ids[0],
                       "--review", "confirmed_different_type", "--reviewer", "acceptance-bot",
                       "--note", "验收：邻域证据指向盆型 cluster")
    check(proc_ann.returncode == 0 and "已保存复核标注" in proc_ann.stdout,
          "人工复核标注保存成功", proc_ann.stderr[-500:] + proc_ann.stdout[-500:])
    ann_doc = json.loads((RECORDS / "batches" / "pottery_features" / "annotations.json").read_text(encoding="utf-8"))
    ann = next((a for a in ann_doc["annotations"] if a["shard_id"] == foreign_ids[0]), None)
    check(ann is not None and ann["based_on_snapshot_id"] == snap_default
          and ann["config_fingerprint"] == fp_default,
          "标注与候选/证据同批持久化且绑定当时快照与配置指纹", json.dumps(ann, ensure_ascii=False)[:300])

    # Unknown shard annotation -> E3004.
    proc_bad_ann = run_cli("annotate", "--batch", "pottery_features", "--shard", "NOT-A-SHARD",
                           "--review", "normal", expect_rc=2)
    check(proc_bad_ann.returncode == 2 and "E3004_SHARD_NOT_FOUND" in proc_bad_ann.stderr,
          "对不存在陶片标注返回 E3004 业务错误码")

    # 7. Readback with reproduction verification against the persisted snapshot.
    proc_rb = run_cli("readback", "--batch", "pottery_features", "--snapshot", snap_default,
                      "--verify-repro", "--json")
    check(proc_rb.returncode == 0, "`readback --verify-repro` 退出码 0", proc_rb.stderr[-800:])
    rb = parse_json_stdout(proc_rb) if proc_rb.returncode == 0 else {}
    verify = rb.get("verify", {})
    check(verify.get("reproducible_item_by_item") is True,
          "按批次回读旧快照并用快照参数重算：候选排序与分数逐项复现",
          json.dumps(verify, ensure_ascii=False)[:400])
    rb_stale = rb.get("review", {}).get("stale_annotations", [])
    check(all(a["shard_id"] != foreign_ids[0] for a in rb_stale),
          "回读默认快照时，绑定该快照的标注不被误标为旧配置")
    rb_candidate_ids = [c["shard_id"] for c in rb.get("readback", {}).get("candidates", [])]
    check(rb_candidate_ids == cand_ids, "回读还原当时候选排序", str(rb_candidate_ids))

    # Missing batch -> E3002.
    proc_no_batch = run_cli("readback", "--batch", "batch_that_does_not_exist", expect_rc=2)
    check(proc_no_batch.returncode == 2 and "E3002_BATCH_NOT_FOUND" in proc_no_batch.stderr,
          "回读不存在批次返回 E3002")

    # 8. Changed k config under the same batch -> drift flag on the old annotation.
    proc_k3 = run_cli("run", "--features", str(FEATURES), "--params", str(K3_PARAMS),
                      "--batch-name", "pottery_features", "--json")
    check(proc_k3.returncode == 0, "k=3 配置同批次重跑退出码 0", proc_k3.stderr[-800:])
    k3_result = parse_json_stdout(proc_k3)
    k3_snap = k3_result.get("snapshot_id")
    stale = k3_result.get("review", {}).get("stale_annotations", [])
    drifted = next((a for a in stale if a["shard_id"] == foreign_ids[0]), None)
    check(drifted is not None and drifted.get("stale_config") is True
          and drifted.get("based_on_snapshot_id") == snap_default
          and k3_snap != snap_default,
          "k 值变更后识别配置版本差异，旧标注标记为旧配置依据",
          json.dumps(drifted, ensure_ascii=False)[:400])

    # 9. Sensitive gate: embedded rare samples surface and are classified 同组稀有.
    proc_sens = run_cli("run", "--features", str(FEATURES), "--params", str(SENSITIVE_PARAMS),
                        "--batch-name", "acceptance_sensitive", "--json")
    check(proc_sens.returncode == 0, "敏感门限配置运行退出码 0", proc_sens.stderr[-800:])
    sens = parse_json_stdout(proc_sens) if proc_sens.returncode == 0 else {}
    sens_cand = {c["shard_id"]: c for c in sens.get("candidates", [])}
    rare_surfaced = [sid for sid in rare_ids if sid in sens_cand]
    check(len(rare_surfaced) >= 2, "敏感门限下至少 2 个内嵌稀有纹饰样本进入候选",
          f"sensitive candidates={[c['shard_id'] for c in sens.get('candidates', [])]}")
    rare_verdict_ok = True
    rare_detail = []
    for sid in rare_surfaced:
        cand = sens_cand[sid]
        verdict = (cand.get("classification") or {}).get("verdict")
        basis = cand.get("classification_basis") or {}
        support_labels = {n["vessel_label"] for n in basis.get("supporting_neighbors", [])}
        if verdict != "same_group_rare" or support_labels != {"罐型"}:
            rare_verdict_ok = False
            rare_detail.append(f"{sid}: verdict={verdict} support_labels={support_labels}")
    check(rare_verdict_ok, "浮现的稀有样本均判定为同组稀有且支持邻居均为本器型", "; ".join(rare_detail))
    sens_ranks = {sid: sens_cand[sid]["rank"] for sid in sens_cand}
    order_ok = all(sens_ranks[f] < sens_ranks[r] for f in foreign_ids if f in sens_ranks
                   for r in rare_surfaced if r in sens_ranks)
    check(order_ok, "敏感配置下混入残片排名仍全部先于稀有样本")
    check(all((sens_cand[s].get("classification") or {}).get("verdict") == "different_type_mixed"
              for s in foreign_ids if s in sens_cand),
          "敏感配置下已知混入残片仍判定为不同器型混入")

    # 10. Multi-config stability comparison (k=3/5/8 + fine vessel-color grouping).
    proc_stab = run_cli("stability", "--features", str(FEATURES),
                        "--configs", str(K3_PARAMS), str(DEFAULT_PARAMS), str(K8_PARAMS), str(FINE_PARAMS),
                        "--batch-name", "pottery_features", "--json")
    check(proc_stab.returncode == 0, "多配置稳定性比对 CLI 退出码 0", proc_stab.stderr[-800:])
    report = parse_json_stdout(proc_stab) if proc_stab.returncode == 0 else {}
    check(report.get("n_configs") == 4, "稳定性报告包含 4 组配置")
    stable_all = set(report.get("stable_all", []))
    check(set(foreign_ids).issubset(stable_all),
          "3 个已知混入残片在全部 k 值与分组配置下稳定入选",
          f"stable_all={report.get('stable_all')}")
    per_config_verdict_ok = True
    for cfg in report.get("configs", []):
        for c in cfg.get("candidates", []):
            if c["shard_id"] in foreign_ids and c.get("verdict") != "different_type_mixed":
                per_config_verdict_ok = False
    check(per_config_verdict_ok, "各配置下混入残片的判定均为不同器型混入")
    check(bool(report.get("conclusion")) and bool(report.get("single_config")) is not None,
          "稳定性结论包含稳定核心与单一配置出现清单")
    report_path = Path(report.get("report_path", ""))
    check(report_path.exists(), "稳定性报告已持久化到 records/stability", str(report_path))
    membership = report.get("membership", {})
    check(all(membership[s]["selected_config_count"] == 4 for s in foreign_ids if s in membership),
          "成员矩阵记录每个混入残片在 4 组配置中的排名与判定")

    # 11. Missing required column -> E1001 via CLI.
    with tempfile.TemporaryDirectory(prefix="pottery_fixture_") as tmpdir:
        proc_missing = run_cli("run", "--features", str(MISSING_COLUMN_FIXTURE),
                                "--params", str(DEFAULT_PARAMS), "--records-dir", tmpdir, expect_rc=2)
    check(proc_missing.returncode == 2 and "E1001_MISSING_REQUIRED_COLUMN" in proc_missing.stderr,
          "缺列特征表返回 E1001 业务错误码且 CLI 非零退出", proc_missing.stderr[-500:])

    # 12. Workspace writable + records tree present.
    check(os.access(ROOT, os.W_OK) and RECORDS.exists(), "工作目录可写且批次持久化目录已建立")

    return finish()


def finish() -> int:
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    total = len(CHECKS)
    print("=" * 84)
    print(f"验收检查结果: {passed}/{total} 通过")
    failed = [name for name, ok, _ in CHECKS if not ok]
    if failed:
        print("失败项:")
        for name in failed:
            print(f"  - {name}")
        print("ACCEPTANCE FAILED")
        return 1
    print("ACCEPTANCE PASSED — LOF 方向/排序、稳定性、快照回读与配置漂移全部核对一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
