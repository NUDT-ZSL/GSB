from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import SAMPLE_ROOT


class SampleLoader:
    """Loads curated corpora and human labels from separate directories."""

    def __init__(self, root: Path = SAMPLE_ROOT) -> None:
        self.root = Path(root)
        self.cases_dir = self.root / "cases"
        self.annotations_dir = self.root / "annotations"

    def _case_files(self) -> list[Path]:
        if not self.cases_dir.exists():
            return []
        return sorted(self.cases_dir.glob("*.json"))

    def _annotation_for(self, case_file: Path, case_id: str) -> Path | None:
        candidates = [
            self.annotations_dir / case_file.name,
            self.annotations_dir / f"{case_file.stem}_annotation.json",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        if self.annotations_dir.exists():
            for candidate in sorted(self.annotations_dir.glob("*.json")):
                try:
                    value = json.loads(candidate.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                if str(value.get("case_id", "")) == case_id:
                    return candidate
        return None

    def list_samples(self) -> list[dict[str, Any]]:
        samples: list[dict[str, Any]] = []
        for case_file in self._case_files():
            try:
                payload = json.loads(case_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            case_id = str(payload.get("case_id", case_file.stem))
            annotation_file = self._annotation_for(case_file, case_id)
            samples.append(
                {
                    "sample_id": case_file.stem.removesuffix("_input"),
                    "case_id": case_id,
                    "title": payload.get("title", ""),
                    "paragraph_count": len(payload.get("paragraphs", [])),
                    "input_path": str(case_file),
                    "annotation_path": str(annotation_file) if annotation_file else None,
                    "has_annotation": annotation_file is not None,
                }
            )
        return samples

    def load(self, sample_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        samples = self.list_samples()
        selected = next(
            (
                sample
                for sample in samples
                if sample_id
                in {
                    sample["sample_id"],
                    sample["case_id"],
                    Path(sample["input_path"]).stem,
                }
            ),
            None,
        )
        if selected is None:
            raise KeyError(sample_id)
        payload = json.loads(
            Path(selected["input_path"]).read_text(encoding="utf-8")
        )
        annotation = None
        if selected["annotation_path"]:
            annotation = json.loads(
                Path(selected["annotation_path"]).read_text(encoding="utf-8")
            )
        return payload, annotation

    def annotation(self, sample_id: str) -> dict[str, Any] | None:
        _, annotation = self.load(sample_id)
        return annotation
