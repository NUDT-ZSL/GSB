from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .attribution import build_flip_attribution
from .config import (
    BATCH_DIR,
    DATA_DIR,
    DOMINANT_INFLUENCE_THRESHOLD,
    ENSEMBLE_WEIGHT_MAX,
    ENSEMBLE_WEIGHT_MIN,
    OUTPUT_DIR,
    SEED,
    COOCCURRENCE_THRESHOLD_V1,
    COOCCURRENCE_THRESHOLD_V2,
    TARGET_PAGE_ID,
    ensure_directories,
)
from .diagnostics import build_diagnostic, build_recommendation, render_diagnostic_markdown
from .features import (
    FeatureEncoder,
    stratified_group_split,
    write_json,
)
from .generator import generate_dataset, load_generated_records
from .influence import compute_cooccurrence, compute_loo_influence
from .models import choose_weights_by_holdout_logloss, ensemble_proba, evaluate_predictions, fit_ensemble
from .storage import connect, fingerprint_version, save_batch


def write_csv_rows(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def load_current_dataset() -> dict[str, Any]:
    records = load_generated_records(DATA_DIR)
    train_records, holdout_records, split_report = stratified_group_split(records)
    v1_records = sorted(
        (record for record in train_records if record["in_v1"]),
        key=lambda item: item["page_id"],
    )
    v2_records = sorted(
        (record for record in train_records if record["in_v2"]),
        key=lambda item: item["page_id"],
    )
    holdout_records = sorted(holdout_records, key=lambda item: item["page_id"])
    target_record = next(
        record for record in records if record["page_id"] == TARGET_PAGE_ID
    )
    return {
        "records": records,
        "train_records": train_records,
        "holdout_records": holdout_records,
        "v1_records": v1_records,
        "v2_records": v2_records,
        "target_record": target_record,
        "split_report": split_report,
    }


def _prediction_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for page in report["per_page"]:
        row = {
            "page_id": page["page_id"],
            "source_id": page["source_id"],
            "source_name": page["source_name"],
            "true_label": page["true_label"],
            "predicted_label": page["predicted_label"],
            "prediction_correct": page["prediction_correct"],
            "confidence": page["confidence"],
        }
        for label, probability in page["probabilities"].items():
            row[f"p_{label}"] = probability
        rows.append(row)
    return rows


def _influence_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for row in report["influence_records"]:
        flat = {key: value for key, value in row.items() if key != "truth"}
        truth = row.get("truth", {})
        flat["truth_rank"] = truth.get("expected_rank")
        flat["truth_oracle_delta"] = truth.get("oracle_delta")
        flat["truth_role"] = truth.get("role")
        rows.append(flat)
    return rows


def _mapping_csv_rows(mapping: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for column in mapping:
        row = dict(column)
        for key in ("source_fields", "interval", "texture_interval", "fiber_interval"):
            if key in row:
                row[key] = json.dumps(row[key], ensure_ascii=False)
        rows.append(row)
    return rows


def run_pipeline(
    *,
    generate_if_missing: bool = True,
    persist: bool = True,
    seed: int = SEED,
) -> dict[str, Any]:
    ensure_directories()
    if generate_if_missing and not (DATA_DIR / "book_pages.jsonl").exists():
        generate_dataset(seed=seed)

    context = load_current_dataset()
    records = context["records"]
    train_records = context["train_records"]
    holdout_records = context["holdout_records"]
    v1_records = context["v1_records"]
    v2_records = context["v2_records"]
    target_record = context["target_record"]
    split_report = context["split_report"]

    if target_record not in holdout_records:
        raise RuntimeError(
            "目标诊断页未进入留出集；请检查分组分层切分种子。"
            f" assignment={split_report['group_assignment'].get(target_record['source_id'])}"
        )

    encoder = FeatureEncoder().fit(train_records)
    X_all = encoder.transform(records)
    record_index = {record["page_id"]: index for index, record in enumerate(records)}
    target_X = X_all[record_index[TARGET_PAGE_ID]]

    X_holdout = encoder.transform(holdout_records)

    version_outputs: dict[str, dict[str, Any]] = {}
    for version, version_records in [("v1", v1_records), ("v2", v2_records)]:
        X_train = encoder.transform(version_records)
        y_train = [record["label"] for record in version_records]
        fitted = fit_ensemble(X_train, y_train, seed=seed)
        weights, weight_grid = choose_weights_by_holdout_logloss(
            fitted, X_holdout, [record["label"] for record in holdout_records],
            grid_step=0.05,
            weight_min=ENSEMBLE_WEIGHT_MIN,
            weight_max=ENSEMBLE_WEIGHT_MAX,
        )
        holdout_probability = ensemble_proba(fitted, X_holdout, weights)
        holdout_report = evaluate_predictions(holdout_records, holdout_probability)
        target_probability = ensemble_proba(fitted, target_X.reshape(1, -1), weights)[0]
        target_probabilities = {
            label: float(value) for label, value in zip(holdout_report["class_order"], target_probability)
        }
        target_label = holdout_report["class_order"][int(np.argmax(target_probability))]

        influence = compute_loo_influence(
            version=version,
            target_record=target_record,
            target_X=target_X,
            train_records=version_records,
            X_train=X_train,
            y_train=y_train,
            weights=weights,
            full_fitted=fitted,
            seed=seed,
            dominant_threshold=DOMINANT_INFLUENCE_THRESHOLD,
            verbose=True,
        )
        cooccurrence = compute_cooccurrence(
            version=version,
            target_X=target_X,
            train_records=version_records,
            X_train=X_train,
            y_train=y_train,
            weights=weights,
            influence=influence,
            seed=seed,
            threshold=COOCCURRENCE_THRESHOLD_V1 if version == "v1" else COOCCURRENCE_THRESHOLD_V2,
            verbose=True,
        )
        version_outputs[version] = {
            "records": version_records,
            "X_train": X_train,
            "y_train": y_train,
            "fitted": fitted,
            "weights": weights,
            "weight_grid": weight_grid,
            "holdout_report": holdout_report,
            "target_probabilities": target_probabilities,
            "target_label": target_label,
            "influence": influence,
            "cooccurrence": cooccurrence,
        }

    common_ids = sorted(set(r["page_id"] for r in v1_records) & set(r["page_id"] for r in v2_records))
    record_by_id = {record["page_id"]: record for record in records}
    common_records = [record_by_id[page_id] for page_id in common_ids]
    X_common = encoder.transform(common_records)
    y_common = [record["label"] for record in common_records]
    common_fitted = fit_ensemble(X_common, y_common, seed=seed)
    common_p_v1 = float(
        ensemble_proba(common_fitted, target_X.reshape(1, -1), version_outputs["v1"]["weights"])[0][
            holdout_report["class_order"].index("water_stain")
        ]
    )
    common_p_v2 = float(
        ensemble_proba(common_fitted, target_X.reshape(1, -1), version_outputs["v2"]["weights"])[0][
            holdout_report["class_order"].index("water_stain")
        ]
    )

    attribution = build_flip_attribution(
        target_record=target_record,
        target_probabilities_v1=version_outputs["v1"]["target_probabilities"],
        target_probabilities_v2=version_outputs["v2"]["target_probabilities"],
        predicted_label_v1=version_outputs["v1"]["target_label"],
        predicted_label_v2=version_outputs["v2"]["target_label"],
        influence_v1=version_outputs["v1"]["influence"],
        influence_v2=version_outputs["v2"]["influence"],
        v1_records=v1_records,
        v2_records=v2_records,
        common_probability_v1_weights=common_p_v1,
        common_probability_v2_weights=common_p_v2,
    )
    recommendation = build_recommendation(
        target_record,
        attribution,
        version_outputs["v1"]["influence"],
        version_outputs["v2"]["influence"],
    )
    diagnostic = build_diagnostic(
        target_record=target_record,
        attribution=attribution,
        influence_v1=version_outputs["v1"]["influence"],
        influence_v2=version_outputs["v2"]["influence"],
        cooccurrence_v1=version_outputs["v1"]["cooccurrence"],
        cooccurrence_v2=version_outputs["v2"]["cooccurrence"],
        weights_v1=version_outputs["v1"]["weights"],
        weights_v2=version_outputs["v2"]["weights"],
        recommendation=recommendation,
    )
    markdown = render_diagnostic_markdown(diagnostic)

    batch_id = f"BATCH-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{np.random.default_rng(seed).integers(16**8):08x}"
    created_at = datetime.now(timezone.utc).isoformat()

    dataset_versions = {
        "v1": {
            "record_count": len(v1_records),
            "fingerprint": fingerprint_version(v1_records),
            "source_counts": _source_counts(v1_records),
            "label_counts": _label_counts(v1_records),
            "sample_ids": [record["page_id"] for record in v1_records],
        },
        "v2": {
            "record_count": len(v2_records),
            "fingerprint": fingerprint_version(v2_records),
            "source_counts": _source_counts(v2_records),
            "label_counts": _label_counts(v2_records),
            "sample_ids": [record["page_id"] for record in v2_records],
        },
        "holdout": {
            "record_count": len(holdout_records),
            "fingerprint": fingerprint_version(holdout_records),
            "label_counts": _label_counts(holdout_records),
            "sample_ids": [record["page_id"] for record in holdout_records],
        },
        "split": split_report,
    }

    bundle: dict[str, Any] = {
        "batch_id": batch_id,
        "created_at": created_at,
        "seed": seed,
        "target_page_id": TARGET_PAGE_ID,
        "config": {
            "dominant_influence_threshold": DOMINANT_INFLUENCE_THRESHOLD,
            "cooccurrence_thresholds": {
                "v1": COOCCURRENCE_THRESHOLD_V1,
                "v2": COOCCURRENCE_THRESHOLD_V2,
            },
            "feature_specs": [spec.__dict__ for spec in FeatureEncoder().specs],
        },
        "dataset_versions": dataset_versions,
        "encoder_manifest": encoder.to_manifest(),
        "weights": {
            version: {
                "selected": version_outputs[version]["weights"],
                "search": version_outputs[version]["weight_grid"],
                "selection_basis": (
                    "Grid search w_gbdt in [0.10,0.90] step 0.05 so both models remain in the "
                    "ensemble; choose minimum holdout log loss for fixed holdout labels, with tie "
                    "preferring weights closest to 0.5."
                ),
            }
            for version in ("v1", "v2")
        },
        "holdout": {
            version: version_outputs[version]["holdout_report"] for version in ("v1", "v2")
        },
        "influence": {
            version: version_outputs[version]["influence"].to_report() for version in ("v1", "v2")
        },
        "cooccurrence": {
            version: version_outputs[version]["cooccurrence"] for version in ("v1", "v2")
        },
        "attribution": attribution,
        "diagnostic": diagnostic,
        "recommendation": recommendation,
        "output_files": {},
    }

    output_files = _write_outputs(
        bundle=bundle,
        encoder=encoder,
        records=records,
        X_all=X_all,
        holdout_records=holdout_records,
        version_outputs=version_outputs,
        markdown=markdown,
        batch_id=batch_id,
    )
    bundle["output_files"] = output_files
    write_json(OUTPUT_DIR / "latest_bundle.json", bundle)

    if persist:
        conn = connect()
        try:
            save_batch(conn, bundle)
        finally:
            conn.close()
        batch_dir = BATCH_DIR / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        write_json(batch_dir / "bundle.json", bundle)
        (batch_dir / "diagnostic.md").write_text(markdown, encoding="utf-8")
        output_files["batch_bundle_json"] = str(batch_dir / "bundle.json")
        output_files["batch_diagnostic_md"] = str(batch_dir / "diagnostic.md")
        write_json(OUTPUT_DIR / "last_run_summary.json", {
            "batch_id": batch_id,
            "created_at": created_at,
            "target_page_id": TARGET_PAGE_ID,
            "v1_prediction": version_outputs["v1"]["target_label"],
            "v2_prediction": version_outputs["v2"]["target_label"],
            "v1_water_probability": version_outputs["v1"]["target_probabilities"]["water_stain"],
            "v2_water_probability": version_outputs["v2"]["target_probabilities"]["water_stain"],
            "anchor_rank_v1": version_outputs["v1"]["influence"].by_id[
                "TR-WATER-ANCHOR-001"
            ]["rank"],
            "output_files": output_files,
        })

    return bundle


def _source_counts(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        counts[record["source_id"]] = counts.get(record["source_id"], 0) + 1
    return dict(sorted(counts.items()))


def _label_counts(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        counts[record["label"]] = counts.get(record["label"], 0) + 1
    return dict(sorted(counts.items()))


def _write_outputs(
    *,
    bundle: dict[str, Any],
    encoder: FeatureEncoder,
    records: list[dict[str, Any]],
    X_all: np.ndarray,
    holdout_records: list[dict[str, Any]],
    version_outputs: dict[str, dict[str, Any]],
    markdown: str,
    batch_id: str,
) -> dict[str, str]:
    files: dict[str, str] = {}
    write_json(OUTPUT_DIR / "split_report.json", bundle["dataset_versions"]["split"])
    files["split_report"] = str(OUTPUT_DIR / "split_report.json")

    mapping_manifest = encoder.to_manifest()
    write_json(OUTPUT_DIR / "feature_mapping.json", mapping_manifest)
    mapping_csv = OUTPUT_DIR / "feature_mapping.csv"
    write_csv_rows(mapping_csv, _mapping_csv_rows(encoder.mapping_table()))
    files["feature_mapping_json"] = str(OUTPUT_DIR / "feature_mapping.json")
    files["feature_mapping_csv"] = str(mapping_csv)

    matrix_path = OUTPUT_DIR / "feature_matrix.csv"
    matrix_fields = [
        "page_id",
        "label",
        "source_id",
        "split_group_source",
        "in_v1",
        "in_v2",
        *encoder.feature_names,
    ]
    split_assignment = bundle["dataset_versions"]["split"]["group_assignment"]
    with matrix_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=matrix_fields)
        writer.writeheader()
        for record, row_values in zip(records, X_all):
            row = {
                "page_id": record["page_id"],
                "label": record["label"],
                "source_id": record["source_id"],
                "split_group_source": split_assignment.get(record["source_id"], ""),
                "in_v1": record["in_v1"],
                "in_v2": record["in_v2"],
            }
            for name, value in zip(encoder.feature_names, row_values):
                row[name] = int(value)
            writer.writerow(row)
    files["feature_matrix_csv"] = str(matrix_path)
    np.savez_compressed(OUTPUT_DIR / "feature_matrix.npz", X=X_all, feature_names=np.array(encoder.feature_names))
    files["feature_matrix_npz"] = str(OUTPUT_DIR / "feature_matrix.npz")

    write_json(OUTPUT_DIR / "ensemble_weights.json", bundle["weights"])
    files["ensemble_weights"] = str(OUTPUT_DIR / "ensemble_weights.json")
    write_json(OUTPUT_DIR / "metrics_summary.json", {
        version: {
            "weights": bundle["weights"][version]["selected"],
            "metrics": {
                key: value
                for key, value in version_outputs[version]["holdout_report"].items()
                if key not in {"per_page", "class_order", "labels"}
            },
        }
        for version in ("v1", "v2")
    })
    files["metrics_summary"] = str(OUTPUT_DIR / "metrics_summary.json")

    for version in ("v1", "v2"):
        holdout_csv = OUTPUT_DIR / f"holdout_predictions_{version}.csv"
        write_csv_rows(
            holdout_csv,
            _prediction_csv_rows(version_outputs[version]["holdout_report"]),
        )
        files[f"holdout_predictions_{version}"] = str(holdout_csv)

        influence_report = version_outputs[version]["influence"].to_report()
        influence_json = OUTPUT_DIR / f"influence_{version}.json"
        write_json(influence_json, influence_report)
        influence_csv = OUTPUT_DIR / f"influence_{version}.csv"
        write_csv_rows(influence_csv, _influence_csv_rows(influence_report))
        files[f"influence_{version}_json"] = str(influence_json)
        files[f"influence_{version}_csv"] = str(influence_csv)

        co_report = version_outputs[version]["cooccurrence"]
        write_json(OUTPUT_DIR / f"cooccurrence_{version}.json", co_report)
        pairs_csv = OUTPUT_DIR / f"cooccurrence_pairs_{version}.csv"
        write_csv_rows(pairs_csv, co_report["pairs"])
        clusters_csv = OUTPUT_DIR / f"cooccurrence_clusters_{version}.csv"
        write_csv_rows(
            clusters_csv,
            [
                {
                    "cluster_id": cluster["cluster_id"],
                    "member_count": cluster["member_count"],
                    "member_ids": ";".join(cluster["member_ids"]),
                    "high_pair_count": cluster["high_pair_count"],
                    "forbidden_pair_count": cluster["forbidden_pair_count"],
                    "max_cooccurrence_score": cluster["max_cooccurrence_score"],
                    "forbidden_pair_ids": ";".join(
                        f"{pair['sample_id_a']}x{pair['sample_id_b']}"
                        for pair in cluster["forbidden_simultaneous_removal_pairs"]
                    ),
                }
                for cluster in co_report["clusters"]
            ],
        )
        files[f"cooccurrence_{version}_json"] = str(OUTPUT_DIR / f"cooccurrence_{version}.json")
        files[f"cooccurrence_pairs_{version}_csv"] = str(pairs_csv)
        files[f"cooccurrence_clusters_{version}_csv"] = str(clusters_csv)

    write_json(OUTPUT_DIR / "flip_attribution.json", bundle["attribution"])
    attribution_csv = OUTPUT_DIR / "flip_attribution.csv"
    write_csv_rows(attribution_csv, bundle["attribution"]["attribution_records"])
    files["flip_attribution_json"] = str(OUTPUT_DIR / "flip_attribution.json")
    files["flip_attribution_csv"] = str(attribution_csv)

    diagnostic_json = OUTPUT_DIR / f"diagnostic_{TARGET_PAGE_ID}.json"
    diagnostic_md = OUTPUT_DIR / f"diagnostic_{TARGET_PAGE_ID}.md"
    write_json(diagnostic_json, bundle["diagnostic"])
    diagnostic_md.write_text(markdown, encoding="utf-8")
    files["diagnostic_json"] = str(diagnostic_json)
    files["diagnostic_md"] = str(diagnostic_md)

    (OUTPUT_DIR / "latest_batch_id.txt").write_text(batch_id, encoding="utf-8")
    return files


def copy_latest_batch_to_workspace_artifacts() -> None:
    """Optional helper for harness inspection; keeps project outputs self-contained."""
    latest = OUTPUT_DIR / "latest_bundle.json"
    if latest.exists():
        shutil.copy2(latest, OUTPUT_DIR / "latest_bundle_copy.json")
