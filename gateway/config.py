"""Hot-reloadable gateway configuration.

Every adjudication asks the manager for a fresh snapshot. A malformed or
partially-written configuration never crashes a worker: if a previous valid
snapshot exists it is used as a last-known-good fallback, otherwise the caller
receives an explicit unusable snapshot and rejects with CONFIG_INVALID.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import threading
from typing import Any, Mapping


DEFAULT_WINDOW_SECONDS = 30
MAX_WINDOW_SECONDS = 31_536_000


@dataclass(frozen=True)
class ConfigSnapshot:
    window_seconds: int
    clock_offset_seconds: int
    keys: Mapping[str, str]
    version: str
    status: str
    error: str | None = None
    warnings: tuple[str, ...] = ()
    usable: bool = True


class ConfigManager:
    def __init__(
        self,
        config_path: str | Path,
        *,
        clock_offset_override: int = 0,
    ) -> None:
        self.config_path = Path(config_path)
        self.clock_offset_override = int(clock_offset_override)
        self._last_good: ConfigSnapshot | None = None
        self._lock = threading.Lock()

    def snapshot(self) -> ConfigSnapshot:
        with self._lock:
            try:
                raw_bytes = self.config_path.read_bytes()
                parsed = json.loads(raw_bytes.decode("utf-8"))
                snapshot = self._parse(parsed, raw_bytes)
                self._last_good = snapshot
                return snapshot
            except FileNotFoundError as exc:
                error = f"configuration file not found: {self.config_path}"
                return self._fallback(error)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                return self._fallback(f"invalid configuration: {exc}")
            except Exception as exc:  # Defensive: configuration must never kill a worker.
                return self._fallback(f"configuration load failure: {exc}")

    def _fallback(self, error: str) -> ConfigSnapshot:
        if self._last_good is not None:
            return ConfigSnapshot(
                window_seconds=self._last_good.window_seconds,
                clock_offset_seconds=self._last_good.clock_offset_seconds,
                keys=self._last_good.keys,
                version=self._last_good.version,
                status="RECOVERED_LAST_KNOWN_GOOD",
                error=error,
                warnings=self._last_good.warnings,
                usable=True,
            )
        return ConfigSnapshot(
            window_seconds=DEFAULT_WINDOW_SECONDS,
            clock_offset_seconds=self.clock_offset_override,
            keys={},
            version="unavailable",
            status="CONFIG_INVALID",
            error=error,
            usable=False,
        )

    def _parse(
        self, parsed: Any, raw_bytes: bytes
    ) -> ConfigSnapshot:
        if not isinstance(parsed, dict):
            raise ValueError("configuration root must be an object")

        window_value = None
        for key in (
            "time_window_seconds",
            "window_seconds",
            "allowed_window_seconds",
        ):
            if key in parsed:
                window_value = parsed[key]
                break
        if window_value is None:
            raise ValueError("time_window_seconds is required")
        if isinstance(window_value, bool) or not isinstance(window_value, int):
            raise ValueError("time_window_seconds must be an integer")
        if not 1 <= window_value <= MAX_WINDOW_SECONDS:
            raise ValueError(
                f"time_window_seconds must be between 1 and {MAX_WINDOW_SECONDS}"
            )

        clock_value = parsed.get("clock_offset_seconds", 0)
        if isinstance(clock_value, bool) or not isinstance(clock_value, int):
            raise ValueError("clock_offset_seconds must be an integer")

        warnings: list[str] = []
        keys_value = parsed.get("keys", {})
        if keys_value is None:
            keys_value = {}
        if not isinstance(keys_value, dict):
            raise ValueError("keys must be an object")
        if not keys_value:
            warnings.append("keys configuration is empty or missing")

        keys: dict[str, str] = {}
        for key_id, entry in keys_value.items():
            if not isinstance(key_id, str) or not key_id:
                warnings.append("ignored a key with an invalid key identifier")
                continue
            secret: Any
            enabled = True
            if isinstance(entry, str):
                secret = entry
            elif isinstance(entry, dict):
                secret = entry.get("secret")
                enabled = entry.get("enabled", True)
            else:
                warnings.append(f"ignored malformed key entry for {key_id!r}")
                continue
            if not enabled:
                continue
            if not isinstance(secret, str) or not secret:
                warnings.append(f"ignored key {key_id!r} without a usable secret")
                continue
            keys[key_id] = secret

        version_source = {
            "file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "clock_offset_override": self.clock_offset_override,
        }
        version = hashlib.sha256(
            json.dumps(
                version_source, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()

        return ConfigSnapshot(
            window_seconds=window_value,
            clock_offset_seconds=clock_value + self.clock_offset_override,
            keys=keys,
            version=version,
            status="VALID" if not warnings else "VALID_WITH_WARNINGS",
            warnings=tuple(warnings),
            usable=True,
        )
