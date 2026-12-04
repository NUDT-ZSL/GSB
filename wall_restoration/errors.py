from __future__ import annotations

from typing import Any


class RestorationError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        layer: str | None = None,
        parameter: str | None = None,
        coordinate: list[int] | None = None,
        coordinates: list[list[int]] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = layer
        self.parameter = parameter
        self.coordinate = coordinate
        self.coordinates = coordinates or ([] if coordinate is None else [coordinate])
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.layer is not None:
            payload["layer"] = self.layer
        if self.parameter is not None:
            payload["parameter"] = self.parameter
        if self.coordinate is not None:
            payload["coordinate"] = self.coordinate
        if self.coordinates:
            payload["coordinates"] = self.coordinates
        if self.details:
            payload["details"] = self.details
        return payload


class MaskValidationError(RestorationError):
    def __init__(self, message: str, **kwargs: Any) -> None:
        super().__init__("E_MASK", message, **kwargs)


class ParameterError(RestorationError):
    def __init__(self, message: str, parameter: str, **kwargs: Any) -> None:
        super().__init__("E_PARAM", message, parameter=parameter, **kwargs)


class SnapshotError(RestorationError):
    def __init__(self, message: str, **kwargs: Any) -> None:
        super().__init__("E_SNAPSHOT", message, **kwargs)


class SnapshotStaleError(SnapshotError):
    def __init__(self, loaded_id: str, current_id: str) -> None:
        super().__init__(
            "Persisted snapshot parameters are stale for the current mapping version.",
            details={"loaded_version_id": loaded_id, "current_version_id": current_id},
        )
