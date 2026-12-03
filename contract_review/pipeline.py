"""End-to-end processing, training, batch runs and incremental recompute."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .candidates import Candidate, build_candidates, deduplicate_candidates
from .config import Config
from .disambiguate import arbitrate
from .features import extract_embeddings
from .heatmap import segment_heatmap, smooth_normalize_heat
from .ingest import load_page_bundle
from .model import CLASSES, MILClassifier
from .storage import ResultStore, utc_now_iso
from .template import build_anomalies, detect_body_text_band_mask


@dataclass
class PageResult:
    """JSON-serializable per-page result plus timing metadata."""

    record: dict[str, Any]
    elapsed_ms: float = 0.0

    @property
    def page_id(self) -> str:
        return str(self.record["page_id"])

    def to_dict(self) -> dict[str, Any]:
        return self.record


def process_loaded_page(
    page_id: str,
    image: Image.Image,
    meta: dict[str, Any],
    gray_u8: np.ndarray,
    model: MILClassifier,
    config: Config,
    *,
    started_at: float | None = None,
) -> PageResult:
    """Run embedding -> MIL probabilities -> heatmaps -> candidates -> anomalies."""
    start = started_at if started_at is not None else time.perf_counter()
    embedding = extract_embeddings(gray_u8, config)
    probabilities = model.page_probabilities(embedding.features)

    class_kept: dict[str, list[Candidate]] = {}
    class_absorbed: dict[str, list[Candidate]] = {}
    heat_summaries: dict[str, dict[str, Any]] = {}

    for class_name in CLASSES:
        heat, heat_info = model.class_activation_heatmap(embedding.features, class_name)
        heat = smooth_normalize_heat(heat, config)
        components = segment_heatmap(
            heat, embedding.boxes, config, class_name, page_id=page_id
        )
        candidates = build_candidates(
            components, gray_u8, embedding.edge_mag, config, page_id
        )
        kept, absorbed = deduplicate_candidates(candidates, config)
        class_kept[class_name] = kept
        class_absorbed[class_name] = absorbed
        heat_summaries[class_name] = {
            "peak_activation": round(float(heat.max()), 6),
            "mean_activation": round(float(heat.mean()), 6),
            "component_count": len(components),
            "page_probability": round(float(heat_info["probability"]), 6),
            "logit": round(float(heat_info["logit"]), 6),
        }

    arbitration = arbitrate(class_kept["seal"], class_kept["signature"], config)
    band_mask, bands, band_info = detect_body_text_band_mask(gray_u8, config)
    selected = select_representatives(arbitration, config, probabilities)
    anomalies = build_anomalies(
        page_id, meta, arbitration, band_mask, config, selected=selected
    )

    all_stage_absorbed: list[dict[str, Any]] = []
    for class_name in CLASSES:
        for absorbed_candidate in class_absorbed[class_name]:
            payload = absorbed_candidate.to_dict()
            payload["dedup_stage"] = "within_class_threshold_candidates"
            all_stage_absorbed.append(payload)

    record: dict[str, Any] = {
        "page_id": page_id,
        "scenario": meta.get("scenario"),
        "template_version": config.template.version,
        "config_hash": config.detection_fingerprint(),
        "feature_fingerprint": config.feature_fingerprint(),
        "model_config_hash": model.config_fingerprint,
        "processed_at": utc_now_iso(),
        "predictions": {
            class_name: {
                "probability": round(float(probabilities[class_name]), 6),
                "present": bool(probabilities[class_name] >= config.decision_threshold),
            }
            for class_name in CLASSES
        },
        "weak_labels": meta.get("labels"),
        "heatmap_summary": heat_summaries,
        "candidates": {
            "seal": [candidate.to_dict() for candidate in arbitration.seal_candidates],
            "signature": [
                candidate.to_dict() for candidate in arbitration.signature_candidates
            ],
        },
        "dedup_absorbed": all_stage_absorbed,
        "conflicts": [pair.to_dict() for pair in arbitration.conflicts],
        "reclassified": arbitration.reclassified,
        "selected_candidates": {
            class_name: (candidate.candidate_id if candidate is not None else None)
            for class_name, candidate in selected.items()
        },
        "representative_gate": {
            "min_detection_score": config.min_detection_score,
            "shape_vote_gate": config.shape_vote_gate,
            "signature_presence_radius_px": config.signature_presence_radius_px,
        },
        "text_bands": band_info,
        "anomalies": anomalies,
        "review_status": "pending",
        "reviewer": None,
        "review_note": None,
        "reviewed_at": None,
    }
    elapsed = (time.perf_counter() - start) * 1000.0
    return PageResult(record=record, elapsed_ms=round(elapsed, 2))


def process_page_dir(
    page_dir: str | Path, model: MILClassifier, config: Config
) -> PageResult:
    image, meta, gray = load_page_bundle(page_dir)
    return process_loaded_page(
        meta["page_id"], image, meta, gray, model, config
    )


def canonical_candidate_keys(record: dict[str, Any]) -> list[tuple[str, int, int, int, int]]:
    """Canonical box multiset used for box-by-box consistency checks."""
    keys: list[tuple[str, int, int, int, int]] = []
    for class_name in CLASSES:
        for candidate in record.get("candidates", {}).get(class_name, []):
            box = candidate["box"]
            final_class = candidate.get("final_class", class_name)
            keys.append(
                (
                    final_class,
                    int(box[0]),
                    int(box[1]),
                    int(box[2]),
                    int(box[3]),
                )
            )
    return sorted(keys)


def select_representatives(
    arbitration: Any,
    config: Config,
    probabilities: dict[str, float] | None = None,  # noqa: ARG001
) -> dict[str, Candidate | None]:
    """Choose the compliance-check representative per class.

    Candidates are already score-ranked.  The representative must clear the
    fusion-score gate and the shape-vote gate, plus class-specific structural
    evidence: seals need a strong fitted outer-ring score; signatures need
    the horizontal-run frame reconstruction.  Signature representatives
    must additionally sit near the template signature slot; diffuse text-band
    responses far from the slot are treated as no signature block.
    """
    selected: dict[str, Candidate | None] = {}
    for class_name in CLASSES:
        candidates = (
            arbitration.seal_candidates
            if class_name == "seal"
            else arbitration.signature_candidates
        )
        chosen: Candidate | None = None
        for candidate in candidates:
            vote = float(candidate.evidence.get(f"shape_vote_{class_name}", 0.0))
            if candidate.score < config.min_detection_score:
                continue
            if vote < config.shape_vote_gate:
                continue
            if class_name == "seal":
                ring_score = float(candidate.evidence.get("circle_score", 0.0))
                if (
                    candidate.evidence.get("refine_method") != "circle_search"
                    or ring_score < config.seal_ring_floor
                    or vote < config.seal_shape_vote_gate
                ):
                    continue
            else:
                if candidate.evidence.get("refine_method") != "horizontal_run_reconstruction":
                    continue
            chosen = candidate
            break
        if chosen is not None and class_name == "signature":
            ref_center = config.template.signature_reference.center
            distance = float(
                np.hypot(
                    chosen.box.center[0] - ref_center[0],
                    chosen.box.center[1] - ref_center[1],
                )
            )
            if distance > config.signature_presence_radius_px:
                chosen = None
        selected[class_name] = chosen
    return selected


def compare_candidate_sets(
    stored: dict[str, Any], recomputed: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return box-level differences between two records of the same page."""
    from collections import Counter

    stored_keys = Counter(canonical_candidate_keys(stored))
    recomputed_keys = Counter(canonical_candidate_keys(recomputed))
    differences: list[dict[str, Any]] = []
    page_id = stored.get("page_id", recomputed.get("page_id", "UNKNOWN"))

    for key, count in (stored_keys - recomputed_keys).items():
        for _ in range(count):
            differences.append(
                {
                    "page_id": page_id,
                    "kind": "missing_in_recompute",
                    "class": key[0],
                    "stored_box": list(key[1:]),
                    "recomputed_box": None,
                }
            )
    for key, count in (recomputed_keys - stored_keys).items():
        for _ in range(count):
            differences.append(
                {
                    "page_id": page_id,
                    "kind": "missing_in_stored",
                    "class": key[0],
                    "stored_box": None,
                    "recomputed_box": list(key[1:]),
                }
            )
    return differences


