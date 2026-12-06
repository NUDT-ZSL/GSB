"""端到端流水线：加载记录 -> 逐视野检测 -> 去重 -> 密度 -> 栅格 -> 报告落盘。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .dedup import DuplicateGroup, DuplicatePair, find_duplicate_groups, kept_field_ids
from .density import FieldDensity, compute_field_density, aggregate_layers
from .detector import FieldDetection, process_field
from .raster import write_confidence_raster
from .records import FieldRejection, FieldRecord, load_manifest
from . import report as report_mod


@dataclass
class PipelineResult:
    data_dir: Path
    out_dir: Path
    config: Config
    records: list[FieldRecord]
    fields: list[FieldDetection]
    rejections: list[FieldRejection]
    groups: list[DuplicateGroup]
    pairs: list[DuplicatePair]
    densities: list[FieldDensity]
    layer_rows: list[dict]
    raster_summaries: list[dict]
    roles: dict[str, str]
    paths: dict[str, Path] = field(default_factory=dict)


def run_pipeline(
    data_dir: str | Path,
    out_dir: str | Path | None = None,
    config: Config | None = None,
) -> PipelineResult:
    config = config or Config()
    data_dir = Path(data_dir)
    out_dir = Path(out_dir) if out_dir is not None else Path("outputs") / "plankton_run"
    annotated_dir = out_dir / "annotated"
    raster_dir = out_dir / "rasters"
    annotated_dir.mkdir(parents=True, exist_ok=True)
    raster_dir.mkdir(parents=True, exist_ok=True)

    records = load_manifest(data_dir)
    fields: list[FieldDetection] = []
    rejections: list[FieldRejection] = []
    for record in records:
        try:
            fields.append(process_field(record, data_dir, config))
        except FieldRejection as rejection:
            rejection.details.setdefault("field_id", record.field_id)
            rejection.details.setdefault("image_file", record.image_file)
            rejections.append(rejection)

    groups, pairs = find_duplicate_groups(fields, config)
    merged_map = {
        merged_id: group.keeper
        for group in groups for merged_id in group.merged
    }
    keeper_set = {group.keeper for group in groups}
    roles: dict[str, str] = {}
    for field in fields:
        if field.field_id in merged_map:
            roles[field.field_id] = f"merged_into_{merged_map[field.field_id]}"
        elif field.field_id in keeper_set:
            roles[field.field_id] = "keeper"
        else:
            roles[field.field_id] = "standalone"

    densities = [
        compute_field_density(field.record, field.detections, config)
        for field in fields
    ]
    kept = kept_field_ids(fields, groups)
    layer_rows = aggregate_layers(densities, kept)

    raster_summaries = [
        write_confidence_raster(field, raster_dir, config) for field in fields
    ]
    for field in fields:
        role_label = roles[field.field_id].replace("_", " ")
        report_mod.draw_annotated_image(
            field, annotated_dir / f"annotated_{field.field_id}.png", role_label
        )

    paths = {
        "detections_json": out_dir / "detections.json",
        "detections_csv": out_dir / "detections.csv",
        "review_csv": out_dir / "review_list.csv",
        "rejections_csv": out_dir / "rejections.csv",
        "dedup_groups_csv": out_dir / "dedup_groups.csv",
        "dedup_pairs_csv": out_dir / "dedup_pairs.csv",
        "field_density_csv": out_dir / "field_density.csv",
        "layer_report_csv": out_dir / "layer_report.csv",
        "report_md": out_dir / "report.md",
        "run_summary_json": out_dir / "run_summary.json",
    }

    result = PipelineResult(
        data_dir=data_dir, out_dir=out_dir, config=config, records=records,
        fields=fields, rejections=rejections, groups=groups, pairs=pairs,
        densities=densities, layer_rows=layer_rows, raster_summaries=raster_summaries,
        roles=roles, paths=paths,
    )

    report_mod.write_detections_json(paths["detections_json"], result, roles)
    report_mod.write_detections_csv(paths["detections_csv"], result, roles)
    review_count = report_mod.write_review_csv(paths["review_csv"], result)
    report_mod.write_rejections_csv(paths["rejections_csv"], result)
    report_mod.write_dedup_csvs(paths["dedup_groups_csv"], paths["dedup_pairs_csv"], result)
    report_mod.write_field_density_csv(paths["field_density_csv"], result)
    report_mod.write_layer_report_csv(paths["layer_report_csv"], layer_rows)

    report_text = report_mod.render_markdown_report(result)
    paths["report_md"].write_text(report_text, encoding="utf-8")
    report_mod.write_json(paths["run_summary_json"], {
        "data_dir": str(data_dir),
        "out_dir": str(out_dir),
        "seed": config.seed,
        "num_records": len(records),
        "num_accepted": len(fields),
        "num_rejected": len(rejections),
        "num_detections": sum(len(f.detections) for f in fields),
        "num_review": review_count,
        "num_groups": len(groups),
        "merged_fields": [fid for group in groups for fid in group.merged],
        "kept_fields": sorted(kept),
    })
    return result
