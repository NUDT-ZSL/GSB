from __future__ import annotations

from typing import Any

from .config import PruneConfig
from .errors import E_PARA, BusinessError

LABEL_ORDER = ("tent", "generator", "water", "kit")

LABEL_GROUPS = {
    "tent": ("shelter", "遮避住宿"),
    "generator": ("energy", "电力保障"),
    "water": ("water_safety", "饮水安全"),
    "kit": ("medical", "医疗救护"),
}


def label_routes(config: PruneConfig) -> dict[str, dict[str, list[int]]]:
    routes: dict[str, dict[str, list[int]]] = {
        "tent": {
            "attn.out": [0, 1, 2, 3],
            "ffn.fc1": list(range(0, 8)),
            "ffn.fc2": [0, 1, 2, 3],
        },
        "generator": {
            "attn.out": [8, 9, 10, 11],
            "ffn.fc1": list(range(16, 24)),
            "ffn.fc2": [8, 9, 10, 11],
        },
        "water": {
            "attn.out": [16, 17, 18, 19],
            "ffn.fc1": list(range(32, 40)),
            "ffn.fc2": [16, 17, 18, 19],
        },
        "kit": {
            "attn.out": [24, 25, 26, 27],
            "ffn.fc1": list(range(48, 56)),
            "ffn.fc2": [24, 25, 26, 27],
        },
    }
    limits = {"attn.out": config.d_model, "ffn.fc1": config.ffn_dim, "ffn.fc2": config.d_model}
    for label_id, layer_routes in routes.items():
        for layer_name, channels in layer_routes.items():
            if any(index < 0 or index >= limits[layer_name] for index in channels):
                raise BusinessError(
                    E_PARA,
                    "structured route channel is outside model width",
                    {"label_id": label_id, "layer_name": layer_name, "channels": channels, "width": limits[layer_name]},
                )
    return routes


def critical_channels_for_sample(
    label_id: str, dependency_type: str, config: PruneConfig
) -> dict[str, list[int]]:
    routes = label_routes(config)[label_id]
    if dependency_type == "standard":
        return {layer_name: list(channels) for layer_name, channels in routes.items()}
    if dependency_type == "narrow":
        return {layer_name: list(channels[:2]) for layer_name, channels in routes.items()}
    if dependency_type == "uniform":
        return {
            "attn.out": list(range(config.d_model)),
            "ffn.fc1": list(range(config.ffn_dim)),
            "ffn.fc2": list(range(config.d_model)),
        }
    raise BusinessError(E_PARA, f"unknown dependency type: {dependency_type}")


def route_evidence_summary(report_routes: dict[str, Any]) -> dict[str, Any]:
    return report_routes
