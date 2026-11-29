"""Negotiation, failover, payload compression, and per-request evidence."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from .codecs import codec_backend, codec_capabilities, compress_payload, decompress_payload
from .constants import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    FAILURE_ORIGINS,
    INTERFACE_LABELS,
)
from .model import DonationModel


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sorted_encodings(values: Iterable[str]) -> list[str]:
    return sorted(set(values))


def _mismatch_detail(
    client_encodings: list[str], upstream_encodings: list[str]
) -> dict[str, Any]:
    client_set = set(client_encodings)
    upstream_set = set(upstream_encodings)
    return {
        "client_decodable_encodings": list(client_encodings),
        "upstream_available_encodings": list(upstream_encodings),
        "intersection": [],
        "client_only_encodings": sorted(client_set - upstream_set),
        "upstream_only_encodings": sorted(upstream_set - client_set),
        "mismatch_pairs": [
            {"client_encoding": client, "upstream_encoding": upstream}
            for client in client_encodings
            for upstream in upstream_encodings
        ],
    }


def _rank_candidates(
    intersection: list[str], weights: dict[str, int | float]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    ranked = sorted(
        (
            {"encoding": encoding, "weight": weights.get(encoding, 0)}
            for encoding in intersection
        ),
        key=lambda item: (-item["weight"], item["encoding"]),
    )
    for index, item in enumerate(ranked, start=1):
        item["rank"] = index
    comparisons: list[dict[str, Any]] = []
    for left, right in zip(ranked, ranked[1:]):
        if left["weight"] > right["weight"]:
            rule = "weight_desc"
        elif left["weight"] == right["weight"]:
            rule = "encoding_lexicographic_asc"
        else:
            rule = "unexpected_weight_asc"
        comparisons.append(
            {
                "left": left["encoding"],
                "left_weight": left["weight"],
                "right": right["encoding"],
                "right_weight": right["weight"],
                "winner": left["encoding"],
                "rule": rule,
            }
        )
    eliminated: list[dict[str, Any]] = []
    if ranked:
        winner = ranked[0]
        for item in ranked[1:]:
            if item["weight"] < winner["weight"]:
                reason = "lower_preference_weight"
            elif item["weight"] == winner["weight"] and item["encoding"] > winner[
                "encoding"
            ]:
                reason = "tie_break_lexicographic"
            else:
                reason = "deterministically_after_selected"
            eliminated.append(
                {
                    "encoding": item["encoding"],
                    "weight": item["weight"],
                    "reason": reason,
                    "selected_encoding": winner["encoding"],
                }
            )
    return ranked, comparisons, eliminated


def negotiate_stage(
    *,
    stage_name: str,
    model: DonationModel,
    request: dict[str, Any],
    instance_id: str,
    route_valid: bool = True,
) -> dict[str, Any]:
    client_encodings = _sorted_encodings(
        model.client_encodings(request["client_id"])
    )
    weights = model.client_weights(request["client_id"])
    policy = model.interface_policy(instance_id, request["interface_type"])
    interface_declared = policy is not None
    if policy is None:
        available: list[str] = []
        allow_fallback = False
        levels: dict[str, int] = {}
    else:
        available = _sorted_encodings(policy["available_encodings"])
        allow_fallback = bool(policy["allow_plaintext_fallback"])
        levels = dict(policy["compression_levels"])
    intersection = sorted(set(client_encodings) & set(available))
    ranked, comparisons, eliminated = _rank_candidates(intersection, weights)

    selected: str | None = None
    selected_weight: int | float | None = None
    plaintext_fallback = False
    fallback_policy_used = False
    transmittable = False
    client_can_decode = False
    failure_reason: str | None = None
    selection_reason = ""
    mismatch_detail: dict[str, Any] | None = None
    preference_order_passed = True

    if not route_valid:
        failure_reason = "invalid_failover_route"
        selection_reason = "failover_route_invalid"
        mismatch_detail = _mismatch_detail(client_encodings, available)
    elif intersection:
        selected = ranked[0]["encoding"]
        selected_weight = ranked[0]["weight"]
        transmittable = True
        client_can_decode = selected in client_encodings
        if selected == "identity":
            plaintext_fallback = True
            selection_reason = (
                "identity_only" if intersection == ["identity"] else "identity_selected_by_preference"
            )
        else:
            selection_reason = "preference_weight_then_lexicographic"
    elif stage_name == "failover":
        failure_reason = "failover_intersection_empty"
        selection_reason = "failover_empty_intersection"
        mismatch_detail = _mismatch_detail(client_encodings, available)
    elif allow_fallback:
        selected = "identity"
        plaintext_fallback = True
        fallback_policy_used = True
        transmittable = True
        client_can_decode = True
        failure_reason = None
        selection_reason = "empty_intersection_identity_fallback"
    else:
        failure_reason = "empty_intersection_no_fallback"
        selection_reason = "upstream_intersection_empty"
        mismatch_detail = _mismatch_detail(client_encodings, available)

    if selected is not None and intersection:
        expected = sorted(
            intersection, key=lambda enc: (-weights.get(enc, 0), enc)
        )[0]
        preference_order_passed = expected == selected
    elif selected == "identity":
        expected = None
        preference_order_passed = True
    else:
        expected = None
        preference_order_passed = not intersection

    stage = {
        "stage": stage_name,
        "instance_id": instance_id,
        "interface_type": request["interface_type"],
        "interface_declared": interface_declared,
        "route_valid": route_valid,
        "client_decodable_encodings": client_encodings,
        "upstream_available_encodings": available,
        "intersection": intersection,
        "allow_plaintext_fallback": allow_fallback,
        "fallback_policy_used": fallback_policy_used,
        "ranked_candidates": ranked,
        "weight_comparison_trace": comparisons,
        "eliminated_candidates": eliminated,
        "selected_encoding": selected,
        "selected_weight": selected_weight,
        "expected_selected_encoding": expected,
        "preference_order_check_passed": preference_order_passed,
        "plaintext_fallback": plaintext_fallback,
        "transmittable": transmittable,
        "client_can_decode": client_can_decode,
        "selection_reason": selection_reason,
        "failure_reason": failure_reason,
        "mismatch_detail": mismatch_detail,
        "compression_levels": levels,
    }
    return stage


class RouteTimeline:
    """Event-driven active-instance state used by both full and partial runs."""

    def __init__(self, model: DonationModel) -> None:
        self.model = model
        self._event_index = 0
        self.declared_down: dict[str, dict[str, Any]] = {}

    def advance(self, logical_time: int) -> None:
        while (
            self._event_index < len(self.model.events)
            and self.model.events[self._event_index]["time"] <= logical_time
        ):
            event = self.model.events[self._event_index]
            if event["type"] == "instance_down":
                self.declared_down[event["instance_id"]] = event
            else:
                self.declared_down.pop(event["instance_id"], None)
            self._event_index += 1

    def route(self, primary_instance_id: str) -> dict[str, Any]:
        current = primary_instance_id
        hops: list[dict[str, Any]] = []
        visited: set[str] = set()
        route_valid = True
        reason = "no_failover"
        while current in self.declared_down:
            if current in visited:
                route_valid = False
                reason = "failover_cycle"
                break
            visited.add(current)
            event = self.declared_down[current]
            hops.append(
                {
                    "event_id": event["id"],
                    "event_time": event["time"],
                    "from_instance_id": event["instance_id"],
                    "to_instance_id": event.get("failover_instance_id", ""),
                    "route_valid": event.get("route_valid", True),
                }
            )
            if not event.get("route_valid", True):
                route_valid = False
                reason = "invalid_failover_target"
            target = event.get("failover_instance_id", "")
            if not target:
                route_valid = False
                reason = "missing_failover_target"
                break
            current = target
            if current not in self.model.instances:
                route_valid = False
                reason = "missing_failover_instance"
                break
        if hops and route_valid and reason == "no_failover":
            reason = "renegotiated"
        return {
            "primary_instance_id": primary_instance_id,
            "effective_instance_id": current,
            "failover": bool(hops),
            "hops": hops,
            "route_valid": route_valid,
            "route_reason": reason,
        }


def _payload_bytes(
    request: dict[str, Any], seed: int
) -> tuple[bytes, dict[str, Any]]:
    repeat_counts = {"small": 6, "medium": 24, "large": 72}
    repeats = repeat_counts.get(request["payload_variant"], 12)
    title = request["project_title"]
    rows = [
        (
            f"{index:03d}|{request['id']}|{request['channel_id']}|"
            f"{request['interface_type']}|{request['project_id']}|"
            f"{title}|公益捐赠高峰预演|编码协商|透明转发|确定性载荷"
        )
        for index in range(repeats)
    ]
    body: dict[str, Any] = {
        "schema": "donation-preflight-payload.v1",
        "seed": seed,
        "request_id": request["id"],
        "channel_id": request["channel_id"],
        "client_id": request["client_id"],
        "interface_type": request["interface_type"],
        "project": {"id": request["project_id"], "title": title},
        "memo": request["memo"],
        "rows": rows,
    }
    if request["interface_type"] == "donation_submit":
        body["donation"] = {
            "amount_cents": request["amount_cents"],
            "currency": "CNY",
            "receipt_requested": True,
        }
    else:
        body["query"] = {
            "project_id": request["project_id"],
            "sections": ["summary", "progress", "updates"],
        }
    raw = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return raw, {
        "variant": request["payload_variant"],
        "row_count": repeats,
        "raw_size": len(raw),
        "raw_sha256": _sha256(raw),
    }


def _compression_check(
    *,
    model: DonationModel,
    request: dict[str, Any],
    final_stage: dict[str, Any],
    effective_instance_id: str,
    failover_occurred: bool,
    payload: bytes,
    payload_meta: dict[str, Any],
) -> dict[str, Any]:
    selected = final_stage["selected_encoding"]
    transmittable = bool(final_stage["transmittable"])
    base = {
        "attempted": False,
        "encoding": selected,
        "backend": codec_backend(selected) if selected else None,
        "compression_level": None,
        "level_source": None,
        "compressed_size": None,
        "compressed_sha256": None,
        "decode_attempted": False,
        "decode_succeeded": False,
        "decoded_size": None,
        "decoded_sha256": None,
        "payload_sha256": payload_meta["raw_sha256"],
        "hash_matches": False,
        "status": "not_attempted_transmission_failed",
        "failure_attribution": None,
        "error": None,
    }
    if not transmittable or selected is None:
        return base
    if selected == "identity":
        return {
            **base,
            "decode_attempted": True,
            "decode_succeeded": True,
            "decoded_size": len(payload),
            "decoded_sha256": payload_meta["raw_sha256"],
            "hash_matches": True,
            "status": "identity_no_compression",
        }

    policy = model.interface_policy(effective_instance_id, request["interface_type"])
    levels = policy["compression_levels"] if policy else {}
    level = levels.get(selected)
    level_source = "interface_declaration"
    if level is None:
        level = model.default_level(selected)
        level_source = "default"
    base["compression_level"] = level
    base["level_source"] = level_source
    try:
        encoded = compress_payload(selected, payload, level)
        base["attempted"] = True
        base["compressed_size"] = len(encoded)
        base["compressed_sha256"] = _sha256(encoded)
        base["status"] = "compressed"
    except Exception as exc:  # pragma: no cover - guarded by validation
        base["attempted"] = True
        base["status"] = "compression_failed"
        base["error"] = f"{type(exc).__name__}: {exc}"
        base["failure_attribution"] = (
            "failover_encoding_mismatch"
            if failover_occurred
            else "negotiation_selection_error"
        )
        return base

    client_can_decode = selected in model.client_encodings(request["client_id"])
    if not client_can_decode:
        base["decode_attempted"] = False
        base["status"] = "client_decode_capability_missing"
        base["error"] = "client did not declare the selected encoding as decodable"
        base["failure_attribution"] = (
            "failover_encoding_mismatch"
            if failover_occurred
            else "negotiation_selection_error"
        )
        return base

    base["decode_attempted"] = True
    try:
        decoded = decompress_payload(selected, encoded)
        base["decoded_size"] = len(decoded)
        base["decoded_sha256"] = _sha256(decoded)
        base["decode_succeeded"] = True
        base["hash_matches"] = decoded == payload
        if base["hash_matches"]:
            base["status"] = "decoded_and_verified"
        else:
            base["status"] = "decoded_hash_mismatch"
            base["failure_attribution"] = (
                "failover_encoding_mismatch"
                if failover_occurred
                else "negotiation_selection_error"
            )
    except Exception as exc:
        base["decode_succeeded"] = False
        base["hash_matches"] = False
        base["status"] = "decode_failed"
        base["error"] = f"{type(exc).__name__}: {exc}"
        base["failure_attribution"] = (
            "failover_encoding_mismatch"
            if failover_occurred
            else "negotiation_selection_error"
        )
    return base


def _failover_record(
    *,
    request: dict[str, Any],
    route: dict[str, Any],
    initial_stage: dict[str, Any],
    final_stage: dict[str, Any],
    result_category: str,
) -> dict[str, Any]:
    original = initial_stage["selected_encoding"]
    new = final_stage["selected_encoding"]
    if not route["route_valid"]:
        outcome = "failover_target_invalid"
    elif not final_stage["transmittable"]:
        outcome = "failover_undecodable"
    else:
        outcome = "renegotiated"
    return {
        "request_id": request["id"],
        "channel_id": request["channel_id"],
        "interface_type": request["interface_type"],
        "event_ids": [hop["event_id"] for hop in route["hops"]],
        "hops": route["hops"],
        "from_instance_id": route["primary_instance_id"],
        "to_instance_id": route["effective_instance_id"],
        "route_valid": route["route_valid"],
        "route_reason": route["route_reason"],
        "original_selected_encoding": original,
        "original_plaintext_fallback": initial_stage["plaintext_fallback"],
        "new_selected_encoding": new,
        "new_plaintext_fallback": final_stage["plaintext_fallback"],
        "encodings_match": (
            original is not None and new is not None and original == new
        ),
        "renegotiation_transmittable": final_stage["transmittable"],
        "client_can_decode": final_stage["client_can_decode"],
        "outcome": outcome,
        "result_category": result_category,
    }


def _categorize(
    final_stage: dict[str, Any], compression: dict[str, Any], failover: bool
) -> tuple[str, str | None]:
    if not final_stage["transmittable"]:
        if failover:
            return "failover_undecodable", "failover_encoding_mismatch"
        return "untransmittable", "upstream_intersection_empty"
    if compression["attempted"] and not (
        compression["decode_succeeded"] and compression["hash_matches"]
    ):
        return (
            "decode_check_failed",
            (
                "failover_encoding_mismatch"
                if failover
                else "negotiation_selection_error"
            ),
        )
    if final_stage["plaintext_fallback"]:
        return "plaintext_fallback", None
    return "negotiation_hit", None


def simulate_request(
    model: DonationModel,
    request: dict[str, Any],
    route: dict[str, Any],
) -> dict[str, Any]:
    metadata = model.raw_document.get("metadata", {})
    seed = metadata.get("seed", 0) if isinstance(metadata, dict) else 0
    if isinstance(seed, bool) or not isinstance(seed, int):
        seed = 0
    payload, payload_meta = _payload_bytes(request, seed)

    initial_stage = negotiate_stage(
        stage_name="initial",
        model=model,
        request=request,
        instance_id=request["primary_instance_id"],
        route_valid=True,
    )
    if route["failover"]:
        final_stage = negotiate_stage(
            stage_name="failover",
            model=model,
            request=request,
            instance_id=route["effective_instance_id"],
            route_valid=route["route_valid"],
        )
    else:
        final_stage = initial_stage

    compression = _compression_check(
        model=model,
        request=request,
        final_stage=final_stage,
        effective_instance_id=route["effective_instance_id"],
        failover_occurred=route["failover"],
        payload=payload,
        payload_meta=payload_meta,
    )
    category, failure_origin = _categorize(
        final_stage, compression, route["failover"]
    )

    channel = model.channels.get(request["channel_id"])
    failover_record = None
    if route["failover"]:
        failover_record = _failover_record(
            request=request,
            route=route,
            initial_stage=initial_stage,
            final_stage=final_stage,
            result_category=category,
        )

    diagnosis = {
        "outcome": category,
        "outcome_label": CATEGORY_LABELS[category],
        "failure_origin": failure_origin,
        "failure_origin_label": (
            FAILURE_ORIGINS.get(failure_origin) if failure_origin else None
        ),
        "preference_order_check_passed": final_stage[
            "preference_order_check_passed"
        ],
        "final_failure_reason": final_stage["failure_reason"],
    }
    return {
        "request_id": request["id"],
        "logical_time": request["time"],
        "channel_id": request["channel_id"],
        "channel_name": channel["name"] if channel else None,
        "client_id": request["client_id"],
        "interface_type": request["interface_type"],
        "interface_label": INTERFACE_LABELS.get(
            request["interface_type"], request["interface_type"]
        ),
        "primary_instance_id": request["primary_instance_id"],
        "effective_instance_id": route["effective_instance_id"],
        "payload": payload_meta,
        "negotiation": {
            "stages": (
                [initial_stage, final_stage]
                if route["failover"]
                else [initial_stage]
            ),
            "selected_encoding": final_stage["selected_encoding"],
            "selected_weight": final_stage["selected_weight"],
            "original_selected_encoding": initial_stage["selected_encoding"],
            "plaintext_fallback": final_stage["plaintext_fallback"],
            "transmittable": final_stage["transmittable"],
            "client_can_decode": final_stage["client_can_decode"],
            "selection_reason": final_stage["selection_reason"],
            "failure_reason": final_stage["failure_reason"],
            "mismatch_detail": final_stage["mismatch_detail"],
        },
        "failover": failover_record,
        "compression_check": compression,
        "diagnosis": diagnosis,
        "outcome_category": category,
    }


def simulate_selected_requests(
    model: DonationModel, request_ids: set[str] | None = None
) -> list[dict[str, Any]]:
    timeline = RouteTimeline(model)
    results: list[dict[str, Any]] = []
    for request in model.requests:
        timeline.advance(request["time"])
        if request_ids is not None and request["id"] not in request_ids:
            continue
        route = timeline.route(request["primary_instance_id"])
        results.append(simulate_request(model, request, route))
    return results


def request_dependency_keys(model: DonationModel) -> dict[str, list[str]]:
    """Return channel/interface dependencies for every request's actual route."""

    timeline = RouteTimeline(model)
    dependencies: dict[str, list[str]] = {}
    for request in model.requests:
        timeline.advance(request["time"])
        route = timeline.route(request["primary_instance_id"])
        keys = {f"channel:{request['channel_id']}"}
        instance_ids = [request["primary_instance_id"]]
        instance_ids.extend(hop["to_instance_id"] for hop in route["hops"])
        for instance_id in instance_ids:
            keys.add(
                f"instance:{instance_id}/interface:{request['interface_type']}"
            )
        dependencies[request["id"]] = sorted(keys)
    return dependencies


