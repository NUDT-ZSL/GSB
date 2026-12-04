"""Business errors used by the garment UV pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class GarmentUVError(Exception):
    """An error carrying a stable business code and diagnostic payload."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    partial: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "code": self.code,
            "message": self.message,
            "details": _json_safe(self.details),
        }
        if self.partial is not None:
            payload["partial"] = _json_safe(self.partial)
        return payload


class MeshIndexError(GarmentUVError):
    pass


class MeshManifoldError(GarmentUVError):
    pass


class MeshDegenerateError(GarmentUVError):
    pass


class SeamError(GarmentUVError):
    pass


class ConstraintError(GarmentUVError):
    pass


class TopologyError(GarmentUVError):
    pass


class VersionError(GarmentUVError):
    pass


class RecordNotFoundError(GarmentUVError):
    pass


class TextureError(GarmentUVError):
    pass


def index_error(message: str, details: dict[str, Any], partial: dict[str, Any] | None = None) -> MeshIndexError:
    return MeshIndexError("E_INDEX", message, details, partial)


def manifold_error(message: str, details: dict[str, Any], partial: dict[str, Any] | None = None) -> MeshManifoldError:
    return MeshManifoldError("E_MANIFOLD", message, details, partial)


def degenerate_error(message: str, details: dict[str, Any], partial: dict[str, Any] | None = None) -> MeshDegenerateError:
    return MeshDegenerateError("E_DEGENERATE", message, details, partial)


def topology_error(message: str, details: dict[str, Any]) -> TopologyError:
    return TopologyError("E_TOPOLOGY", message, details)


def version_error(message: str, details: dict[str, Any]) -> VersionError:
    return VersionError("E_VERSION", message, details)


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
