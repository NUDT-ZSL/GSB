"""Versioned local persistence for UV, seams and per-face error records."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
import json
import os
import re
import tempfile

from .distortion import DistortionResult
from .errors import RecordNotFoundError, VersionError, version_error
from .mesh import Mesh
from .optimize import OptimizationResult
from .parametric import UnwrapResult


RECORD_VERSION = 1
_VALID_RECORD_ID = re.compile(r"^[A-Za-z0-9._-]+$")


class RecordStore:
    """A local directory of atomic, versioned JSON records."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.records_dir = self.root / "records"

    def _path(self, record_id: str) -> Path:
        if not _VALID_RECORD_ID.match(record_id):
            raise ValueError(
                "record id must contain only letters, digits, dot, dash or underscore"
            )
        return self.records_dir / f"{record_id}.json"

    def exists(self, record_id: str) -> bool:
        return self._path(record_id).exists()

    def _read_raw(self, record_id: str) -> dict[str, Any]:
        path = self._path(record_id)
        if not path.exists():
            raise RecordNotFoundError(
                "E_RECORD_NOT_FOUND",
                "record does not exist",
                {"record_id": record_id, "path": str(path)},
            )
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VersionError(
                "E_VERSION",
                "record is unreadable or corrupt",
                {"record_id": record_id, "path": str(path), "exception": str(exc)},
            )
        if not isinstance(payload, Mapping):
            raise VersionError(
                "E_VERSION",
                "record root is not an object",
                {"record_id": record_id},
            )
        return dict(payload)

    def _validate_version_and_fingerprint(
        self,
        payload: Mapping[str, Any],
        *,
        record_id: str,
        expected_fingerprint: str | None,
        expected_version: int,
    ) -> None:
        actual_version = payload.get("record_version")
        actual_fingerprint = payload.get("mesh_fingerprint")
        if actual_version != expected_version:
            raise version_error(
                "record version does not match the current store version",
                {
                    "record_id": record_id,
                    "record_version": actual_version,
                    "expected_version": expected_version,
                },
            )
        if expected_fingerprint is not None and actual_fingerprint != expected_fingerprint:
            raise version_error(
                "record mesh fingerprint does not match the current mesh",
                {
                    "record_id": record_id,
                    "record_mesh_fingerprint": actual_fingerprint,
                    "current_mesh_fingerprint": expected_fingerprint,
                },
            )

    def save(
        self,
        record_id: str,
        mesh: Mesh,
        optimization: OptimizationResult,
        *,
        texture_digest: str | None = None,
        parameters: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.save_result(
            record_id,
            mesh,
            optimization.final_unwrap,
            optimization.final_distortion,
            seam_length=optimization.seam_length,
            optimization_target=optimization.target,
            rounds=optimization.rounds,
            texture_digest=texture_digest,
            parameters=parameters,
            extra=extra,
        )

    def save_result(
        self,
        record_id: str,
        mesh: Mesh,
        unwrap: UnwrapResult,
        distortion: DistortionResult,
        *,
        seam_length: float | None = None,
        optimization_target: float | None = None,
        rounds: list[dict] | tuple[dict, ...] | None = None,
        texture_digest: str | None = None,
        parameters: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = self._path(record_id)
        fingerprint = mesh.fingerprint()
        if path.exists():
            existing = self._read_raw(record_id)
            self._validate_version_and_fingerprint(
                existing,
                record_id=record_id,
                expected_fingerprint=fingerprint,
                expected_version=RECORD_VERSION,
            )
        if seam_length is None:
            # Compute explicitly so records are self-contained even when the
            # caller only has an UnwrapResult.
            import numpy as np

            seam_length = float(
                sum(
                    np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
                    for a, b in unwrap.cut_edges
                )
            )
        payload: dict[str, Any] = {
            "record_id": record_id,
            "record_version": RECORD_VERSION,
            "mesh_fingerprint": fingerprint,
            "parameters": dict(parameters or mesh.constraints.to_dict()),
            "seam_length": float(seam_length),
            "optimization_target": (
                float(optimization_target) if optimization_target is not None else None
            ),
            "weighted_angle_error": float(distortion.weighted_angle_error),
            "weighted_area_error": float(distortion.weighted_area_error),
            "weighted_rms_stretch": float(distortion.weighted_rms_stretch),
            "max_angle_error": float(distortion.max_angle_error),
            "max_area_error": float(distortion.max_area_error),
            "cuts": [list(e) for e in sorted(unwrap.cut_edges)],
            "uv_vertices": list(unwrap.uv_vertices),
            "face_uv_vertex_ids": unwrap.face_uv_vertex_ids.tolist(),
            "face_uv": unwrap.face_uv.tolist(),
            "per_face_errors": [
                {
                    "face": int(row[0]),
                    "component": int(row[1]),
                    "area_3d": float(row[9]),
                    "uv_area": float(row[10]),
                    "area_ratio": float(row[4]),
                    "area_distortion_log": float(row[3]),
                    "area_ratio_final_uv": float(row[11]),
                    "area_distortion_log_final_uv": float(row[12]),
                    "angle_distortion_radians": float(row[2]),
                    "angle_distortion_degrees": float(row[2]) * 57.29577951308232,
                    "angle_distortion_mean": float(row[7]),
                    "uv_orientation": int(row[8]),
                }
                for row in distortion.per_face
            ],
            "exceeded_faces": list(distortion.exceeded_faces),
            "optimization_rounds": list(rounds or []),
            "texture_digest": texture_digest,
            "extra": dict(extra or {}),
        }
        self.records_dir.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        handle_fd, temporary_name = tempfile.mkstemp(
            prefix=f".{record_id}.", dir=self.records_dir, text=True
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
                handle.write(serialized + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return payload

    def load(
        self,
        record_id: str,
        mesh: Mesh | None = None,
        *,
        expected_fingerprint: str | None = None,
        expected_version: int = RECORD_VERSION,
    ) -> dict[str, Any]:
        payload = self._read_raw(record_id)
        if mesh is not None:
            if expected_fingerprint is not None and expected_fingerprint != mesh.fingerprint():
                raise version_error(
                    "mesh does not match the fingerprint supplied by the caller",
                    {
                        "provided_fingerprint": expected_fingerprint,
                        "current_mesh_fingerprint": mesh.fingerprint(),
                    },
                )
            expected_fingerprint = mesh.fingerprint()
        self._validate_version_and_fingerprint(
            payload,
            record_id=record_id,
            expected_fingerprint=expected_fingerprint,
            expected_version=expected_version,
        )
        return payload

    def compare(
        self,
        record_id_a: str,
        record_id_b: str,
        mesh: Mesh | None = None,
        *,
        expected_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        record_a = self.load(
            record_id_a,
            mesh=mesh,
            expected_fingerprint=expected_fingerprint,
        )
        record_b = self.load(
            record_id_b,
            mesh=mesh,
            expected_fingerprint=expected_fingerprint,
        )

        def difference(key: str) -> float:
            return float(record_b[key]) - float(record_a[key])

        cuts_a = {tuple(edge) for edge in record_a["cuts"]}
        cuts_b = {tuple(edge) for edge in record_b["cuts"]}
        return {
            "record_a": record_id_a,
            "record_b": record_id_b,
            "mesh_fingerprint": record_a["mesh_fingerprint"],
            "seam_count_a": len(cuts_a),
            "seam_count_b": len(cuts_b),
            "seam_length_a": float(record_a["seam_length"]),
            "seam_length_b": float(record_b["seam_length"]),
            "seam_length_difference": difference("seam_length"),
            "weighted_angle_error_a": float(record_a["weighted_angle_error"]),
            "weighted_angle_error_b": float(record_b["weighted_angle_error"]),
            "weighted_angle_error_difference": difference("weighted_angle_error"),
            "weighted_area_error_a": float(record_a["weighted_area_error"]),
            "weighted_area_error_b": float(record_b["weighted_area_error"]),
            "weighted_area_error_difference": difference("weighted_area_error"),
            "weighted_rms_stretch_a": float(record_a["weighted_rms_stretch"]),
            "weighted_rms_stretch_b": float(record_b["weighted_rms_stretch"]),
            "weighted_rms_stretch_difference": difference("weighted_rms_stretch"),
            "edges_added_in_b": [
                list(edge) for edge in sorted(cuts_b - cuts_a)
            ],
            "edges_removed_from_a": [
                list(edge) for edge in sorted(cuts_a - cuts_b)
            ],
        }
