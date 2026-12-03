from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import read_json, write_json


class VectorStore:
    """Persistent normalized fragment vector library with reference/query roles."""

    def __init__(
        self,
        embedding_train: np.ndarray,
        embedding_validation: np.ndarray,
        train_segments: list[dict[str, Any]],
        validation_segments: list[dict[str, Any]],
        defect_records: list[dict[str, Any]],
        config_fingerprint: str,
        normalization: dict[str, Any],
        query_parameters: dict[str, Any],
        defect_record_embeddings: np.ndarray | None = None,
    ) -> None:
        self.embedding_train = embedding_train
        self.embedding_validation = embedding_validation
        self.train_segments = train_segments
        self.validation_segments = validation_segments
        self.defect_records = defect_records
        self.config_fingerprint = config_fingerprint
        self.normalization = normalization
        self.query_parameters = query_parameters
        self.defect_record_embeddings = defect_record_embeddings
        self.train_id_to_row = {seg["segment_id"]: row for row, seg in enumerate(train_segments)}
        self.validation_id_to_row = {
            seg["segment_id"]: row for row, seg in enumerate(validation_segments)
        }

    def save(self, run_dir: str | Path) -> dict[str, Path]:
        store_dir = Path(run_dir) / "vector_store"
        store_dir.mkdir(parents=True, exist_ok=True)
        npz_path = store_dir / "vector_store.npz"
        np.savez_compressed(
            npz_path,
            embedding_train=self.embedding_train,
            embedding_validation=self.embedding_validation,
            train_ids=np.array([seg["segment_id"] for seg in self.train_segments], dtype=str),
            validation_ids=np.array(
                [seg["segment_id"] for seg in self.validation_segments], dtype=str
            ),
            config_fingerprint=np.array(self.config_fingerprint, dtype=str),
            defect_record_embeddings=(
                self.defect_record_embeddings
                if self.defect_record_embeddings is not None
                else np.zeros((0, self.embedding_train.shape[1]))
            ),
        )
        metadata_path = store_dir / "vector_store_metadata.json"
        write_json(
            metadata_path,
            {
                "store_type": "normalized_temporal_contrastive_fragment_library_v1",
                "config_fingerprint": self.config_fingerprint,
                "embedding_dim": int(self.embedding_train.shape[1]),
                "reference_count": int(self.embedding_train.shape[0]),
                "validation_count": int(self.embedding_validation.shape[0]),
                "query_parameters": self.query_parameters,
                "normalization": self.normalization,
                "train_segments": self.train_segments,
                "validation_segments": self.validation_segments,
                "defect_records": self.defect_records,
            },
        )
        return {"vector_store_npz": npz_path, "vector_store_metadata": metadata_path}

    @classmethod
    def load(cls, run_dir: str | Path) -> "VectorStore":
        run_path = Path(run_dir)
        npz_path = run_path / "vector_store" / "vector_store.npz"
        metadata_path = run_path / "vector_store" / "vector_store_metadata.json"
        if not npz_path.is_file() or not metadata_path.is_file():
            from .errors import BusinessError

            raise BusinessError("E_VECTOR_STORE_NOT_FOUND", f"向量库文件不完整: {run_path / 'vector_store'}", 3)

        metadata = read_json(metadata_path)
        with np.load(npz_path, allow_pickle=False) as data:
            return cls(
                embedding_train=np.array(data["embedding_train"], copy=True),
                embedding_validation=np.array(data["embedding_validation"], copy=True),
                train_segments=metadata["train_segments"],
                validation_segments=metadata["validation_segments"],
                defect_records=metadata["defect_records"],
                config_fingerprint=str(data["config_fingerprint"]),
                normalization=metadata["normalization"],
                query_parameters=metadata.get(
                    "query_parameters", {"support_top_k": 10, "vote_power": 4.0}
                ),
                defect_record_embeddings=(
                    np.array(data["defect_record_embeddings"], copy=True)
                    if "defect_record_embeddings" in data.files
                    and data["defect_record_embeddings"].shape[0] > 0
                    else None
                ),
            )
