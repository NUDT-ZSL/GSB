"""Evidence writers: redacted JSONL records, snapshots and diff alerts."""

import json
import os

from .headers import digest_body, first_diff_offset, short_digest


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            payload,
            handle,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        handle.write("\n")


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(
                json.dumps(
                    row,
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            handle.write("\n")


def diff_alert(cache_key, proxy_body, direct_body, step, uri):
    """Redacted alert: key digest, body digests and first offset only."""
    return {
        "step": step,
        "uri": uri,
        "cache_key_digest": short_digest(cache_key or uri),
        "proxy_body_digest": digest_body(proxy_body),
        "direct_body_digest": digest_body(direct_body),
        "proxy_length": len(proxy_body),
        "direct_length": len(direct_body),
        "first_diff_offset": first_diff_offset(proxy_body, direct_body),
    }


def write_proxy_evidence(output_dir, records, statistics, evictions,
                         snapshot, origin_access_log):
    path = os.path.join(output_dir, "proxy_evidence.json")
    write_json(
        path,
        {
            "evidence_type": "real_proxy",
            "records": records,
            "statistics": statistics,
            "evictions": evictions,
            "cache_snapshot": snapshot,
            "origin_conditional_access": origin_access_log,
        },
    )
    write_jsonl(
        os.path.join(output_dir, "proxy_decisions.jsonl"),
        records,
    )
    return path


def write_simulator_evidence(output_dir, result):
    path = os.path.join(output_dir, "simulator_evidence.json")
    write_json(
        path,
        {
            "evidence_type": "cache_rule_simulator",
            "records": result["records"],
            "statistics": result["statistics"],
            "evictions": result["evictions"],
            "cache_snapshot": result["cache_snapshot"],
            "direct_origin_fetches": result["direct_responses"],
            "origin_conditional_access": result["origin_access_log"],
        },
    )
    write_jsonl(
        os.path.join(output_dir, "simulator_decisions.jsonl"),
        result["records"],
    )
    return path
