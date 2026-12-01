"""端到端编排：生成数据 -> 构建关联 -> Torch 压缩 -> 独立参考核对 -> 报告。"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from . import REPORT_SCHEMA
from .builder import build_associations
from .generator import (
    GeneratorConfig,
    content_fingerprint,
    generate_survey,
    verify_data_dir,
    write_dataset,
)
from .metrics import continuity_metrics, row_length_distribution, truncation_summary
from .operator import compress_associations
from . import reference
from .report import (
    format_summary,
    write_all_artifacts,
    write_json,
)


def build_row_table(associations: Any, compression: Any) -> list[dict[str, Any]]:
    """组装逐行账本视图（含截断/平局统计）。"""

    tie_counts: dict[int, int] = {}
    for decision in compression.tie_decisions:
        row = int(decision["row"])
        tie_counts[row] = tie_counts.get(row, 0) + 1

    table: list[dict[str, Any]] = []
    for row in range(int(associations.n_features)):
        cand_count = int(associations.row_counts[row])
        kept_count = int(compression.kept_counts[row])
        table.append(
            {
                "row": row,
                "feature_id": int(associations.feature_id[row]),
                "feature_code": str(associations.feature_code[row]),
                "keep_k": int(associations.row_topk[row]),
                "cand_count": cand_count,
                "kept_count": kept_count,
                "dropped_count": cand_count - kept_count,
                "offset_start": int(compression.offsets[row]),
                "offset_end": int(compression.offsets[row + 1]),
                "truncated": bool(cand_count - kept_count > 0),
                "tie_group_count": int(tie_counts.get(row, 0)),
            }
        )
    return table


def run_pipeline(
    *,
    config: GeneratorConfig | None = None,
    seed: int | None = None,
    data_dir: str | os.PathLike[str] = "data",
    out_dir: str | os.PathLike[str] = "outputs",
    write: bool = True,
    print_summary: bool = True,
) -> dict[str, Any]:
    """运行完整确定性管线并返回结构化报告。"""

    if config is None:
        config = GeneratorConfig(seed=int(seed) if seed is not None else GeneratorConfig().seed)
    data_directory = os.path.abspath(os.fspath(data_dir))
    out_directory = os.path.abspath(os.fspath(out_dir))
    if write:
        os.makedirs(data_directory, exist_ok=True)
        os.makedirs(out_directory, exist_ok=True)

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": config.to_dict(),
        "data_dir": data_directory,
        "out_dir": out_directory,
    }

    # 1) 固定种子生成 + 指纹落盘/复算
    dataset = generate_survey(config)
    if write:
        fingerprint = write_dataset(dataset, data_directory)
        fingerprint_verify = verify_data_dir(data_directory)
    else:
        fingerprint = content_fingerprint(dataset)
        fingerprint_verify = {"ok": True, "fingerprint": fingerprint["fingerprint"]}
    report["generator_fingerprint"] = fingerprint
    report["fingerprint_verify"] = fingerprint_verify
    report["input"] = {
        "n_features": dataset.n_features,
        "n_frames": dataset.n_frames,
        "n_observations": dataset.n_observations,
        "n_candidates": dataset.n_candidates,
    }

    # 2) 构建按地物行组织的候选关联（E_REF 校验）
    build_result = build_associations(dataset)
    report["build_diagnostics"] = [item.to_dict() for item in build_result.diagnostics]
    if not build_result.ok or build_result.associations is None:
        report["overall_ok"] = False
        report["error_code"] = build_result.error_code
        if write:
            write_json(os.path.join(out_directory, "build_report.json"), report)
        if print_summary:
            print(format_summary(report))
        return report
    associations = build_result.associations

    # 3) Torch 段内排序 + TopK + 偏移账本 + Scatter 压缩
    compression = compress_associations(associations)
    report["operator_diagnostics"] = [item.to_dict() for item in compression.diagnostics]

    row_table = build_row_table(associations, compression) if compression.ok else []
    report["row_table"] = row_table
    report["tie_decisions"] = compression.tie_decisions
    report["offset_ledger"] = {
        "offsets": None if compression.offsets is None else compression.offsets.tolist(),
        "check": compression.ledger_check,
    }
    report["layout_validation"] = compression.validation

    # 4) 统计指标
    if compression.ok:
        distribution = row_length_distribution(associations.row_counts)
        continuity = continuity_metrics(associations, compression)
        totals = truncation_summary(row_table)
    else:
        distribution = row_length_distribution(associations.row_counts)
        continuity = {}
        totals = truncation_summary([
            {"cand_count": int(associations.row_counts[r]), "kept_count": 0,
             "dropped_count": int(associations.row_counts[r]), "keep_k": int(associations.row_topk[r]),
             "feature_id": int(associations.feature_id[r]), "row": r}
            for r in range(associations.n_features)
        ])
    report["row_length_distribution"] = distribution
    report["continuity"] = continuity
    report["totals"] = totals

    # 5) 产物落盘 + 独立参考核算交叉验证
    reference_check: dict[str, Any]
    if compression.ok and write:
        artifacts = write_all_artifacts(
            out_directory,
            compression=compression,
            row_table=row_table,
            selection=compression.selection,
            tie_decisions=compression.tie_decisions,
        )
        report["artifacts"] = artifacts
        reference_check = reference.verify_dirs(data_directory, out_directory)
        reference.write_reference_report(
            os.path.join(out_directory, "reference_check.json"), reference_check
        )
        write_json(os.path.join(out_directory, "continuity_metrics.json"), continuity)
        write_json(os.path.join(out_directory, "row_length_distribution.json"), distribution)
    elif compression.ok:
        ref_result = reference.compute_reference(
            feature_id=dataset.feature_id,
            cand_fid=dataset.cand_fid,
            cand_oid=dataset.cand_oid,
            cand_conf=dataset.cand_conf,
            obs_id=dataset.obs_id,
            obs_frame=dataset.obs_frame,
            frame_id=dataset.frame_id,
            frame_time=dataset.frame_time,
            row_topk=dataset.row_topk,
        )
        check = reference.compare_results(
            ref_result,
            compression.offsets,
            compression.comp_oid,
            comp_frame=compression.comp_frame,
            comp_conf=compression.comp_conf,
            comp_time=compression.comp_time,
            comp_row=compression.comp_row,
        )
        reference_check = check.to_dict()
    else:
        reference_check = {
            "ok": False,
            "rows_checked": 0,
            "records_checked": 0,
            "first_mismatch": None,
            "error": compression.error_code,
        }
    report["reference_check"] = reference_check

    overall_ok = bool(
        fingerprint_verify.get("ok")
        and build_result.ok
        and compression.ok
        and reference_check.get("ok")
    )
    report["overall_ok"] = overall_ok
    if not compression.ok:
        report["error_code"] = compression.error_code
    elif not reference_check.get("ok"):
        report["error_code"] = "E_REFERENCE"

    if write:
        write_json(os.path.join(out_directory, "build_report.json"), report)
    if print_summary:
        print(format_summary(report))
    return report
