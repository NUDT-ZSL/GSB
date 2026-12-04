"""端到端流水线：生成样本、构图、全量/增量调度、归因、报告与持久化。"""

import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from .attribution import build_attribution
from .generate import DEFAULT_SEED, generate_sample
from .graph import build_graph
from .incremental import build_compare_report, run_incremental
from .model import (
    CORE_ARTIFACTS,
    ENTITY_VIEW_DIR,
    SCHEMA_GRAPH,
    SCHEMA_SNAPSHOT,
)
from .persist import (
    canonical_json,
    diff_versions,
    next_round_dir,
    no_previous_diff,
    sha256_file,
    sha256_text,
    write_json,
    write_text,
)
from .report import render_entity_view, render_main_report
from .schedule import run_full_timeline


def run_pipeline(root=".", seed=DEFAULT_SEED):
    """在 ``root`` 下执行一轮完整流水线并持久化全部产物，返回结果摘要。"""
    root = Path(root).resolve()
    data_dir = root / "data"
    snapshots_root = root / "snapshots"
    rounds_dir = snapshots_root / "rounds"
    diagnostics_dir = root / "diagnostics"
    entity_view_dir = diagnostics_dir / "by_entity"
    for directory in (data_dir, rounds_dir, diagnostics_dir, entity_view_dir):
        directory.mkdir(parents=True, exist_ok=True)

    # 1. 固定种子样本（同时写入 data/ 作为可读输入）
    sample = generate_sample(seed)
    sample_path = data_dir / f"sample_seed_{seed}.json"
    write_json(sample_path, sample)

    # 2. 依赖图与结构诊断
    graph = build_graph(sample)
    diagnosis = graph["diagnosis"]

    # 3. 全量重算
    full_ticks = run_full_timeline(sample, graph)
    snapshots_obj = {
        "schema": SCHEMA_SNAPSHOT,
        "seed": seed,
        "tick_count": len(full_ticks),
        "ticks": full_ticks,
    }

    # 4. 增量重算 + 逐实体逐时刻比对
    inc_ticks, impact_records = run_incremental(sample, graph)
    compare = build_compare_report(
        sample, graph, full_ticks, inc_ticks, impact_records
    )

    # 5. 断裂归因与悬空来源链
    attribution = build_attribution(sample, graph, full_ticks)

    # 6. 轮次目录与版本基准
    round_dir, round_id, previous_rounds = next_round_dir(rounds_dir)
    round_dir.mkdir(parents=True, exist_ok=True)
    previous_round_dir = previous_rounds[-1] if previous_rounds else None

    content_bundle = {
        "sample": sample,
        "graph_diagnosis": diagnosis,
        "snapshots": snapshots_obj,
        "attribution": attribution,
        "compare": compare,
    }
    content_sha = sha256_text(canonical_json(content_bundle))

    # 7. 版本差异（以上一轮 snapshots 为基准）
    if previous_round_dir is not None:
        version_diff = diff_versions(
            previous_round_dir, round_id, snapshots_obj, content_sha
        )
    else:
        version_diff = no_previous_diff(round_id, content_sha)

    # 8. Markdown 诊断视图
    report_md = render_main_report(
        sample, graph, full_ticks, attribution, compare, version_diff,
        {"round_id": round_id, "content_sha256": content_sha},
    )
    entity_views = {
        entity["id"]: render_entity_view(
            entity["id"], sample, graph, full_ticks, attribution
        )
        for entity in sample["entities"]
    }

    # 9. 写入轮次产物
    write_json(round_dir / "sample.json", sample)
    write_json(round_dir / "assembly.json", {
        "schema": SCHEMA_GRAPH,
        "seed": seed,
        "assembly": diagnosis["assembly"],
    })
    write_json(round_dir / "edges.json", {
        "schema": SCHEMA_GRAPH,
        "seed": seed,
        "edges": diagnosis["edges"],
    })
    write_json(round_dir / "graph_diagnosis.json", diagnosis)
    write_json(round_dir / "snapshots.json", snapshots_obj)
    write_json(round_dir / "attribution.json", attribution)
    write_json(round_dir / "incremental_compare.json", compare)
    write_json(round_dir / "version_diff.json", version_diff)
    write_text(round_dir / "report.md", report_md)
    views_round_dir = round_dir / ENTITY_VIEW_DIR
    for entity_id, text in entity_views.items():
        write_text(views_round_dir / f"{entity_id}.md", text)
        write_text(entity_view_dir / f"{entity_id}.md", text)

    # 10. 最新诊断视图与指针
    write_text(diagnostics_dir / "diagnostic_report.md", report_md)
    write_json(snapshots_root / "version_diff_latest.json", version_diff)
    pointer = {
        "latest_round": round_id,
        "round_dir": str(round_dir.relative_to(root)),
        "seed": seed,
        "content_sha256": content_sha,
    }
    write_json(snapshots_root / "pointer.json", pointer)
    latest_link = snapshots_root / "latest"
    if latest_link.is_symlink() or latest_link.exists():
        if latest_link.is_dir() and not latest_link.is_symlink():
            import shutil
            shutil.rmtree(latest_link)
        else:
            latest_link.unlink()
    os.symlink(Path("rounds") / round_id, latest_link)

    artifact_hashes = {}
    for rel in CORE_ARTIFACTS:
        artifact_hashes[rel] = sha256_file(round_dir / rel)
    for entity_id in entity_views:
        rel = f"{ENTITY_VIEW_DIR}/{entity_id}.md"
        artifact_hashes[rel] = sha256_file(views_round_dir / f"{entity_id}.md")

    manifest = {
        "round_id": round_id,
        "seed": seed,
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "content_sha256": content_sha,
        "artifact_hashes": artifact_hashes,
        "core_artifacts": CORE_ARTIFACTS,
    }
    write_json(round_dir / "round_manifest.json", manifest)

    return {
        "root": str(root),
        "seed": seed,
        "round_id": round_id,
        "round_dir": str(round_dir),
        "sample_path": str(sample_path),
        "report_path": str(diagnostics_dir / "diagnostic_report.md"),
        "entity_view_dir": str(entity_view_dir),
        "content_sha256": content_sha,
        "entity_count": diagnosis["entity_count"],
        "component_count": diagnosis["component_count"],
        "edge_count": diagnosis["edge_count"],
        "missing_count": diagnosis["missing_prerequisite_count"],
        "cycle_count": diagnosis["cycle_count"],
        "conflict_count": sum(
            1 for arb in attribution["mutex_arbitrations"]
            if arb["outcome"] == "E_CONFLICT"
        ),
        "dangling_count": len(attribution["dangling_sources"]),
        "compare_consistent": compare["consistent"],
        "first_mismatch": compare["first_mismatch"],
        "version_changed": version_diff["changed"],
        "changed_entities": [item["entity_id"] for item in version_diff["changed_entities"]],
        "version_diff": version_diff,
        "compare": compare,
        "sample": sample,
        "graph": graph,
        "full_ticks": full_ticks,
        "inc_ticks": inc_ticks,
        "attribution": attribution,
    }
