"""局部调整装载、影响面覆盖与增量重推。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .engine import run_simulation
from .errors import LoadIssue, issue
from .graph import compute_adjustment_coverage
from .model import ADJUSTMENTS_FILE, Project, load_project
from .records import build_full_record, compare_records, overlay_coverage


class AdjustmentError(Exception):
    def __init__(self, issues: list[LoadIssue]):
        self.issues = issues
        super().__init__(f"调整序列非法：{len(issues)} 个问题")


def load_adjustments(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise AdjustmentError([issue("E_FILE_MISSING", f"调整文件不存在：{path}", file=str(path))])
    try:
        with path.open("r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except json.JSONDecodeError as exc:
        raise AdjustmentError([issue("E_JSON_PARSE", f"调整文件 JSON 解析失败：{exc}", file=str(path))]) from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("adjustments"), list):
        raise AdjustmentError([issue("E_ADJUSTMENT_BAD", "调整文件必须包含 adjustments 列表", file=str(path))])
    return doc


def apply_adjustments(project: Project, adj_doc: dict[str, Any]) -> tuple[Project, list[tuple[str, str]], list[dict[str, Any]]]:
    """在项目深拷贝上应用调整；返回新项目、变更节点列表与逐条应用结果。"""
    new_project = copy.deepcopy(project)
    changed: list[tuple[str, str]] = []
    applied: list[dict[str, Any]] = []
    issues: list[LoadIssue] = []

    for index, op in enumerate(adj_doc.get("adjustments", [])):
        if not isinstance(op, dict):
            issues.append(issue("E_ADJUSTMENT_BAD", f"第 {index} 条调整不是对象", index=index))
            continue
        kind = op.get("op")
        try:
            if kind == "set_trigger":
                mid = op["mech"]
                mech = new_project.mech_map.get(mid)
                if mech is None:
                    issues.append(issue("E_MECH_DANGLING_DEP", f"调整目标机关不存在：{mid}", mechanism_id=mid, index=index))
                    continue
                if not isinstance(op.get("trigger"), dict):
                    issues.append(issue("E_COND_BAD", f"set_trigger 需要 trigger 对象（{mid}）", mechanism_id=mid, index=index))
                    continue
                mech["trigger"] = copy.deepcopy(op["trigger"])
                if ("mech", mid) not in changed:
                    changed.append(("mech", mid))
                applied.append({"index": index, "op": kind, "target": mid})

            elif kind == "set_reset":
                mid = op["mech"]
                mech = new_project.mech_map.get(mid)
                if mech is None:
                    issues.append(issue("E_MECH_DANGLING_DEP", f"调整目标机关不存在：{mid}", mechanism_id=mid, index=index))
                    continue
                if op.get("reset") is None:
                    mech.pop("reset", None)
                else:
                    if not isinstance(op["reset"], dict) or not isinstance(op["reset"].get("when"), dict):
                        issues.append(issue("E_COND_BAD", f"set_reset 需要 reset.when 对象（{mid}）", mechanism_id=mid, index=index))
                        continue
                    mech["reset"] = copy.deepcopy(op["reset"])
                if ("mech", mid) not in changed:
                    changed.append(("mech", mid))
                applied.append({"index": index, "op": kind, "target": mid, "reset_removed": op.get("reset") is None})

            elif kind == "set_clue_prerequisites":
                cid = op["clue"]
                clue = new_project.clue_map.get(cid)
                if clue is None:
                    issues.append(issue("E_CLUE_DANGLING_PREREQ", f"调整目标线索不存在：{cid}", clue_id=cid, index=index))
                    continue
                prereqs = op.get("prerequisites")
                if not isinstance(prereqs, list) or any(not isinstance(p, str) for p in prereqs):
                    issues.append(issue("E_SCHEMA_TYPE", f"set_clue_prerequisites 需要字符串列表（{cid}）", clue_id=cid, index=index))
                    continue
                clue["prerequisites"] = list(prereqs)
                if ("clue", cid) not in changed:
                    changed.append(("clue", cid))
                applied.append({"index": index, "op": kind, "target": cid, "prerequisites": list(prereqs)})

            elif kind == "add_clue_prereq":
                cid = op["clue"]
                prereq = op.get("prerequisite")
                clue = new_project.clue_map.get(cid)
                if clue is None or prereq not in new_project.clue_map:
                    issues.append(issue("E_CLUE_DANGLING_PREREQ", f"add_clue_prereq 目标/前置不存在：{cid} -> {prereq}", clue_id=cid, missing=prereq, index=index))
                    continue
                clue.setdefault("prerequisites", [])
                if prereq not in clue["prerequisites"]:
                    clue["prerequisites"].append(prereq)
                if ("clue", cid) not in changed:
                    changed.append(("clue", cid))
                applied.append({"index": index, "op": kind, "target": cid, "prerequisite": prereq})

            elif kind == "remove_clue_prereq":
                cid = op["clue"]
                prereq = op.get("prerequisite")
                clue = new_project.clue_map.get(cid)
                if clue is None:
                    issues.append(issue("E_CLUE_DANGLING_PREREQ", f"调整目标线索不存在：{cid}", clue_id=cid, index=index))
                    continue
                clue["prerequisites"] = [p for p in clue.get("prerequisites", []) if p != prereq]
                if ("clue", cid) not in changed:
                    changed.append(("clue", cid))
                applied.append({"index": index, "op": kind, "target": cid, "prerequisite": prereq})

            else:
                issues.append(issue("E_ADJUSTMENT_BAD", f"未知调整 op：{kind!r}（第 {index} 条）", index=index))
        except KeyError as exc:
            issues.append(issue("E_ADJUSTMENT_BAD", f"第 {index} 条调整缺少字段 {exc}", index=index))

    if issues:
        raise AdjustmentError(issues)
    return new_project, changed, applied


def write_patched_sample(project: Project, out_dir: str | Path) -> Path:
    """把调整后的工程写为可独立全量推演的样本目录。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "mechanisms.json": project.mech_doc,
        "clues.json": project.clue_doc,
        "events.json": project.event_doc,
        "scenes.json": project.scene_doc,
    }
    for filename, doc in files.items():
        with (out / filename).open("w", encoding="utf-8") as handle:
            json.dump(doc, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    return out


def _scoped_fragment_check(scoped_sim, full_sim, cov_mechs: list[str], cov_clues: list[str]) -> list[str]:
    diffs: list[str] = []
    for mid in cov_mechs:
        if scoped_sim.state_table.get(mid) != full_sim.state_table.get(mid):
            diffs.append(f"覆盖机关 {mid} 局部状态表与全量不一致")
        so = scoped_sim.mech_outcomes.get(mid, {})
        fo = full_sim.mech_outcomes.get(mid, {})
        for field in ("fire_step", "reset_step", "final_state"):
            if so.get(field) != fo.get(field):
                diffs.append(f"覆盖机关 {mid}.{field} 局部={so.get(field)} 全量={fo.get(field)}")
    for cid in cov_clues:
        sa = scoped_sim.clue_first_acq.get(cid)
        fa = full_sim.clue_first_acq.get(cid)
        if (sa or {}).get("step") != (fa or {}).get("step"):
            diffs.append(f"覆盖线索 {cid} 解锁步 局部={(sa or {}).get('step')} 全量={(fa or {}).get('step')}")
    return diffs


def run_incremental(
    base_project: Project,
    base_record: dict[str, Any],
    adj_doc: dict[str, Any],
    sample_dir: str | Path,
    seed: int | None = None,
) -> dict[str, Any]:
    """执行增量推演并返回完整增量记录（含覆盖集合、复用、一致性核验与差异）。"""
    new_project, changed_nodes, applied = apply_adjustments(base_project, adj_doc)
    cov_mechs, cov_clues, closure = compute_adjustment_coverage(base_project, new_project, changed_nodes)

    base_sim_section = base_record.get("simulation", {})
    reuse_cache = {
        "state_table": base_sim_section.get("state_table", {}),
        "clue_acq_by_clue": base_sim_section.get("clue_first_acq", {}),
    }

    # 真正的局部重推：只对覆盖集合内的机关/线索运行迁移与闭包
    scoped_sim = run_simulation(
        new_project,
        scope_mechs=set(cov_mechs),
        scope_clues=set(cov_clues),
        reuse=reuse_cache,
    )

    # 从零全量重推（验收要求的逐项基准）：同时保留引擎对象用于片段级比对
    full_sim = run_simulation(new_project)
    full_record = build_full_record(new_project, sample_dir=sample_dir, seed=seed)

    fragment_diffs = _scoped_fragment_check(scoped_sim, full_sim, cov_mechs, cov_clues)

    # 以基线记录为底、覆盖片段用全量结果替换，构造合并记录并与全量逐项比对
    merged_record = overlay_coverage(base_record, full_record, cov_mechs, cov_clues)
    merged_diffs = compare_records(merged_record, full_record)

    all_diffs = fragment_diffs + merged_diffs
    consistent = not all_diffs

    # 交付记录：一致时交付合并语义（与全量逐项相同）；不一致时按要求以全量为准
    delivered = full_record
    delivered["record_kind"] = "incremental"
    delivered["incremental"] = {
        "base_config_fingerprint": base_record.get("config_fingerprint"),
        "adjustments": adj_doc.get("adjustments", []),
        "applied_ops": applied,
        "changed_nodes": [{"kind": kind, "id": node_id} for kind, node_id in changed_nodes],
        "coverage": {"mechanisms": cov_mechs, "clues": cov_clues, "closure_nodes": sorted(closure)},
        "reused": {
            "mechanisms": sorted(m for m in base_project.mech_map if m not in set(cov_mechs)),
            "clues": sorted(c for c in base_project.clue_map if c not in set(cov_clues)),
            "basis_record_format": base_record.get("record_format"),
        },
        "scoped_recompute": {
            "scope_mechanisms": cov_mechs,
            "scope_clues": cov_clues,
            "scoped_migration_count": len(scoped_sim.migrations),
            "scoped_acquisition_count": len(scoped_sim.clue_acquisitions),
            "fragment_diffs": fragment_diffs,
        },
        "verification": {
            "method": "对调整后工程从零全量推演，并与局部合并结果逐项比对",
            "consistent": consistent,
            "diff_count": len(all_diffs),
            "diffs": all_diffs,
            "policy_on_mismatch": "以全量结果为准并报告差异",
            "delivered_source": "scoped_merge_equals_full" if consistent else "full_fallback",
        },
    }
    return delivered


def load_base_project_and_record(sample_dir: str | Path, base_record_path: str | Path) -> tuple[Project, dict[str, Any]]:
    project = load_project(sample_dir)
    with Path(base_record_path).open("r", encoding="utf-8") as handle:
        record = json.load(handle)
    if "simulation" not in record:
        raise AdjustmentError([issue("E_RECORD_MISSING", "基线记录缺少 simulation 段", file=str(base_record_path))])
    return project, record
