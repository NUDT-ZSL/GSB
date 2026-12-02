"""Cross-checks: proxy vs simulator decisions and byte-level body equality."""

import os

from .evidence import diff_alert, write_json

COMPARE_FIELDS = (
    "hit_class",
    "cache_key",
    "final_status",
    "initial_decision",
    "freshness_lifetime",
    "response_body_digest",
    "response_body_length",
    "upstream_status",
    "saved_bytes",
)


def compare_decision_chains(proxy_records, simulator_records):
    mismatches = []
    for proxy_record, sim_record in zip(proxy_records, simulator_records):
        for field in COMPARE_FIELDS:
            if proxy_record.get(field) != sim_record.get(field):
                mismatches.append(
                    {
                        "step": proxy_record["step"],
                        "field": field,
                        "proxy_value": proxy_record.get(field),
                        "simulator_value": sim_record.get(field),
                    }
                )
        proxy_validation = proxy_record.get("validation")
        sim_validation = sim_record.get("validation")
        if proxy_validation != sim_validation:
            mismatches.append(
                {
                    "step": proxy_record["step"],
                    "field": "validation",
                    "proxy_value": proxy_validation,
                    "simulator_value": sim_validation,
                }
            )
    return mismatches


def compare_evictions(proxy_evictions, simulator_evictions):
    mismatches = []
    if len(proxy_evictions) != len(simulator_evictions):
        mismatches.append(
            {
                "field": "eviction_count",
                "proxy_value": len(proxy_evictions),
                "simulator_value": len(simulator_evictions),
            }
        )
    for index, (proxy_item, sim_item) in enumerate(
        zip(proxy_evictions, simulator_evictions)
    ):
        for field in (
            "evicted_cache_key",
            "used_bytes_after",
            "bytes_freed",
            "body_digest",
        ):
            if proxy_item.get(field) != sim_item.get(field):
                mismatches.append(
                    {
                        "index": index,
                        "field": field,
                        "proxy_value": proxy_item.get(field),
                        "simulator_value": sim_item.get(field),
                    }
                )
    return mismatches


def byte_align_with_generator(proxy_results, sequence):
    """Pin each response digest/length to the design-generator log."""
    alerts = []
    bodies = sequence["bodies"]
    for result, step_info in zip(proxy_results, sequence["steps"]):
        resource = sequence["resources"][step_info["resource"]]
        if step_info["method"] != "GET":
            continue
        if "versions_by_header" in resource:
            group_header = dict(step_info["request_headers"]).get(
                "X-Tunnel-Group", "B"
            )
            group = "A" if group_header == "A" else "B"
            expected = resource["versions_by_header"][group]
        else:
            version_index = step_info.get("version_index")
            if version_index is None:
                version_index = 0
            expected = resource["versions"][version_index]
        expected_meta = bodies[
            expected["blob"].split(os.sep)[-1]
        ]
        if result["body_digest"] != expected_meta["body_digest"]:
            alerts.append(
                {
                    "step": step_info["step"],
                    "cache_key_digest": result["cache_key_digest"],
                    "observed_digest": result["body_digest"],
                    "expected_digest": expected_meta["body_digest"],
                }
            )
    return alerts


def build_audit(output_dir, proxy_run, simulator_run, sequence):
    decision_mismatches = compare_decision_chains(
        proxy_run["records"], simulator_run["records"]
    )
    eviction_mismatches = compare_evictions(
        proxy_run["evictions"], simulator_run["evictions"]
    )

    byte_alerts = []
    for result, direct in zip(
        proxy_run["client_results"],
        proxy_run["direct_results"],
    ):
        if result["method"] != "GET":
            continue
        if result["body_digest"] != direct["body_digest"]:
            byte_alerts.append(
                diff_alert(
                    result["cache_key"],
                    result["body"],
                    direct["body"],
                    result["step"],
                    result["uri"],
                )
            )

    generator_alerts = byte_align_with_generator(
        proxy_run["client_results"], sequence
    )

    audit = {
        "decision_mismatches": decision_mismatches,
        "eviction_mismatches": eviction_mismatches,
        "byte_diff_alerts": byte_alerts,
        "generator_alignment_alerts": generator_alerts,
        "proxy_statistics": proxy_run["statistics"],
        "simulator_statistics": simulator_run["statistics"],
        "ok": not (
            decision_mismatches
            or eviction_mismatches
            or byte_alerts
            or generator_alerts
        ),
    }
    write_json(
        "%s/rule_audit.json" % output_dir.rstrip("/"),
        audit,
    )
    return audit

