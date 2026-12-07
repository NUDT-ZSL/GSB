"""VRAM-aware enumeration of draft/target model pairs."""

from __future__ import annotations

from typing import Any

import numpy as np


class ResidencyError(ValueError):
    """Raised when no valid model pair or switch target fits the budget."""


def _models_by_kind(models: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    key = f"{kind}_models"
    values = models.get(key)
    if not isinstance(values, list) or not values:
        raise ResidencyError(f"{key} must be a non-empty list")
    result: list[dict[str, Any]] = []
    for index, model in enumerate(values):
        version = str(model.get("version", "")).strip()
        if not version:
            raise ResidencyError(f"{key}[{index}] has no version")
        if str(model.get("kind", kind)) != kind:
            raise ResidencyError(f"{version} is declared as {model.get('kind')}, expected {kind}")
        vram = float(model.get("vram_mb", -1))
        if not np.isfinite(vram) or vram < 0:
            raise ResidencyError(f"{version} has an invalid vram_mb declaration")
        normalized = dict(model)
        normalized["version"] = version
        normalized["kind"] = kind
        normalized["vram_mb"] = vram
        normalized["_declaration_index"] = index
        result.append(normalized)
    return result


def enumerate_residency(models: dict[str, Any]) -> dict[str, Any]:
    budget = float(models.get("budget_mb", -1))
    overhead = float(models.get("runtime_overhead_mb", 0.0))
    if not np.isfinite(budget) or budget <= 0:
        raise ResidencyError("budget_mb must be a positive finite number")
    if not np.isfinite(overhead) or overhead < 0:
        raise ResidencyError("runtime_overhead_mb must be a non-negative finite number")

    drafts = _models_by_kind(models, "draft")
    targets = _models_by_kind(models, "target")
    estimates: list[dict[str, Any]] = []

    for draft in drafts:
        for target in targets:
            components = np.asarray(
                [draft["vram_mb"], target["vram_mb"], overhead], dtype=np.float64
            )
            estimated_mb = float(np.sum(components))
            within_budget = bool(estimated_mb <= budget)
            margin_mb = float(budget - estimated_mb)
            rejection_reason = None
            if not within_budget:
                rejection_reason = (
                    f"VRAM budget exceeded: draft {draft['vram_mb']:.1f} MB + "
                    f"target {target['vram_mb']:.1f} MB + runtime {overhead:.1f} MB "
                    f"= {estimated_mb:.1f} MB, over by {-margin_mb:.1f} MB"
                )
            estimates.append(
                {
                    "pair_id": f"{draft['version']}|{target['version']}",
                    "draft_version": draft["version"],
                    "target_version": target["version"],
                    "components_mb": {
                        "draft": float(components[0]),
                        "target": float(components[1]),
                        "runtime_overhead": float(components[2]),
                    },
                    "estimated_mb": estimated_mb,
                    "budget_mb": budget,
                    "margin_mb": margin_mb,
                    "within_budget": within_budget,
                    "rejected": not within_budget,
                    "rejection_reason": rejection_reason,
                    "priority": int(draft.get("priority", 0)) + int(target.get("priority", 0)),
                    "declaration_order": [
                        draft["_declaration_index"],
                        target["_declaration_index"],
                    ],
                }
            )

    viable = [item for item in estimates if item["within_budget"]]
    if not viable:
        raise ResidencyError(
            f"no draft/target pair fits budget_mb={budget:.1f} with runtime overhead {overhead:.1f}"
        )

    policy = models.get("selection_policy", "declaration_order")
    if policy == "declaration_order":
        chosen = min(viable, key=lambda item: tuple(item["declaration_order"]))
    elif policy == "min_vram":
        chosen = min(
            viable,
            key=lambda item: (item["estimated_mb"], tuple(item["declaration_order"])),
        )
    elif policy == "max_priority":
        chosen = max(
            viable,
            key=lambda item: (
                item["priority"],
                -item["estimated_mb"],
                -item["declaration_order"][0],
                -item["declaration_order"][1],
            ),
        )
    else:
        raise ResidencyError(f"unsupported selection_policy: {policy}")

    return {
        "budget_mb": budget,
        "runtime_overhead_mb": overhead,
        "selection_policy": policy,
        "estimates": estimates,
        "allowed_pairs": [item["pair_id"] for item in viable],
        "rejected_pairs": [item["pair_id"] for item in estimates if item["rejected"]],
        "selected_pair": dict(chosen),
        "selected_margin_mb": chosen["margin_mb"],
    }


def build_residency_plan(models: dict[str, Any]) -> dict[str, Any]:
    return enumerate_residency(models)


def find_version(models: dict[str, Any], kind: str, version: str) -> dict[str, Any]:
    for model in _models_by_kind(models, kind):
        if model["version"] == version:
            return model
    raise ResidencyError(f"unknown {kind} version: {version}")


def validate_pair(models: dict[str, Any], draft_version: str, target_version: str) -> dict[str, Any]:
    draft = find_version(models, "draft", draft_version)
    target = find_version(models, "target", target_version)
    budget = float(models.get("budget_mb", -1))
    overhead = float(models.get("runtime_overhead_mb", 0.0))
    components = np.asarray([draft["vram_mb"], target["vram_mb"], overhead], dtype=np.float64)
    estimated_mb = float(np.sum(components))
    margin_mb = float(budget - estimated_mb)
    if estimated_mb > budget:
        raise ResidencyError(
            f"pair {draft_version}|{target_version} needs {estimated_mb:.1f} MB, "
            f"over budget by {-margin_mb:.1f} MB"
        )
    return {
        "pair_id": f"{draft_version}|{target_version}",
        "draft_version": draft_version,
        "target_version": target_version,
        "estimated_mb": estimated_mb,
        "budget_mb": budget,
        "margin_mb": margin_mb,
        "components_mb": {
            "draft": float(draft["vram_mb"]),
            "target": float(target["vram_mb"]),
            "runtime_overhead": overhead,
        },
    }

