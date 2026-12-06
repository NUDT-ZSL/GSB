"""Build a locatable field-level diff between kernel and reference reports."""


QUERY_FIELDS = (
    "logical_time",
    "qname",
    "qtype",
    "zone",
    "status",
    "cache_result",
    "hit_kind",
    "hit_basis",
    "recheck_reason",
    "selected_upstream",
    "previous_upstream",
    "upstream_switched",
    "forwarded",
    "resolution_classification",
    "cache_entry_origin_query_id",
    "expires_at",
    "ttl_ms",
)

ENTRY_FIELDS = (
    "qname",
    "qtype",
    "kind",
    "zone",
    "source",
    "upstream_id",
    "created_at",
    "expires_at",
    "ttl_ms",
    "ttl_rule",
    "soa_serial",
    "soa_minimum",
    "soa_authority_ttl",
    "active",
    "invalidated_at",
    "invalidation_reason",
)

UPSTREAM_FIELDS = (
    "priority",
    "base_rtt_ms",
    "healthy",
    "consecutive_failures",
    "consecutive_successes",
    "rtt_samples_ms",
    "ewma_rtt_ms",
    "last_sample_at",
    "removed_at",
    "recovered_at",
    "removal_count",
    "recovery_count",
)


def _diff(differences, entity_kind, entity_id, field, main_value, ref_value, location):
    differences.append(
        {
            "entity_kind": entity_kind,
            "entity_id": entity_id,
            "field": field,
            "main": main_value,
            "reference": ref_value,
            "location": location,
        }
    )


def _compare_records(
    differences,
    entity_kind,
    fields,
    main_records,
    ref_records,
    id_field,
):
    main_by_id = {}
    ref_by_id = {}
    for item in main_records:
        main_by_id[str(item.get(id_field))] = item
    for item in ref_records:
        ref_by_id[str(item.get(id_field))] = item
    for entity_id in sorted(set(main_by_id) | set(ref_by_id)):
        location = "%s[%s=%s]" % (entity_kind + "s", id_field, entity_id)
        if entity_id not in main_by_id:
            _diff(
                differences,
                entity_kind,
                entity_id,
                "__entity__",
                None,
                "present",
                location,
            )
            continue
        if entity_id not in ref_by_id:
            _diff(
                differences,
                entity_kind,
                entity_id,
                "__entity__",
                "present",
                None,
                location,
            )
            continue
        main_item = main_by_id[entity_id]
        ref_item = ref_by_id[entity_id]
        for field in fields:
            if main_item.get(field) != ref_item.get(field):
                _diff(
                    differences,
                    entity_kind,
                    entity_id,
                    field,
                    main_item.get(field),
                    ref_item.get(field),
                    location + "." + field,
                )
    return len(set(main_by_id) | set(ref_by_id))


def compare_reports(main_report, reference_report):
    differences = []
    checked = {}
    if main_report.get("dataset_id") != reference_report.get("dataset_id"):
        _diff(
            differences,
            "dataset",
            "dataset_id",
            "dataset_id",
            main_report.get("dataset_id"),
            reference_report.get("dataset_id"),
            "dataset_id",
        )
    checked["queries"] = _compare_records(
        differences,
        "query",
        QUERY_FIELDS,
        main_report.get("queries", []),
        reference_report.get("queries", []),
        "query_id",
    )
    checked["entries"] = _compare_records(
        differences,
        "entry",
        ENTRY_FIELDS,
        main_report.get("cache_entries", []),
        reference_report.get("cache_entries", []),
        "origin_query_id",
    )
    checked["soa_events"] = _compare_records(
        differences,
        "soa_event",
        (
            "zone",
            "logical_time",
            "serial",
            "minimum",
            "authority_ttl",
            "change_type",
        ),
        main_report.get("soa_events", []),
        reference_report.get("soa_events", []),
        "event_id",
    )
    checked["upstreams"] = _compare_records(
        differences,
        "upstream",
        UPSTREAM_FIELDS,
        main_report.get("upstream_states", []),
        reference_report.get("upstream_states", []),
        "upstream_id",
    )

    main_entry_origin = {
        int(item["id"]): item.get("origin_query_id")
        for item in main_report.get("cache_entries", [])
    }
    main_reappraisals = []
    for item in main_report.get("soa_reappraisals", []):
        copied = dict(item)
        copied["origin_query_id"] = main_entry_origin.get(item.get("entry_id"))
        copied["reappraisal_id"] = "%s:%s:%s" % (
            copied["origin_query_id"],
            item.get("soa_event_id"),
            item.get("changed_at"),
        )
        main_reappraisals.append(copied)
    ref_reappraisals = []
    for item in reference_report.get("soa_reappraisals", []):
        copied = dict(item)
        copied["reappraisal_id"] = "%s:%s:%s" % (
            copied["origin_query_id"],
            item.get("soa_event_id"),
            item.get("changed_at"),
        )
        ref_reappraisals.append(copied)
    checked["reappraisals"] = _compare_records(
        differences,
        "reappraisal",
        (
            "changed_at",
            "soa_event_id",
            "old_expires_at",
            "new_expires_at",
            "old_ttl_ms",
            "new_ttl_ms",
            "decision",
            "changed_fields",
        ),
        main_reappraisals,
        ref_reappraisals,
        "reappraisal_id",
    )

    main_health = [
        {
            "event_id": "%s:%s:%s"
            % (item["logical_time"], item["upstream_id"], item["event_type"]),
            "upstream_id": item["upstream_id"],
            "logical_time": item["logical_time"],
            "event_type": item["event_type"],
            "reason": item["reason"],
        }
        for item in main_report.get("health_events", [])
    ]
    ref_health = [
        {
            "event_id": "%s:%s:%s"
            % (item["logical_time"], item["upstream_id"], item["event_type"]),
            "upstream_id": item["upstream_id"],
            "logical_time": item["logical_time"],
            "event_type": item["event_type"],
            "reason": item["reason"],
        }
        for item in reference_report.get("health_events", [])
    ]
    checked["health_events"] = _compare_records(
        differences,
        "health_event",
        ("logical_time", "upstream_id", "event_type", "reason"),
        main_health,
        ref_health,
        "event_id",
    )

    main_totals = main_report.get("totals", {})
    ref_totals = reference_report.get("totals", {})
    for field in sorted(set(main_totals) | set(ref_totals)):
        if main_totals.get(field) != ref_totals.get(field):
            _diff(
                differences,
                "total",
                "summary",
                field,
                main_totals.get(field),
                ref_totals.get(field),
                "totals." + field,
            )
    checked["totals"] = len(set(main_totals) | set(ref_totals))
    return {
        "schema": "dns-kernel-comparison-v1",
        "ok": not differences,
        "dataset_id": main_report.get("dataset_id"),
        "state_digest": main_report.get("state_digest"),
        "checked": checked,
        "difference_count": len(differences),
        "differences": differences,
    }