def untransmittable_details(
    results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for result in results:
        if not result["negotiation"]["transmittable"]:
            stages = result["negotiation"]["stages"]
            stage = stages[-1]
            mismatch = stage["mismatch_detail"] or {}
            rows.append(
                {
                    "request_id": result["request_id"],
                    "category": result["outcome_category"],
                    "channel_id": result["channel_id"],
                    "interface_type": result["interface_type"],
                    "primary_instance_id": result["primary_instance_id"],
                    "effective_instance_id": result["effective_instance_id"],
                    "client_decodable_encodings": mismatch.get(
                        "client_decodable_encodings", []
                    ),
                    "upstream_available_encodings": mismatch.get(
                        "upstream_available_encodings", []
                    ),
                    "intersection": mismatch.get("intersection", []),
                    "client_only_encodings": mismatch.get(
                        "client_only_encodings", []
                    ),
                    "upstream_only_encodings": mismatch.get(
                        "upstream_only_encodings", []
                    ),
                    "mismatch_pairs": mismatch.get("mismatch_pairs", []),
                    "failure_reason": stage["failure_reason"],
                    "failure_origin": result["diagnosis"]["failure_origin"],
                }
            )
    return rows


def failover_details(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        result["failover"]
        for result in results
        if result["failover"] is not None
    ]


def failure_analysis(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for result in results:
        origin = result["diagnosis"]["failure_origin"]
        if origin is None:
            continue
        rows.append(
            {
                "request_id": result["request_id"],
                "category": result["outcome_category"],
                "failure_origin": origin,
                "failure_origin_label": result["diagnosis"][
                    "failure_origin_label"
                ],
                "failure_reason": result["diagnosis"]["final_failure_reason"],
                "selected_encoding": result["negotiation"]["selected_encoding"],
                "client_can_decode": result["negotiation"]["client_can_decode"],
            }
        )
    return rows


def build_ledger(results: list[dict[str, Any]]) -> dict[str, Any]:
    overall_category_ids: dict[str, list[str]] = {
        category: [] for category in CATEGORY_ORDER
    }
    group_category_ids: dict[tuple[str, str], dict[str, list[str]]] = {}
    group_totals: dict[tuple[str, str], int] = {}
    all_ids: list[str] = []
    for result in results:
        category = result["outcome_category"]
        request_id = result["request_id"]
        group = (result["channel_id"], result["interface_type"])
        if group not in group_category_ids:
            group_category_ids[group] = {
                item: [] for item in CATEGORY_ORDER
            }
            group_totals[group] = 0
        overall_category_ids[category].append(request_id)
        group_category_ids[group][category].append(request_id)
        group_totals[group] += 1
        all_ids.append(request_id)

    def category_block(ids: dict[str, list[str]]) -> dict[str, Any]:
        return {
            category: {
                "label": CATEGORY_LABELS[category],
                "count": len(ids[category]),
                "request_ids": sorted(ids[category]),
            }
            for category in CATEGORY_ORDER
        }

    overall = {
        "total_count": len(all_ids),
        "categories": category_block(overall_category_ids),
    }
    overall["sum_of_category_counts"] = sum(
        item["count"] for item in overall["categories"].values()
    )
    groups = []
    for channel_id, interface_type in sorted(group_category_ids):
        categories = category_block(group_category_ids[(channel_id, interface_type)])
        total = group_totals[(channel_id, interface_type)]
        groups.append(
            {
                "channel_id": channel_id,
                "interface_type": interface_type,
                "interface_label": INTERFACE_LABELS.get(
                    interface_type, interface_type
                ),
                "total_count": total,
                "categories": categories,
                "sum_of_category_counts": sum(
                    item["count"] for item in categories.values()
                ),
            }
        )
    return {"overall": overall, "by_channel_interface": groups}


def reconcile_ledger(
    results: list[dict[str, Any]], ledger: dict[str, Any]
) -> dict[str, Any]:
    expected: dict[str, set[str]] = {
        category: set() for category in CATEGORY_ORDER
    }
    results_by_id = {result["request_id"]: result for result in results}
    for result in results:
        expected[result["outcome_category"]].add(result["request_id"])

    deviations: set[str] = set()
    category_checks: dict[str, Any] = {}
    for category in CATEGORY_ORDER:
        block = ledger["overall"]["categories"][category]
        actual = set(block["request_ids"])
        missing = sorted(expected[category] - actual)
        extra = sorted(actual - expected[category])
        count_mismatch = block["count"] != len(actual) or block["count"] != len(
            expected[category]
        )
        deviations.update(missing)
        deviations.update(extra)
        category_checks[category] = {
            "expected_count": len(expected[category]),
            "reported_count": block["count"],
            "detail_count": len(actual),
            "count_matches_detail": block["count"] == len(actual),
            "expected_ids_missing_from_details": missing,
            "unexpected_ids_in_details": extra,
            "passed": not missing and not extra and not count_mismatch,
        }

    group_sum = sum(
        group["total_count"] for group in ledger["by_channel_interface"]
    )
    group_detail_total = sum(
        category["count"]
        for group in ledger["by_channel_interface"]
        for category in group["categories"].values()
    )
    category_sum = ledger["overall"]["sum_of_category_counts"]
    total = ledger["overall"]["total_count"]
    if group_sum != total:
        deviations.update(results_by_id.keys())
    if group_detail_total != total:
        deviations.update(results_by_id.keys())
    if category_sum != total:
        deviations.update(results_by_id.keys())
    return {
        "expected_total": len(results),
        "reported_total": total,
        "sum_of_category_counts": category_sum,
        "sum_of_group_totals": group_sum,
        "sum_of_group_category_counts": group_detail_total,
        "category_checks": category_checks,
        "conserved": (
            not deviations
            and category_sum == total
            and group_sum == total
            and group_detail_total == total
        ),
        "deviation_request_ids": sorted(deviations),
    }


def build_report(
    model: DonationModel,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    ledger = build_ledger(results)
    reconciliation = reconcile_ledger(results, ledger)
    counts = {
        category: ledger["overall"]["categories"][category]["count"]
        for category in CATEGORY_ORDER
    }
    summary = {
        "total_requests": len(results),
        "transmittable_requests": sum(
            1 for result in results if result["negotiation"]["transmittable"]
        ),
        "untransmittable_requests": sum(
            1 for result in results if not result["negotiation"]["transmittable"]
        ),
        "failover_requests": sum(
            1 for result in results if result["failover"] is not None
        ),
        "failover_encoding_changes": sum(
            1
            for result in results
            if result["failover"] is not None
            and not result["failover"]["encodings_match"]
        ),
        "decode_check_failures": counts["decode_check_failed"],
        "config_error_count": len(model.errors),
        "category_counts": counts,
        "five_category_ledger": ledger,
        "ledger_reconciliation": reconciliation,
    }
    return {
        "strategy_name": model.strategy_name,
        "codec_capabilities": codec_capabilities(),
        "config_errors": model.errors,
        "event_timeline": model.events,
        "request_results": results,
        "failover_records": failover_details(results),
        "untransmittable_requests": untransmittable_details(results),
        "failure_analysis": failure_analysis(results),
        "summary": summary,
    }
