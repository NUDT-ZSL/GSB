"""One-command end-to-end acceptance verification."""

from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from .config import Config
from .errors import ContractReviewError
from .ingest import load_label_file, load_page_bundle
from .metrics import evaluate_ground_truth, evaluate_scenario_anomalies
from .pipeline import ContractReviewPipeline
from .synthetic import generate_dataset, iter_page_dirs
from .storage import ResultStore
from .candidates import Candidate, deduplicate_candidates
from .config import Box


def _load_metas(page_dirs: list[Path]) -> dict[str, dict[str, Any]]:
    metas: dict[str, dict[str, Any]] = {}
    for page_dir in page_dirs:
        meta = load_label_file(page_dir / "page.json")
        metas[meta["page_id"]] = meta
    return metas


def _error_handling_checks(work_dir: Path) -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    base = work_dir / "error_cases"

    bad_image_dir = base / "bad_image"
    bad_image_dir.mkdir(parents=True, exist_ok=True)
    (bad_image_dir / "page.json").write_text(
        json.dumps({
            "page_id": "ERR-DECODE-1", "width": 10, "height": 10,
            "labels": {"seal": 0, "signature": 0},
            "ground_truth": {"seal": None, "signature": None},
            "template_version": "template-v1",
        }),
        encoding="utf-8",
    )
    (bad_image_dir / "page.png").write_bytes(b"this is not a png image payload")
    try:
        load_page_bundle(bad_image_dir)
        cases.append({"case": "corrupt_image", "ok": False, "expected": "E_DECODE"})
    except ContractReviewError as exc:
        cases.append({
            "case": "corrupt_image", "ok": exc.code == "E_DECODE",
            "code": exc.code, "page_id": exc.page_id,
        })

    bad_json_dir = base / "bad_json"
    bad_json_dir.mkdir(parents=True, exist_ok=True)
    (bad_json_dir / "page.json").write_text("{not valid json", encoding="utf-8")
    (bad_json_dir / "page.png").write_bytes(b"")
    try:
        load_page_bundle(bad_json_dir)
        cases.append({"case": "corrupt_label_json", "ok": False, "expected": "E_DECODE"})
    except ContractReviewError as exc:
        cases.append({
            "case": "corrupt_label_json", "ok": exc.code == "E_DECODE",
            "code": exc.code, "page_id": exc.page_id,
        })

    missing_field_dir = base / "missing_field"
    missing_field_dir.mkdir(parents=True, exist_ok=True)
    (missing_field_dir / "page.json").write_text(
        json.dumps({"page_id": "ERR-SCHEMA-1", "width": 10, "height": 10}),
        encoding="utf-8",
    )
    (missing_field_dir / "page.png").write_bytes(b"")
    try:
        load_page_bundle(missing_field_dir)
        cases.append({"case": "missing_labels", "ok": False, "expected": "E_SCHEMA"})
    except ContractReviewError as exc:
        cases.append({
            "case": "missing_labels", "ok": exc.code == "E_SCHEMA",
            "code": exc.code, "page_id": exc.page_id, "field_path": exc.field_path,
        })

    missing_label_key_dir = base / "missing_label_key"
    missing_label_key_dir.mkdir(parents=True, exist_ok=True)
    (missing_label_key_dir / "page.json").write_text(
        json.dumps({
            "page_id": "ERR-SCHEMA-2", "width": 10, "height": 10,
            "labels": {"seal": 1},
            "ground_truth": {"seal": None, "signature": None},
            "template_version": "template-v1",
        }),
        encoding="utf-8",
    )
    try:
        load_label_file(missing_label_key_dir / "page.json")
        cases.append({"case": "missing_labels.signature", "ok": False, "expected": "E_SCHEMA"})
    except ContractReviewError as exc:
        cases.append({
            "case": "missing_labels.signature", "ok": exc.code == "E_SCHEMA"
            and exc.field_path == "labels.signature",
            "code": exc.code, "page_id": exc.page_id, "field_path": exc.field_path,
        })

    return {"cases": cases, "passed": all(c["ok"] for c in cases)}


