from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class SequenceProfile:
    name: str
    padding_ratio: float
    min_length: int
    max_length: int
    max_to_min_ratio: int

    def as_dict(self) -> dict:
        return asdict(self)


PROFILE_STANDARD = SequenceProfile(
    name="baseline",
    padding_ratio=0.20,
    min_length=16,
    max_length=128,
    max_to_min_ratio=8,
)

PROFILE_STRESS = SequenceProfile(
    name="stress",
    padding_ratio=0.40,
    min_length=8,
    max_length=160,
    max_to_min_ratio=20,
)

_PROFILES = {
    PROFILE_STANDARD.name: PROFILE_STANDARD,
    PROFILE_STRESS.name: PROFILE_STRESS,
}


def get_profile(name: str) -> SequenceProfile:
    try:
        return _PROFILES[name]
    except KeyError as exc:
        choices = ", ".join(sorted(_PROFILES))
        raise ValueError(f"unknown profile {name!r}; choose from {choices}") from exc


@dataclass(frozen=True)
class DatasetSpec:
    seed: int = 20261209
    device_count: int = 1024
    samples_per_device: int = 3
    conv_channels: int = 192
    conv_kernel: int = 15
    feature_chunk_size: int = 512

    def as_dict(self) -> dict:
        return asdict(self)
