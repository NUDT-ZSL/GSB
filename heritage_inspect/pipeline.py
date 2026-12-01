"""巡检记录处理流水线与台账、差异报告汇总。"""

import os

from . import lexicons
from .attribution import Attributor
from .attributes import extract_attributes
from .mentions import scan_change_mentions, scan_component_mentions
from .segmenter import compare_annotation, resegment


def load_bundle(sample_dir, trigger_version, component_version, terms_version=None):
    lexicon_dir = os.path.join(sample_dir, "lexicons")
    trigger_lexicon = lexicons.load_trigger_lexicon(
        lexicon_dir, trigger_version
    )
    component_lexicon = lexicons.load_component_lexicon(
        lexicon_dir, component_version
    )
    terms_version = terms_version or trigger_version
    attribute_terms = lexicons.load_attribute_terms(
        lexicon_dir, terms_version
    )
    instances_doc = lexicons.load_instances(sample_dir)
    return {
        "trigger_lexicon": trigger_lexicon,
        "component_lexicon": component_lexicon,
        "attribute_terms": attribute_terms,
        "instances": instances_doc["instances"],
        "trigger_entries": lexicons.flatten_trigger_entries(trigger_lexicon),
    }


def process_record(record_id, raw_text, bundle, gap_threshold=1.5, window=5):
    boundary_punct = bundle["attribute_terms"].get(
        "boundary_punct", "。；！？"
    )
    text_map, sentences = resegment(raw_text, boundary_punct)
    attributor = Attributor(
        bundle["instances"],
        component_lexicon=bundle["component_lexicon"],
        window=window,
        gap_threshold=gap_threshold,
    )
    events = []
    ambiguities = []
    change_counter = 0
    all_component_mentions = []
    for sentence in sentences:
        component_mentions = scan_component_mentions(
            sentence, bundle["instances"], bundle["component_lexicon"]
        )
        all_component_mentions.extend(component_mentions)
        attributor.add_component_mentions(component_mentions)
        change_mentions = scan_change_mentions(
            sentence, bundle["trigger_entries"], text_map
        )
        anaphor = _find_governing_anaphor(component_mentions)
        for change in change_mentions:
            change_counter += 1
            change["event_id"] = "{}#E{:03d}".format(
                record_id, change_counter
            )
            change["record_id"] = record_id
            change["attributes"] = extract_attributes(
                sentence,
                change,
                bundle["attribute_terms"],
                text_map,
            )
            if anaphor:
                change["anaphor_surface"] = anaphor["surface"]
                change["anaphor_type_hint"] = anaphor["type_hint"]
            decision, ambiguity = attributor.attribute(
                change, component_mentions, sentence
            )
            if decision:
                events.append(decision)
            if ambiguity:
                ambiguities.append(ambiguity)
    return {
        "record_id": record_id,
        "text_map": text_map,
        "sentences": sentences,
        "component_mentions": all_component_mentions,
        "events": events,
        "ambiguities": ambiguities,
    }


def _find_governing_anaphor(component_mentions):
    anaphors = [
        mention for mention in component_mentions if mention["kind"] == "anaphor"
    ]
    return anaphors[0] if anaphors else None


