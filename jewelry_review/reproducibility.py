"""固定种子下重复执行“合成 + 候选 + 裁决 + 配对”全流程并逐项核对一致性。

两次完整运行分别落在 ``outputs/consistency/runs/run_a`` 与 ``run_b``
（各自独立 data/ 与 outputs/），比对：
1. 全部落盘文件的相对路径与 SHA-256；
2. 候选标识顺序与候选字段；
3. 每个候选的接受/拒绝判定与主理由编号；
4. 每个候选的全部拒绝理由编号；
5. 偏好配对关系（pair_id、组、选中/落选）。
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .config import ensure_dir, resolve_path
from .io_utils import read_json, sha256_file, write_json


def _workspace_config(base_cfg: Dict[str, Any], root: Path) -> Dict[str, Any]:
    cfg = copy.deepcopy(base_cfg)
    cfg["_repo_root"] = str(root)
    cfg["_config_path"] = base_cfg["_config_path"]
    cfg["paths"] = {
        "image_dir": str(root / "data" / "images"),
        "ground_truth_dir": str(root / "data" / "ground_truth"),
        "reference_dir": str(root / "data" / "reference"),
        "output_dir": str(root / "outputs"),
    }
    return cfg


def run_workspace(base_cfg: Dict[str, Any], root: str | Path) -> Dict[str, Any]:
    """在独立工作区根目录执行一次完整流程（合成 + 复检 + 配对 + 落盘）。"""
    from .pipeline import run_pipeline
    from .synthesis import generate_dataset

    root = ensure_dir(root)
    cfg = _workspace_config(base_cfg, root)
    records = generate_dataset(cfg)
    bundle = run_pipeline(cfg, consistency=None)
    return {"root": str(root), "records": records, "bundle": bundle}


def _collect_files(root: Path) -> Dict[str, str]:
    files: Dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = sha256_file(path)
    return files


def _compare_string_lists(name: str, list_a: List[str], list_b: List[str], limit: int = 50) -> Dict[str, Any]:
    set_a, set_b = set(list_a), set(list_b)
    order_match = list_a == list_b
    only_a = [x for x in list_a if x not in set_b][:limit]
    only_b = [x for x in list_b if x not in set_a][:limit]
    match = order_match and not only_a and not only_b
    return {
        "dimension": name,
        "match": match,
        "count_a": len(list_a),
        "count_b": len(list_b),
        "order_identical": order_match,
        "only_in_run_a": only_a,
        "only_in_run_b": only_b,
    }


def verify_reproducibility(cfg: Dict[str, Any]) -> Dict[str, Any]:
    consistency_dir = ensure_dir(resolve_path(cfg, "output_dir") / "consistency")
    runs_dir = consistency_dir / "runs"
    run_a_root = runs_dir / "run_a"
    run_b_root = runs_dir / "run_b"
    shutil.rmtree(run_a_root, ignore_errors=True)
    shutil.rmtree(run_b_root, ignore_errors=True)

    run_workspace(cfg, run_a_root)
    run_workspace(cfg, run_b_root)

    files_a = _collect_files(run_a_root)
    files_b = _collect_files(run_b_root)
    hash_mismatches = sorted(
        rel for rel in sorted(set(files_a) | set(files_b)) if files_a.get(rel) != files_b.get(rel)
    )
    file_dim = {
        "dimension": "artifact_hashes",
        "match": not hash_mismatches,
        "count_a": len(files_a),
        "count_b": len(files_b),
        "differences": hash_mismatches[:80],
    }

    cand_a = read_json(run_a_root / "outputs" / "candidates" / "candidates.json")["candidates"]
    cand_b = read_json(run_b_root / "outputs" / "candidates" / "candidates.json")["candidates"]
    candidate_ids_a = [c["candidate_id"] for c in cand_a]
    candidate_ids_b = [c["candidate_id"] for c in cand_b]
    cand_dim = _compare_string_lists("candidate_ids", candidate_ids_a, candidate_ids_b)

    cand_fields_a = {c["candidate_id"]: {k: c[k] for k in ("category", "bbox_xyxy", "confidence", "group_id", "source_profile")} for c in cand_a}
    cand_fields_b = {c["candidate_id"]: {k: c[k] for k in ("category", "bbox_xyxy", "confidence", "group_id", "source_profile")} for c in cand_b}
    field_diffs = [cid for cid in sorted(set(cand_fields_a) | set(cand_fields_b)) if cand_fields_a.get(cid) != cand_fields_b.get(cid)]
    cand_dim["field_level_differences"] = field_diffs[:50]
    cand_dim["match"] = cand_dim["match"] and not field_diffs

    adj_a = read_json(run_a_root / "outputs" / "adjudication" / "adjudications.json")["adjudications"]
    adj_b = read_json(run_b_root / "outputs" / "adjudication" / "adjudications.json")["adjudications"]
    decision_a = [f"{a['candidate_id']}:{a['decision']}:{a['primary_reason_code'] or '-'}" for a in adj_a]
    decision_b = [f"{a['candidate_id']}:{a['decision']}:{a['primary_reason_code'] or '-'}" for a in adj_b]
    decision_dim = _compare_string_lists("decisions", decision_a, decision_b)

    reasons_a = [f"{a['candidate_id']}:{'|'.join(r['reason_code'] for r in a['rejection_reasons'])}" for a in adj_a]
    reasons_b = [f"{a['candidate_id']}:{'|'.join(r['reason_code'] for r in a['rejection_reasons'])}" for a in adj_b]
    reason_dim = _compare_string_lists("rejection_reasons", reasons_a, reasons_b)

    pairs_a = read_json(run_a_root / "outputs" / "dataset" / "preference_pairs.json")["pairs"]
    pairs_b = read_json(run_b_root / "outputs" / "dataset" / "preference_pairs.json")["pairs"]
    pair_keys_a = [f"{p['pair_id']}>{p['group_id']}>{p['chosen_candidate_id']}>{p['loser_candidate_id']}" for p in pairs_a]
    pair_keys_b = [f"{p['pair_id']}>{p['group_id']}>{p['chosen_candidate_id']}>{p['loser_candidate_id']}" for p in pairs_b]
    pair_dim = _compare_string_lists("pair_relations", pair_keys_a, pair_keys_b)

    dimensions = [cand_dim, decision_dim, reason_dim, pair_dim, file_dim]
    identical = all(d["match"] for d in dimensions)
    difference_sources = _diagnose_sources(dimensions, hash_mismatches)

    report = {
        "report_name": "fixed_seed_reproducibility_check",
        "seed": int(cfg["seed"]),
        "identical": identical,
        "run_a_dir": str(run_a_root.relative_to(resolve_path(cfg, "output_dir"))),
        "run_b_dir": str(run_b_root.relative_to(resolve_path(cfg, "output_dir"))),
        "dimensions": dimensions,
        "difference_sources": difference_sources,
        "summary": {
            "candidate_count": len(candidate_ids_a),
            "adjudication_count": len(adj_a),
            "pair_count": len(pair_keys_a),
            "artifact_file_count": len(files_a),
            "hash_mismatch_count": len(hash_mismatches),
        },
    }
    write_json(consistency_dir / "consistency_report.json", report)
    (consistency_dir / "consistency_report.md").write_text(render_consistency_md(report), encoding="utf-8")
    return report


def _diagnose_sources(dimensions: List[Dict[str, Any]], hash_mismatches: List[str]) -> List[str]:
    sources: List[str] = []
    by_name = {d["dimension"]: d for d in dimensions}
    if not by_name["candidate_ids"]["match"]:
        sources.append("候选标识/字段不一致：检查候选排序键、连通域遍历或随机数源流是否在候选阶段被未固定的随机性/集合顺序污染。")
    if not by_name["decisions"]["match"]:
        sources.append("接受/拒绝判定不一致：检查规则阈值配置读取、参考框加载或候选字段在两次运行间是否变化。")
    if not by_name["rejection_reasons"]["match"]:
        sources.append("拒绝理由编号不一致：检查规则执行顺序、证据数值（IoU/置信度）计算是否存在非确定浮点或遍历顺序差异。")
    if not by_name["pair_relations"]["match"]:
        sources.append("配对关系不一致：检查证据评分排序的 tie-break（候选编号）与组内候选顺序是否稳定。")
    if hash_mismatches and all(by_name[name]["match"] for name in ("candidate_ids", "decisions", "rejection_reasons", "pair_relations")):
        sources.append(f"四个业务维度完全一致但 {len(hash_mismatches)} 个文件字节不同（如 {hash_mismatches[:3]}）：差异来自落盘层，常见原因为时间戳、字典/集合遍历顺序或 PNG 编码非确定性。")
    if not sources:
        sources.append("未发现差异来源：固定种子下候选标识、裁决、拒绝理由与配对关系逐项完全一致。")
    return sources


def render_consistency_md(report: Dict[str, Any]) -> str:
    lines = ["# 固定种子重跑一致性核对报告", ""]
    lines.append(f"- 种子：`{report['seed']}`")
    lines.append(f"- 运行 A：`outputs/{report['run_a_dir']}`")
    lines.append(f"- 运行 B：`outputs/{report['run_b_dir']}`")
    lines.append(f"- 结论：**{'完全一致 ✅' if report['identical'] else '存在差异 ❌'}**")
    lines.append("")
    lines.append("## 逐项比对")
    lines.append("")
    lines.append("| 比对维度 | 结果 | A 数量 | B 数量 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for dim in report["dimensions"]:
        note = ""
        if dim["dimension"] == "artifact_hashes":
            note = f"字节不一致文件 {len(dim['differences'])} 个"
        elif dim.get("only_in_run_a") or dim.get("only_in_run_b"):
            note = f"仅 A: {dim['only_in_run_a'][:3]}；仅 B: {dim['only_in_run_b'][:3]}"
        elif dim.get("field_level_differences"):
            note = f"字段差异候选 {len(dim['field_level_differences'])} 个"
        elif dim.get("order_identical") is False:
            note = "顺序不一致"
        lines.append(f"| `{dim['dimension']}` | {'一致' if dim['match'] else '不一致'} | {dim['count_a']} | {dim['count_b']} | {note} |")
    lines.append("")
    lines.append("## 差异来源")
    lines.append("")
    for source in report["difference_sources"]:
        lines.append(f"- {source}")
    lines.append("")
    return "\n".join(lines)