class ContractReviewPipeline:
    """High-level facade used by CLI, acceptance script and tests."""

    def __init__(
        self,
        config: Config | None = None,
        store: ResultStore | str | Path | None = None,
        model: MILClassifier | None = None,
    ) -> None:
        self.config = config or Config()
        if isinstance(store, (str, Path)):
            store = ResultStore(store)
        self.store = store
        self.model = model

    # ------------------------------------------------------------- training
    def train(
        self,
        dataset_dir: str | Path,
        model_path: str | Path | None = None,
        *,
        seed: int = 1234,
        epochs: int | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> MILClassifier:
        from .synthetic import iter_page_dirs

        train_dir = Path(dataset_dir) / "train"
        page_dirs = iter_page_dirs(train_dir)
        if not page_dirs:
            raise FileNotFoundError(f"no training pages under {train_dir}")
        raw_pages: list[np.ndarray] = []
        labels: dict[str, list[int]] = {c: [] for c in CLASSES}
        for page_dir in page_dirs:
            _image, meta, gray = load_page_bundle(page_dir)
            embedding = extract_embeddings(gray, self.config)
            raw_pages.append(embedding.features)
            labels["seal"].append(int(meta["labels"]["seal"]))
            labels["signature"].append(int(meta["labels"]["signature"]))
            if progress:
                progress(f"loaded training page {meta['page_id']}")

        self.model = MILClassifier.train(
            raw_pages, labels, self.config, seed=seed, epochs=epochs
        )
        if model_path is not None:
            self.model.save(model_path)
        return self.model

    def load_model(self, model_path: str | Path) -> MILClassifier:
        self.model = MILClassifier.load(model_path)
        return self.model

    def require_model(self) -> MILClassifier:
        if self.model is None:
            raise RuntimeError("model not trained/loaded; call train() or load_model()")
        return self.model

    # ----------------------------------------------------------- processing
    def process_dir(self, page_dir: str | Path) -> PageResult:
        return process_page_dir(page_dir, self.require_model(), self.config)

    def run_batch(
        self,
        page_dirs: list[str | Path],
        batch_id: str,
        *,
        persist: bool = True,
        progress: Callable[[str], None] | None = None,
    ) -> list[PageResult]:
        model = self.require_model()
        results: list[PageResult] = []
        records: list[dict[str, Any]] = []
        for page_dir in page_dirs:
            result = process_page_dir(page_dir, model, self.config)
            results.append(result)
            records.append(result.record)
            if progress:
                progress(f"processed {result.page_id} in {result.elapsed_ms:.0f}ms")
        if persist and self.store is not None:
            self.store.save_batch(
                batch_id,
                records,
                self.config,
                model_info={
                    "config_fingerprint": model.config_fingerprint,
                    "feature_fingerprint": model.feature_fingerprint,
                    "train_info": model.train_info,
                },
                page_dirs=[str(Path(p).resolve()) for p in page_dirs],
            )
        return results

    def incremental_page(
        self,
        batch_id: str,
        page_dir: str | Path,
        *,
        persist: bool = True,
    ) -> PageResult:
        """Recompute exactly one newly arrived page and upsert its record."""
        if self.store is None and persist:
            raise RuntimeError("incremental_page requires a ResultStore")
        result = self.process_dir(page_dir)
        if persist and self.store is not None:
            self.store.upsert_record(batch_id, result.record)
            self.store.append_page_dir(batch_id, str(Path(page_dir).resolve()))
        return result

    def recompute_page_record(self, page_dir: str | Path) -> dict[str, Any]:
        return self.process_dir(page_dir).record

    # ----------------------------------------------------------- consistency
    def verify_consistency(
        self,
        batch_id: str,
        page_dirs: list[str | Path],
    ) -> dict[str, Any]:
        """Recompute every page and compare box sets with stored records."""
        if self.store is None:
            raise RuntimeError("verify_consistency requires a ResultStore")
        readback = self.store.read_batch(batch_id, self.config)
        stored_by_id = {record["page_id"]: record for record in readback["records"]}
        differences: list[dict[str, Any]] = []
        checked = 0
        checked_ids: list[str] = []
        for page_dir in page_dirs:
            recomputed = self.recompute_page_record(page_dir)
            page_id = recomputed["page_id"]
            checked += 1
            checked_ids.append(page_id)
            stored = stored_by_id.get(page_id)
            if stored is None:
                differences.append(
                    {
                        "page_id": page_id,
                        "kind": "missing_stored_record",
                        "class": None,
                        "stored_box": None,
                        "recomputed_box": None,
                    }
                )
                continue
            differences.extend(compare_candidate_sets(stored, recomputed))
        return {
            "batch_id": batch_id,
            "consistent": not differences,
            "pages_checked": checked,
            "checked_page_ids": checked_ids,
            "differences": differences,
            "checked_at": utc_now_iso(),
        }