def run_pipeline(
    sample_dir,
    trigger_version,
    component_version,
    terms_version=None,
    compare_trigger_version=None,
    compare_component_version=None,
    gap_threshold=1.5,
    window=5,
):
    bundle = load_bundle(
        sample_dir, trigger_version, component_version, terms_version
    )
    compare_bundle = None
    if compare_trigger_version or compare_component_version:
        compare_bundle = load_bundle(
            sample_dir,
            compare_trigger_version or trigger_version,
            compare_component_version or component_version,
            terms_version,
        )
    record_ids = lexicons.list_records(sample_dir)
    record_results = []
    segmentation_reports = []
    for record_id in record_ids:
        raw_text = _read_record(sample_dir, record_id)
        result = process_record(
            record_id, raw_text, bundle, gap_threshold, window
        )
        record_results.append(result)
        annotation = lexicons.load_annotation(sample_dir, record_id)
        segmentation_reports.append(
            {
                "record_id": record_id,
                "annotation_comparison": compare_annotation(
                    raw_text,
                    result["sentences"],
                    annotation,
                    bundle["attribute_terms"].get(
                        "boundary_punct", "。；！？"
                    ),
                ),
            }
        )
    compare_result = None
    if compare_bundle:
        compare_result = _run_comparison(
            sample_dir,
            record_ids,
            bundle,
            compare_bundle,
            gap_threshold,
            window,
        )
    ledger = build_ledger(
        bundle,
        record_results,
        trigger_version,
        component_version,
        terms_version or trigger_version,
        compare_result,
    )
    ambiguity_doc = build_ambiguity_doc(
        bundle, record_results, gap_threshold, window
    )
    return {
        "ledger": ledger,
        "ambiguity_doc": ambiguity_doc,
        "segmentation_reports": segmentation_reports,
        "record_results": record_results,
        "compare_result": compare_result,
        "bundle": bundle,
    }


def _run_comparison(
    sample_dir, record_ids, current, comparison, gap_threshold, window
):
    current_index = _event_index(
        sample_dir, record_ids, current, gap_threshold, window
    )
    compare_index = _event_index(
        sample_dir, record_ids, comparison, gap_threshold, window
    )
    differences = []
    for key in sorted(set(current_index) | set(compare_index)):
        current_event = current_index.get(key)
        compare_event = compare_index.get(key)
        difference = _diff_event(
            key,
            current_event,
            compare_event,
            current,
            comparison,
        )
        if difference:
            differences.append(difference)
    return {
        "current_versions": {
            "trigger": current["trigger_lexicon"]["version"],
            "component": current["component_lexicon"]["version"],
        },
        "comparison_versions": {
            "trigger": comparison["trigger_lexicon"]["version"],
            "component": comparison["component_lexicon"]["version"],
        },
        "difference_count": len(differences),
        "differences": differences,
    }


def _event_index(sample_dir, record_ids, bundle, gap_threshold, window):
    index = {}
    for record_id in record_ids:
        raw_text = _read_record(sample_dir, record_id)
        result = process_record(record_id, raw_text, bundle, gap_threshold, window)
        for event in result["events"]:
            key = (
                record_id,
                event["sentence_order"],
                tuple(event["change_norm_span"]),
            )
            index[key] = event
    return index


def _diff_event(key, current_event, compare_event, current, comparison):
    if not current_event or not compare_event:
        surviving = current_event or compare_event
        return {
            "event_key": list(key),
            "record_id": key[0],
            "instance_id": surviving.get("instance_id"),
            "difference_type": "event_presence",
            "current": _safe_event(current_event),
            "comparison": _safe_event(compare_event),
        }
    fields = {}
    ownership_changed = (
        current_event["instance_id"] != compare_event["instance_id"]
    )
    if ownership_changed:
        fields["instance_id"] = {
            "current": current_event["instance_id"],
            "comparison": compare_event["instance_id"],
            "current_component_version": current["component_lexicon"][
                "version"
            ],
            "comparison_component_version": comparison["component_lexicon"][
                "version"
            ],
        }
    if current_event["change_type"] != compare_event["change_type"]:
        fields["change_type"] = {
            "current": current_event["change_type"],
            "comparison": compare_event["change_type"],
            "current_trigger_version": current["trigger_lexicon"]["version"],
            "comparison_trigger_version": comparison["trigger_lexicon"][
                "version"
            ],
        }
    if current_event["component_type"] != compare_event["component_type"]:
        fields["component_type"] = {
            "current": current_event["component_type"],
            "comparison": compare_event["component_type"],
            "current_component_version": current["component_lexicon"][
                "version"
            ],
            "comparison_component_version": comparison["component_lexicon"][
                "version"
            ],
        }
    if not fields:
        return None
    return {
        "event_key": list(key),
        "record_id": key[0],
        "instance_id": current_event["instance_id"],
        "difference_type": (
            "ownership_and_classification_changed"
            if ownership_changed
            else "classification_changed"
        ),
        "fields": fields,
        "current": _safe_event(current_event),
        "comparison": _safe_event(compare_event),
    }


