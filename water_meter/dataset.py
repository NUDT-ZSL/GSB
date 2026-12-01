"""Readers for the deterministic dataset files."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass
class Dataset:
    data_dir: Path
    metadata: dict[str, Any]
    annotations: list[dict[str, Any]]
    train_images: np.ndarray
    train_labels: np.ndarray
    meter_images: np.ndarray
    ledger: list[dict[str, Any]]
    usage: dict[str, np.ndarray]
    ground_truth: dict[str, Any] | None

    @classmethod
    def load(cls, data_dir: str | Path) -> "Dataset":
        path = Path(data_dir)
        required = [
            path / "meta.json",
            path / "annotations.json",
            path / "characters.npz",
            path / "ledger.csv",
            path / "usage.csv",
        ]
        missing = [str(item) for item in required if not item.exists()]
        if missing:
            raise FileNotFoundError(
                "dataset is incomplete; run the generator first: " + ", ".join(missing)
            )
        metadata = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        annotation_data = json.loads(
            (path / "annotations.json").read_text(encoding="utf-8")
        )
        arrays = np.load(path / "characters.npz", allow_pickle=False)
        with (path / "ledger.csv").open(encoding="utf-8", newline="") as handle:
            ledger = list(csv.DictReader(handle))
        usage: dict[str, list[tuple[int, float]]] = {}
        with (path / "usage.csv").open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                usage.setdefault(row["meter_id"], []).append(
                    (int(row["hour_index"]), float(row["value_m3h"]))
                )
        usage_arrays = {
            meter_id: np.asarray([value for _, value in sorted(rows)], dtype=np.float64)
            for meter_id, rows in usage.items()
        }
        truth_path = path / "ground_truth.json"
        ground_truth = (
            json.loads(truth_path.read_text(encoding="utf-8"))
            if truth_path.exists()
            else None
        )
        return cls(
            data_dir=path,
            metadata=metadata,
            annotations=annotation_data["records"],
            train_images=arrays["train_images"],
            train_labels=arrays["train_labels"].astype(np.int64),
            meter_images=arrays["meter_images"],
            ledger=ledger,
            usage=usage_arrays,
            ground_truth=ground_truth,
        )

    @property
    def dataset_id(self) -> str:
        return str(self.metadata["dataset_id"])

    @property
    def meter_ids(self) -> list[str]:
        return [str(row["meter_id"]) for row in self.ledger]

    def annotation_image(self, record: dict[str, Any]) -> np.ndarray:
        image_set = record["image_set"]
        image_index = int(record["image_index"])
        if image_set == "train":
            return self.train_images[image_index]
        if image_set == "meter":
            return self.meter_images[image_index]
        raise ValueError(f"unknown image_set {image_set!r}")

    def meter_annotations(self, meter_id: str) -> list[dict[str, Any]]:
        records = [
            record
            for record in self.annotations
            if record["split"] == "inference" and record["meter_id"] == meter_id
        ]
        return sorted(records, key=lambda item: int(item["position"]))