def _dedup_self_check() -> dict[str, Any]:
    config = Config()
    first = Candidate(
        candidate_id="SELF-seal-C00", class_name="seal",
        box=Box(100, 100, 200, 200), grid_box=Box(100, 100, 200, 200),
        peak=0.95, score=0.91,
    )
    second = Candidate(
        candidate_id="SELF-seal-C01", class_name="seal",
        box=Box(106, 106, 194, 194), grid_box=Box(106, 106, 194, 194),
        peak=0.90, score=0.80,
    )
    kept, absorbed = deduplicate_candidates([second, first], config)
    ok = (
        len(kept) == 1
        and kept[0].candidate_id == "SELF-seal-C00"
        and len(absorbed) == 1
        and absorbed[0].absorbed_by == "SELF-seal-C00"
        and bool(absorbed[0].absorption_reason)
    )
    return {
        "ok": ok,
        "kept": [c.candidate_id for c in kept],
        "absorbed": [
            {"candidate_id": c.candidate_id, "absorbed_by": c.absorbed_by,
             "reason": c.absorption_reason}
            for c in absorbed
        ],
    }


def run_acceptance(
    work_dir: str | Path = "output/contract_review",
    *,
    seed: int = 20261204,
    train_n: int = 64,
    batch_n: int = 36,
    incoming_n: int = 1,
    epochs: int | None = None,
) -> dict[str, Any]:
    work = Path(work_dir)
    dataset_root = work / "dataset"
    store_root = work / "store"
    model_path = work / "model.npz"
    report_path = work / "acceptance_report.json"
    work.mkdir(parents=True, exist_ok=True)

    config = Config(seed=seed)
    report: dict[str, Any] = {
        "title": "contract seal/signature review acceptance",
        "seed": seed,
        "config_hash": config.detection_fingerprint(),
        "steps": {},
        "checks": {},
        "failures": [],
    }
    failures = report["failures"]

    def check(name: str, ok: bool, detail: Any) -> None:
        report["checks"][name] = {"ok": bool(ok), "detail": detail}
        if not ok:
            failures.append(f"{name}: {json.dumps(detail, ensure_ascii=False)[:500]}")

    # 1. Generate deterministic dataset -------------------------------------
    manifest = generate_dataset(
        dataset_root,
        seed=seed,
        train_n=train_n,
        batch_n=batch_n,
        incoming_n=incoming_n,
        cfg=config,
    )
    report["steps"]["generate"] = {
        "train_pages": len(manifest["splits"]["train"]),
        "batch_pages": len(manifest["splits"]["batch"]),
        "incoming_pages": len(manifest["splits"]["incoming"]),
        "dataset_root": str(dataset_root.resolve()),
    }

    # Reproducibility spot check: re-render one page from its seed.
    from .synthetic import render_page

    batch_dirs = iter_page_dirs(dataset_root / "batch")
    first_dir = batch_dirs[0]
    first_meta = load_label_file(first_dir / "page.json")
    rerendered = render_page(
        first_meta["page_id"], first_meta["scenario"], config,
        page_seed=first_meta["page_seed"],
    )
    import numpy as np
    from PIL import Image

    with Image.open(first_dir / "page.png") as original:
        reproducible = np.array(original.convert("L")).tobytes() == \
            np.array(rerendered.image).tobytes()
    check("generation_reproducible", reproducible, {"page_id": first_meta["page_id"]})

    # 2. Train MIL discriminators -------------------------------------------
    store = ResultStore(store_root)
    pipeline = ContractReviewPipeline(config=config, store=store)
    model = pipeline.train(dataset_root, model_path, seed=seed + 7, epochs=epochs)
    class_train = model.train_info["classes"]
    report["steps"]["train"] = {
        "model_path": str(model_path.resolve()),
        "seal": {
            "positive_pages_train": class_train["seal"]["positive_pages_train"],
            "negative_pages_train": class_train["seal"]["negative_pages_train"],
            "weight_positive": class_train["seal"]["class_weight_positive"],
            "weight_negative": class_train["seal"]["class_weight_negative"],
            "train_accuracy": class_train["seal"]["train_accuracy"],
            "validation_accuracy": class_train["seal"]["validation_accuracy"],
            "best_epoch": class_train["seal"]["best_epoch"],
        },
        "signature": {
            "positive_pages_train": class_train["signature"]["positive_pages_train"],
            "negative_pages_train": class_train["signature"]["negative_pages_train"],
            "weight_positive": class_train["signature"]["class_weight_positive"],
            "weight_negative": class_train["signature"]["class_weight_negative"],
            "train_accuracy": class_train["signature"]["train_accuracy"],
            "validation_accuracy": class_train["signature"]["validation_accuracy"],
            "best_epoch": class_train["signature"]["best_epoch"],
        },
    }
    check(
        "train_accuracy_both_classes",
        class_train["seal"]["train_accuracy"] >= 0.95
        and class_train["signature"]["train_accuracy"] >= 0.95
        and class_train["seal"]["validation_accuracy"] >= 0.9
        and class_train["signature"]["validation_accuracy"] >= 0.9,
        report["steps"]["train"],
    )

    # 3. Full batch run ------------------------------------------------------
    batch_id = "BATCH-ACCEPT"
    results = pipeline.run_batch(batch_dirs, batch_id, progress=lambda msg: None)
    records = [result.record for result in results]
    metas = _load_metas(batch_dirs)
    report["steps"]["batch_run"] = {"pages": len(records), "batch_id": batch_id}

    # 4. Ground-truth coverage / IoU ---------------------------------------
    gt_metrics = evaluate_ground_truth(records, metas, config.iou_accept)
    report["steps"]["ground_truth"] = {
        name: {k: v for k, v in stats.items() if k != "pages"}
        for name, stats in gt_metrics.items()
    }
    for class_name, stats in gt_metrics.items():
        check(
            f"gt_coverage_{class_name}",
            stats["coverage"] == 1.0,
            {"coverage": stats["coverage"], "matched": stats["matched"],
             "gt_regions": stats["gt_regions"], "worst_pages":
             [p for p in stats["pages"] if not p["matched"]][:5]},
        )
        mean_floor = 0.80 if class_name == "seal" else 0.90
        min_floor = 0.70 if class_name == "seal" else 0.85
        check(
            f"gt_mean_iou_{class_name}",
            stats["mean_iou"] >= mean_floor,
            {"mean_iou": stats["mean_iou"], "min_iou": stats["min_iou"],
             "floor": mean_floor},
        )
        check(
            f"gt_min_iou_{class_name}",
            stats["min_iou"] >= min_floor,
            {"min_iou": stats["min_iou"],
             "worst": sorted(stats["pages"], key=lambda p: p["best_iou"])[:5]},
        )

    # 5. Scenario anomaly correctness --------------------------------------
    anomaly_metrics = evaluate_scenario_anomalies(records, metas)
    report["steps"]["scenario_anomalies"] = {
        k: v for k, v in anomaly_metrics.items() if k != "rows"
    }
    report["steps"]["scenario_anomaly_rows"] = anomaly_metrics["rows"]
    check(
        "scenario_anomaly_codes",
        anomaly_metrics["accuracy"] == 1.0,
        {"accuracy": anomaly_metrics["accuracy"],
         "failed": [row for row in anomaly_metrics["rows"] if not row["pass"]]},
    )

    # 6. Persistence, ordering and review status ----------------------------
    review_page_id = records[0]["page_id"]
    original_order = [c["candidate_id"] for c in records[0]["candidates"]["seal"]] + \
        [c["candidate_id"] for c in records[0]["candidates"]["signature"]]
    store.set_review_status(
        batch_id, review_page_id, "confirmed", reviewer="acceptance-auditor",
        note="verified against GT",
    )
    readback = store.read_batch(batch_id, config)
    read_record = next(r for r in readback["records"] if r["page_id"] == review_page_id)
    read_order = [c["candidate_id"] for c in read_record["candidates"]["seal"]] + \
        [c["candidate_id"] for c in read_record["candidates"]["signature"]]
    check(
        "readback_order_and_review_status",
        read_order == original_order
        and read_record["review_status"] == "confirmed"
        and read_record["reviewer"] == "acceptance-auditor",
        {"page_id": review_page_id, "original_order": original_order,
         "read_order": read_order, "review_status": read_record["review_status"]},
    )

    # 7. Config / template drift marking ------------------------------------
    same_read = store.read_batch(batch_id, config)
    check("drift_none_for_current_config", same_read["stale_page_ids"] == [],
          {"stale_page_ids": same_read["stale_page_ids"]})

    drifted_config = Config.from_dict(config.to_dict())
    drifted_config.heat_high = {**config.heat_high, "seal": 0.95}
    drift_config_read = store.read_batch(batch_id, drifted_config)
    check(
        "drift_marked_on_config_change",
        len(drift_config_read["stale_page_ids"]) == len(records),
        {"stale_count": len(drift_config_read["stale_page_ids"]),
         "total": len(records),
         "sample_reasons": drift_config_read["records"][0]["stale_reasons"]},
    )

    drifted_template = Config.from_dict(config.to_dict())
    drifted_template.template.version = "template-v2-draft"
    drift_template_read = store.read_batch(batch_id, drifted_template)
    sample_reasons = drift_template_read["records"][0]["stale_reasons"]
    check(
        "drift_marked_on_template_version_change",
        len(drift_template_read["stale_page_ids"]) == len(records)
        and any("template_version_changed" in reason for reason in sample_reasons),
        {"stale_count": len(drift_template_read["stale_page_ids"]),
         "sample_reasons": sample_reasons},
    )

    # 8. Incremental arrival + box-by-box consistency -----------------------
    incoming_dirs = iter_page_dirs(dataset_root / "incoming")
    new_page_dir = incoming_dirs[0]
    call_count = 0
    original_process_dir = pipeline.process_dir

    def counted_process(page_dir: str | Path):  # type: ignore[no-untyped-def]
        nonlocal call_count
        call_count += 1
        return original_process_dir(page_dir)

    pipeline.process_dir = counted_process  # type: ignore[method-assign]
    incremental_result = pipeline.incremental_page(batch_id, new_page_dir)
    pipeline.process_dir = original_process_dir  # type: ignore[method-assign]

    all_page_dirs = batch_dirs + incoming_dirs
    consistency = pipeline.verify_consistency(batch_id, all_page_dirs)
    report["steps"]["incremental"] = {
        "new_page_id": incremental_result.page_id,
        "process_calls_during_incremental": call_count,
        "consistency": {k: v for k, v in consistency.items() if k != "checked_page_ids"},
    }
    check("incremental_recomputes_only_new_page", call_count == 1,
          {"process_calls": call_count, "new_page": incremental_result.page_id})
    check(
        "incremental_matches_full_batch_boxes",
        consistency["consistent"],
        {"pages_checked": consistency["pages_checked"],
         "differences": consistency["differences"][:10]},
    )

    # Re-read after incremental and re-evaluate GT over the stored batch.
    final_records = store.read_raw_records(batch_id)
    all_metas = _load_metas(all_page_dirs)
    final_gt = evaluate_ground_truth(final_records, all_metas, config.iou_accept)
    final_anom = evaluate_scenario_anomalies(final_records, all_metas)
    report["steps"]["final_store"] = {
        "records": len(final_records),
        "gt_coverage": {k: v["coverage"] for k, v in final_gt.items()},
        "scenario_accuracy": final_anom["accuracy"],
    }
    check("final_store_record_count", len(final_records) == len(batch_dirs) + len(incoming_dirs),
          {"records": len(final_records)})

    # 9. Dedup absorption self-check and error handling ---------------------
    dedup_check = _dedup_self_check()
    report["steps"]["dedup_self_check"] = dedup_check
    check("dedup_absorption_audit", dedup_check["ok"], dedup_check)

    error_check = _error_handling_checks(work)
    report["steps"]["error_handling"] = error_check
    check("decode_schema_error_codes", error_check["passed"], error_check["cases"])

    report["passed"] = not failures
    report["summary"] = {
        "gt_seal": report["steps"]["ground_truth"]["seal"],
        "gt_signature": report["steps"]["ground_truth"]["signature"],
        "scenario_anomaly_accuracy": anomaly_metrics["accuracy"],
        "incremental_consistent": consistency["consistent"],
        "incremental_process_calls": call_count,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