def _safe_event(event):
    if event is None:
        return None
    return {
        "event_id": event["event_id"],
        "instance_id": event.get("instance_id"),
        "component_type": event.get("component_type"),
        "change_type": event.get("change_type"),
        "status": event.get("status"),
    }


def build_ledger(
    bundle,
    record_results,
    trigger_version,
    component_version,
    terms_version,
    compare_result,
):
    instance_order = [item["id"] for item in bundle["instances"]]
    component_rows = {
        instance_id: {
            "instance_id": instance_id,
            "component_type": next(
                item["type"]
                for item in bundle["instances"]
                if item["id"] == instance_id
            ),
            "counts_by_change_type": {},
            "total_decided_count": 0,
            "version_differences": [],
        }
        for instance_id in instance_order
    }
    total_events = 0
    total_ambiguities = 0
    all_events = []
    for result in record_results:
        total_events += len(result["events"]) + len(result["ambiguities"])
        total_ambiguities += len(result["ambiguities"])
        for event in result["events"]:
            all_events.append(event)
            row = component_rows[event["instance_id"]]
            bucket = row["counts_by_change_type"].setdefault(
                event["change_type"],
                {"count": 0, "source_event_spans": []},
            )
            bucket["count"] += 1
            bucket["source_event_spans"].append(
                {
                    "event_id": event["event_id"],
                    "record_id": event["record_id"],
                    "sentence_order": event["sentence_order"],
                    "change_norm_span": event["change_norm_span"],
                    "change_raw_span": event["change_raw_span"],
                }
            )
            row["total_decided_count"] += 1
    if compare_result:
        _attach_version_differences(component_rows, compare_result)
    counted_total = sum(
        row["total_decided_count"] for row in component_rows.values()
    )
    return {
        "ledger_header": {
            "tool": "heritage_inspect",
            "trigger_lexicon_version": trigger_version,
            "component_lexicon_version": component_version,
            "attribute_terms_version": terms_version,
            "record_count": len(record_results),
            "change_type_catalog": bundle["trigger_lexicon"].get(
                "change_type_names",
                ["开裂", "空鼓", "剥落", "返潮"],
            ),
        },
        "events": all_events,
        "component_rows": [component_rows[key] for key in instance_order],
        "reconciliation": {
            "total_change_events": total_events,
            "counted_decided_events": counted_total,
            "uncounted_pending_events": total_ambiguities,
            "balanced": total_events == counted_total + total_ambiguities,
        },
    }


def _attach_version_differences(component_rows, compare_result):
    by_instance = {}
    for difference in compare_result["differences"]:
        instance_id = difference.get("instance_id")
        if not instance_id:
            continue
        by_instance.setdefault(instance_id, []).append(difference)
    for instance_id, differences in by_instance.items():
        if instance_id in component_rows:
            component_rows[instance_id]["version_differences"] = differences


def build_ambiguity_doc(bundle, record_results, gap_threshold, window):
    items = []
    for result in record_results:
        items.extend(result["ambiguities"])
    return {
        "review_header": {
            "trigger_lexicon_version": bundle["trigger_lexicon"]["version"],
            "component_lexicon_version": bundle["component_lexicon"]["version"],
            "gap_threshold": gap_threshold,
            "topic_window_sentences": window,
            "pending_event_count": len(items),
        },
        "pending_items": items,
    }


def _read_record(sample_dir, record_id):
    path = os.path.join(sample_dir, "records", record_id + ".txt")
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
