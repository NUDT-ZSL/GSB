#!/usr/bin/env python3

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable


DEFAULT_MAX_NEGATIVE_TTL = 300
SNAPSHOT_FORMAT_VERSION = 1
NEGATIVE_TYPES = {"NXDOMAIN", "NODATA"}
POSITIVE_TYPE = "NOERROR"


@dataclass(frozen=True)
class TtlDecision:
    response_type: str
    cacheable: bool
    soa_present: bool
    soa_ttl: int | None
    soa_minimum: int | None
    rfc2308_ttl: int | None
    rfc2308_ttl_source: str | None
    max_negative_ttl: int
    effective_ttl: int
    ttl_source: str
    source_fields: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "response_type": self.response_type,
            "cacheable": self.cacheable,
            "soa_present": self.soa_present,
            "soa_ttl": self.soa_ttl,
            "soa_minimum": self.soa_minimum,
            "rfc2308_ttl": self.rfc2308_ttl,
            "rfc2308_ttl_source": self.rfc2308_ttl_source,
            "max_negative_ttl": self.max_negative_ttl,
            "effective_ttl": self.effective_ttl,
            "ttl_source": self.ttl_source,
            "source_fields": list(self.source_fields),
            "reason": self.reason,
        }


@dataclass
class CacheEntry:
    domain: str
    qtype: str
    negative_type: str
    expires_at: int
    created_at: int
    effective_ttl: int
    rfc2308_ttl: int | None
    rfc2308_ttl_source: str | None
    ttl_source: str
    source_qtype: str

    @property
    def cache_key(self) -> str:
        return make_cache_key(self.domain, self.qtype, self.negative_type)

    def to_snapshot(self, logical_time: int) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "qtype": self.qtype,
            "source_qtype": self.source_qtype,
            "negative_type": self.negative_type,
            "cache_key": self.cache_key,
            "expires_at": self.expires_at,
            "logical_time": logical_time,
            "created_at": self.created_at,
            "ttl": self.effective_ttl,
            "effective_ttl": self.effective_ttl,
            "rfc2308_ttl": self.rfc2308_ttl,
            "rfc2308_ttl_source": self.rfc2308_ttl_source,
            "ttl_source": self.ttl_source,
        }

    @classmethod
    def from_snapshot(cls, value: dict[str, Any]) -> "CacheEntry":
        if not isinstance(value, dict):
            raise ValueError("snapshot entry must be an object")

        domain = normalize_domain(value.get("domain"))
        negative_type = normalize_response_type(
            value.get("negative_type"), require_negative=True
        )
        source_qtype_value = value.get("source_qtype", value.get("qtype"))
        source_qtype = (
            "*" if source_qtype_value == "*" else normalize_qtype(source_qtype_value)
        )
        qtype = (
            "*"
            if negative_type == "NXDOMAIN"
            else normalize_qtype(value.get("qtype"))
        )
        expires_at = require_int(value.get("expires_at"), "entry.expires_at", minimum=0)
        created_value = value.get("created_at", 0)
        created_at = require_int(created_value, "entry.created_at", minimum=0)
        effective_ttl = require_int(
            value.get(
                "effective_ttl",
                value.get("ttl", max(0, expires_at - created_at)),
            ),
            "entry.effective_ttl",
            minimum=0,
        )
        rfc2308_ttl = optional_nonnegative_int(
            value.get("rfc2308_ttl"), "entry.rfc2308_ttl"
        )
        return cls(
            domain=domain,
            qtype=qtype,
            negative_type=negative_type,
            expires_at=expires_at,
            created_at=created_at,
            effective_ttl=effective_ttl,
            rfc2308_ttl=rfc2308_ttl,
            rfc2308_ttl_source=value.get("rfc2308_ttl_source"),
            ttl_source=str(value.get("ttl_source", "snapshot")),
            source_qtype=source_qtype,
        )


@dataclass
class SnapshotState:
    cache: "NegativeCache"
    logical_time: int
    next_query_seq: int
    processed_details: list[dict[str, Any]]


@dataclass
class RunResult:
    details: list[dict[str, Any]]
    cleanups: list[dict[str, Any]]
    summary: dict[str, Any]
    snapshot: dict[str, Any]


def require_int(
    value: Any, name: str, *, minimum: int | None = None, maximum: int | None = None
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return value


def optional_nonnegative_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    return require_int(value, name, minimum=0)


def normalize_domain(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("domain must be a non-empty string")
    domain = value.strip().lower()
    if domain.endswith("."):
        domain = domain[:-1]
    if not domain:
        raise ValueError("domain must not be empty")
    return domain


def normalize_qtype(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("qtype must be a non-empty string")
    qtype = value.strip().upper()
    if qtype == "*":
        raise ValueError("qtype must name a concrete DNS type")
    return qtype


def normalize_response_type(value: Any, *, require_negative: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("response_type must be a non-empty string")
    response_type = value.strip().upper()
    allowed = NEGATIVE_TYPES if require_negative else NEGATIVE_TYPES | {POSITIVE_TYPE}
    if response_type not in allowed:
        expected = "NXDOMAIN or NODATA" if require_negative else "NXDOMAIN, NODATA, or NOERROR"
        raise ValueError(f"response_type must be {expected}")
    return response_type


def make_cache_key(domain: str, qtype: str, negative_type: str) -> str:
    return f"{normalize_domain(domain)}|{qtype}|{negative_type}"


def normalize_soa(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("soa must be an object or null")
    return dict(value)


def normalize_event(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("event must be a JSON object")
    seq = require_int(raw.get("seq"), "seq", minimum=1)
    domain = normalize_domain(raw.get("domain"))
    qtype = normalize_qtype(raw.get("qtype"))
    query_time = require_int(raw.get("query_time"), "query_time", minimum=0)

    response_value = raw.get("response_type")
    negative_value = raw.get("negative_type")
    if response_value is None:
        if negative_value is None:
            raise ValueError("event must provide response_type or negative_type")
        response_type = normalize_response_type(negative_value)
    else:
        response_type = normalize_response_type(response_value)

    if negative_value is not None:
        explicit_negative = normalize_response_type(negative_value, require_negative=True)
        if response_type == POSITIVE_TYPE:
            raise ValueError("positive event cannot provide negative_type")
        if explicit_negative != response_type:
            raise ValueError("response_type and negative_type disagree")

    negative_type = response_type if response_type in NEGATIVE_TYPES else None
    soa = normalize_soa(raw.get("soa"))
    if response_type == POSITIVE_TYPE:
        soa = None

    event = dict(raw)
    event.update(
        {
            "seq": seq,
            "domain": domain,
            "qtype": qtype,
            "query_time": query_time,
            "response_type": response_type,
            "negative_type": negative_type,
            "soa": soa,
        }
    )
    return event


def load_events(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    expected_seq = 1
    last_time: int | None = None
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
                event = normalize_event(raw)
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            if event["seq"] != expected_seq:
                raise ValueError(
                    f"{path}:{line_number}: expected seq {expected_seq}, got {event['seq']}"
                )
            if last_time is not None and event["query_time"] < last_time:
                raise ValueError(
                    f"{path}:{line_number}: query_time must not decrease"
                )
            last_time = event["query_time"]
            expected_seq += 1
            events.append(event)
    return events


def read_soa_field(soa: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in soa:
            return soa[name]
    return None


def calculate_ttl(event: dict[str, Any], max_negative_ttl: int) -> TtlDecision:
    response_type = normalize_response_type(
        event.get("response_type") or event.get("negative_type")
    )
    max_negative_ttl = require_int(
        max_negative_ttl, "max_negative_ttl", minimum=0
    )

    if response_type == POSITIVE_TYPE:
        return TtlDecision(
            response_type=response_type,
            cacheable=False,
            soa_present=False,
            soa_ttl=None,
            soa_minimum=None,
            rfc2308_ttl=None,
            rfc2308_ttl_source=None,
            max_negative_ttl=max_negative_ttl,
            effective_ttl=0,
            ttl_source="none",
            source_fields=(),
            reason="positive_response",
        )

    soa = event.get("soa")
    if not isinstance(soa, dict):
        return TtlDecision(
            response_type=response_type,
            cacheable=False,
            soa_present=False,
            soa_ttl=None,
            soa_minimum=None,
            rfc2308_ttl=None,
            rfc2308_ttl_source=None,
            max_negative_ttl=max_negative_ttl,
            effective_ttl=0,
            ttl_source="none",
            source_fields=(),
            reason="missing_soa",
        )

    soa_ttl = optional_nonnegative_int(
        read_soa_field(soa, "ttl", "TTL"), "soa.ttl"
    )
    soa_minimum = optional_nonnegative_int(
        read_soa_field(soa, "minimum", "MINIMUM", "minimum_ttl"),
        "soa.minimum",
    )
    if soa_ttl is None or soa_minimum is None:
        return TtlDecision(
            response_type=response_type,
            cacheable=False,
            soa_present=True,
            soa_ttl=soa_ttl,
            soa_minimum=soa_minimum,
            rfc2308_ttl=None,
            rfc2308_ttl_source=None,
            max_negative_ttl=max_negative_ttl,
            effective_ttl=0,
            ttl_source="none",
            source_fields=(),
            reason="invalid_soa",
        )

    if soa_minimum == 0:
        return TtlDecision(
            response_type=response_type,
            cacheable=False,
            soa_present=True,
            soa_ttl=soa_ttl,
            soa_minimum=soa_minimum,
            rfc2308_ttl=0,
            rfc2308_ttl_source="SOA.MINIMUM",
            max_negative_ttl=max_negative_ttl,
            effective_ttl=0,
            ttl_source="SOA.MINIMUM",
            source_fields=("SOA.MINIMUM",),
            reason="soa_minimum_zero",
        )

    rfc2308_ttl = min(soa_ttl, soa_minimum)
    rfc2308_ttl_source = (
        "SOA.MINIMUM" if soa_minimum <= soa_ttl else "SOA.TTL"
    )
    if max_negative_ttl < rfc2308_ttl:
        effective_ttl = max_negative_ttl
        ttl_source = "MAX_NEGATIVE_TTL"
        source_fields = (rfc2308_ttl_source, "MAX_NEGATIVE_TTL")
        reason = "max_negative_ttl_cap"
    else:
        effective_ttl = rfc2308_ttl
        ttl_source = rfc2308_ttl_source
        source_fields = (rfc2308_ttl_source,)
        reason = "rfc2308"

    return TtlDecision(
        response_type=response_type,
        cacheable=True,
        soa_present=True,
        soa_ttl=soa_ttl,
        soa_minimum=soa_minimum,
        rfc2308_ttl=rfc2308_ttl,
        rfc2308_ttl_source=rfc2308_ttl_source,
        max_negative_ttl=max_negative_ttl,
        effective_ttl=effective_ttl,
        ttl_source=ttl_source,
        source_fields=source_fields,
        reason=reason,
    )


class NegativeCache:
    def __init__(self, max_negative_ttl: int = DEFAULT_MAX_NEGATIVE_TTL):
        self.max_negative_ttl = require_int(
            max_negative_ttl, "max_negative_ttl", minimum=0
        )
        self.entries: dict[str, CacheEntry] = {}

    @classmethod
    def from_snapshot(cls, entries: Any, max_negative_ttl: int) -> "NegativeCache":
        if not isinstance(entries, list):
            raise ValueError("snapshot entries must be a list")
        cache = cls(max_negative_ttl)
        for value in entries:
            entry = CacheEntry.from_snapshot(value)
            cache.entries[entry.cache_key] = entry
        return cache

    def cleanup(
        self, current_time: int, trigger_query_seq: int | None, trigger: str
    ) -> list[dict[str, Any]]:
        current_time = require_int(current_time, "current_time", minimum=0)
        records: list[dict[str, Any]] = []
        for cache_key in sorted(self.entries):
            entry = self.entries[cache_key]
            if entry.expires_at > current_time:
                continue
            del self.entries[cache_key]
            records.append(
                {
                    "trigger": trigger,
                    "trigger_query_seq": trigger_query_seq,
                    "domain": entry.domain,
                    "qtype": entry.qtype,
                    "source_qtype": entry.source_qtype,
                    "negative_type": entry.negative_type,
                    "cache_key": entry.cache_key,
                    "expires_at": entry.expires_at,
                    "current_time": current_time,
                }
            )
        return records

    def lookup(
        self, domain: str, qtype: str, current_time: int
    ) -> tuple[CacheEntry | None, str | None]:
        domain = normalize_domain(domain)
        qtype = normalize_qtype(qtype)
        nx_key = make_cache_key(domain, "*", "NXDOMAIN")
        nx_entry = self.entries.get(nx_key)
        if nx_entry is not None and nx_entry.expires_at > current_time:
            return nx_entry, "NXDOMAIN wildcard covers all query types"

        nodata_key = make_cache_key(domain, qtype, "NODATA")
        nodata_entry = self.entries.get(nodata_key)
        if nodata_entry is not None and nodata_entry.expires_at > current_time:
            return nodata_entry, "NODATA entry matches the exact query type"
        return None, None

    def add_or_replace(
        self, event: dict[str, Any], decision: TtlDecision
    ) -> tuple[str, list[dict[str, Any]]]:
        if not decision.cacheable or event["negative_type"] not in NEGATIVE_TYPES:
            raise ValueError("only cacheable negative answers can be stored")

        domain = event["domain"]
        negative_type = event["negative_type"]
        qtype = "*" if negative_type == "NXDOMAIN" else event["qtype"]
        new_key = make_cache_key(domain, qtype, negative_type)
        new_expires_at = event["query_time"] + decision.effective_ttl

        if negative_type == "NXDOMAIN":
            old_keys = [
                key
                for key, entry in sorted(self.entries.items())
                if entry.domain == domain
            ]
        else:
            old_keys = [new_key] if new_key in self.entries else []

        replaced: list[dict[str, Any]] = []
        for old_key in old_keys:
            old_entry = self.entries.pop(old_key)
            replaced.append(
                {
                    "cache_key": old_entry.cache_key,
                    "domain": old_entry.domain,
                    "qtype": old_entry.qtype,
                    "source_qtype": old_entry.source_qtype,
                    "negative_type": old_entry.negative_type,
                    "old_expires_at": old_entry.expires_at,
                    "new_expires_at": new_expires_at,
                }
            )

        self.entries[new_key] = CacheEntry(
            domain=domain,
            qtype=qtype,
            negative_type=negative_type,
            expires_at=new_expires_at,
            created_at=event["query_time"],
            effective_ttl=decision.effective_ttl,
            rfc2308_ttl=decision.rfc2308_ttl,
            rfc2308_ttl_source=decision.rfc2308_ttl_source,
            ttl_source=decision.ttl_source,
            source_qtype=event["qtype"],
        )
        action = "replace" if replaced else "insert"
        return action, replaced

    def candidate_keys(self, domain: str, qtype: str) -> list[str]:
        return [
            make_cache_key(domain, "*", "NXDOMAIN"),
            make_cache_key(domain, qtype, "NODATA"),
        ]

    def domain_keys(self, domain: str) -> list[str]:
        domain = normalize_domain(domain)
        return sorted(
            key for key, entry in self.entries.items() if entry.domain == domain
        )

    def cross_type_nodata_keys(self, domain: str, qtype: str) -> list[str]:
        domain = normalize_domain(domain)
        qtype = normalize_qtype(qtype)
        return sorted(
            key
            for key, entry in self.entries.items()
            if entry.domain == domain
            and entry.negative_type == "NODATA"
            and entry.qtype != qtype
        )

    def entries_for_snapshot(self, logical_time: int) -> list[dict[str, Any]]:
        return [
            self.entries[key].to_snapshot(logical_time)
            for key in sorted(self.entries)
        ]


def cleanup_matches_query(
    cleanup_record: dict[str, Any], domain: str, qtype: str
) -> bool:
    if cleanup_record.get("domain") != domain:
        return False
    return cleanup_record.get("negative_type") == "NXDOMAIN" or cleanup_record.get(
        "qtype"
    ) == qtype


def process_events(
    events: list[dict[str, Any]],
    max_negative_ttl: int = DEFAULT_MAX_NEGATIVE_TTL,
    *,
    snapshot_state: SnapshotState | None = None,
    snapshot_every: int = 0,
    snapshot_callback: Callable[[dict[str, Any]], None] | None = None,
) -> RunResult:
    snapshot_every = require_int(snapshot_every, "snapshot_every", minimum=0)
    max_negative_ttl = require_int(
        max_negative_ttl, "max_negative_ttl", minimum=0
    )

    if snapshot_state is None:
        cache = NegativeCache(max_negative_ttl)
        details: list[dict[str, Any]] = []
        cleanups: list[dict[str, Any]] = []
        start_seq = 1
        logical_time = 0
        pending_load_cleanups: list[dict[str, Any]] = []
    else:
        if snapshot_state.cache.max_negative_ttl != max_negative_ttl:
            raise ValueError(
                "max_negative_ttl does not match the value stored in the snapshot"
            )
        cache = snapshot_state.cache
        details = [dict(item) for item in snapshot_state.processed_details]
        cleanups = []
        start_seq = snapshot_state.next_query_seq
        logical_time = snapshot_state.logical_time
        pending_load_cleanups = cache.cleanup(
            snapshot_state.logical_time, None, "snapshot_load"
        )
        cleanups.extend(pending_load_cleanups)

    if events:
        last_event_seq = events[-1]["seq"]
        if start_seq < 1 or start_seq > last_event_seq + 1:
            raise ValueError("snapshot next_query_seq is outside the event stream")
        next_event = next(
            (event for event in events if event["seq"] >= start_seq), None
        )
        if next_event is not None and next_event["query_time"] < logical_time:
            raise ValueError("snapshot logical_time is later than the next query")

    for event in events:
        if event["seq"] < start_seq:
            continue
        if event["seq"] != start_seq:
            raise ValueError(
                f"expected event seq {start_seq}, got {event['seq']}"
            )

        query_cleanups = cache.cleanup(event["query_time"], event["seq"], "query")
        cleanups.extend(query_cleanups)
        expired_records = pending_load_cleanups + query_cleanups
        pending_load_cleanups = []

        cache_keys_checked = cache.candidate_keys(event["domain"], event["qtype"])
        existing_domain_cache_keys = cache.domain_keys(event["domain"])
        cross_type_nodata_keys = cache.cross_type_nodata_keys(
            event["domain"], event["qtype"]
        )
        expired_matches = [
            record
            for record in expired_records
            if cleanup_matches_query(record, event["domain"], event["qtype"])
        ]
        entry, lookup_basis = cache.lookup(
            event["domain"], event["qtype"], event["query_time"]
        )

        if entry is not None:
            detail = {
                "seq": event["seq"],
                "domain": event["domain"],
                "qtype": event["qtype"],
                "query_time": event["query_time"],
                "upstream_response_type": event["response_type"],
                "decision": "hit",
                "basis": lookup_basis,
                "cache_keys_checked": cache_keys_checked,
                "existing_domain_cache_keys": existing_domain_cache_keys,
                "cross_type_nodata_keys": cross_type_nodata_keys,
                "cache_key": entry.cache_key,
                "cache_action": "hit",
                "returned_response_type": entry.negative_type,
                "returned_negative_type": entry.negative_type,
                "expires_at": entry.expires_at,
                "ttl_decision": None,
                "cached_entry_ttl": {
                    "effective_ttl": entry.effective_ttl,
                    "rfc2308_ttl": entry.rfc2308_ttl,
                    "rfc2308_ttl_source": entry.rfc2308_ttl_source,
                    "ttl_source": entry.ttl_source,
                    "created_at": entry.created_at,
                },
                "replaced_entries": [],
                "expired_reforward": False,
                "expired_cache_keys": [],
            }
        else:
            expired_reforward = bool(expired_matches)
            forward_basis = (
                "matching negative entry expired at or before the query time"
                if expired_reforward
                else "no unexpired negative cache entry"
            )
            decision = calculate_ttl(event, max_negative_ttl)
            replaced_entries: list[dict[str, Any]] = []
            cache_key: str | None = None
            expires_at: int | None = None
            cache_action: str

            if event["negative_type"] in NEGATIVE_TYPES and decision.cacheable:
                cache_action, replaced_entries = cache.add_or_replace(event, decision)
                cache_key = make_cache_key(
                    event["domain"],
                    "*" if event["negative_type"] == "NXDOMAIN" else event["qtype"],
                    event["negative_type"],
                )
                expires_at = event["query_time"] + decision.effective_ttl
            elif event["negative_type"] in NEGATIVE_TYPES:
                cache_action = "not_cached"
            else:
                cache_action = "positive_no_negative_cache"

            detail = {
                "seq": event["seq"],
                "domain": event["domain"],
                "qtype": event["qtype"],
                "query_time": event["query_time"],
                "upstream_response_type": event["response_type"],
                "decision": "forward",
                "basis": forward_basis,
                "cache_keys_checked": cache_keys_checked,
                "existing_domain_cache_keys": existing_domain_cache_keys,
                "cross_type_nodata_keys": cross_type_nodata_keys,
                "cache_key": cache_key,
                "cache_action": cache_action,
                "returned_response_type": event["response_type"],
                "returned_negative_type": event["negative_type"],
                "expires_at": expires_at,
                "ttl_decision": decision.to_dict(),
                "cached_entry_ttl": None,
                "replaced_entries": replaced_entries,
                "expired_reforward": expired_reforward,
                "expired_cache_keys": sorted(
                    {record["cache_key"] for record in expired_matches}
                ),
            }

        details.append(detail)
        logical_time = event["query_time"]
        start_seq = event["seq"] + 1

        if snapshot_every > 0 and event["seq"] % snapshot_every == 0:
            snapshot = make_snapshot(cache, details, logical_time, start_seq)
            if snapshot_callback is not None:
                snapshot_callback(snapshot)

    snapshot = make_snapshot(cache, details, logical_time, start_seq)
    summary = build_summary(details, cache, logical_time)
    return RunResult(
        details=details,
        cleanups=cleanups,
        summary=summary,
        snapshot=snapshot,
    )


def make_snapshot(
    cache: NegativeCache,
    details: list[dict[str, Any]],
    logical_time: int,
    next_query_seq: int,
) -> dict[str, Any]:
    return {
        "format_version": SNAPSHOT_FORMAT_VERSION,
        "logical_time": logical_time,
        "created_after_seq": next_query_seq - 1,
        "next_query_seq": next_query_seq,
        "max_negative_ttl": cache.max_negative_ttl,
        "entry_count": len(cache.entries),
        "entries": cache.entries_for_snapshot(logical_time),
        "processed_details": copy.deepcopy(details),
    }


def load_snapshot(path: str | os.PathLike[str]) -> SnapshotState:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("snapshot must be a JSON object")
    format_version = value.get("format_version", SNAPSHOT_FORMAT_VERSION)
    if format_version != SNAPSHOT_FORMAT_VERSION:
        raise ValueError(f"unsupported snapshot format_version: {format_version}")

    logical_time = require_int(value.get("logical_time"), "snapshot.logical_time", minimum=0)
    next_query_seq = require_int(
        value.get("next_query_seq"), "snapshot.next_query_seq", minimum=1
    )
    max_negative_ttl = require_int(
        value.get("max_negative_ttl", DEFAULT_MAX_NEGATIVE_TTL),
        "snapshot.max_negative_ttl",
        minimum=0,
    )
    cache = NegativeCache.from_snapshot(value.get("entries", []), max_negative_ttl)
    processed_details = value.get("processed_details", [])
    if not isinstance(processed_details, list):
        raise ValueError("snapshot.processed_details must be a list")
    if not all(isinstance(item, dict) for item in processed_details):
        raise ValueError("snapshot.processed_details items must be objects")
    if processed_details:
        last_detail_seq = processed_details[-1].get("seq")
        if last_detail_seq != next_query_seq - 1:
            raise ValueError(
                "snapshot processed_details do not end at next_query_seq - 1"
            )
    return SnapshotState(
        cache=cache,
        logical_time=logical_time,
        next_query_seq=next_query_seq,
        processed_details=[dict(item) for item in processed_details],
    )


def build_summary(
    details: list[dict[str, Any]], cache: NegativeCache, logical_time: int
) -> dict[str, Any]:
    domains: dict[str, dict[str, Any]] = {}
    domain_ttl_decisions: dict[str, dict[str, Any]] = {}
    hits = 0
    forwards = 0
    expired_reforwards = 0
    negative_cacheable_forwards = 0
    negative_uncacheable_forwards = 0
    positive_forwards = 0

    for detail in details:
        domain = detail["domain"]
        stats = domains.setdefault(
            domain,
            {
                "queries": 0,
                "hits": 0,
                "forwards": 0,
                "ttl_expired_reforwards": 0,
            },
        )
        stats["queries"] += 1
        if detail["decision"] == "hit":
            hits += 1
            stats["hits"] += 1
        else:
            forwards += 1
            stats["forwards"] += 1
            if detail["expired_reforward"]:
                expired_reforwards += 1
                stats["ttl_expired_reforwards"] += 1
            if detail["returned_response_type"] == POSITIVE_TYPE:
                positive_forwards += 1
            elif detail["cache_action"] in {"insert", "replace"}:
                negative_cacheable_forwards += 1
            else:
                negative_uncacheable_forwards += 1
        if detail.get("ttl_decision") is not None:
            ttl_decision = dict(detail["ttl_decision"])
            ttl_decision["seq"] = detail["seq"]
            ttl_decision["query_time"] = detail["query_time"]
            ttl_decision["qtype"] = detail["qtype"]
            ttl_decision["expires_at"] = detail["expires_at"]
            domain_ttl_decisions[domain] = ttl_decision

    for stats in domains.values():
        stats["hit_rate"] = round(stats["hits"] / stats["queries"], 6)

    return {
        "total_queries": len(details),
        "hits": hits,
        "forwards": forwards,
        "hit_rate": round(hits / len(details), 6) if details else 0.0,
        "ttl_expired_reforwards": expired_reforwards,
        "negative_cacheable_forwards": negative_cacheable_forwards,
        "negative_uncacheable_forwards": negative_uncacheable_forwards,
        "positive_forwards": positive_forwards,
        "domains": domains,
        "domain_ttl_decisions": domain_ttl_decisions,
        "cache_entries_at_end": len(cache.entries),
        "logical_time": logical_time,
    }


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    atomic_write_text(path, text)


def write_jsonl(path: str | os.PathLike[str], rows: Iterable[dict[str, Any]]) -> None:
    lines = [
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for row in rows
    ]
    atomic_write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def make_soa(
    owner: str,
    ttl: int,
    minimum: int,
    *,
    serial: int,
) -> dict[str, Any]:
    return {
        "owner": owner,
        "ttl": ttl,
        "serial": serial,
        "refresh": 3600,
        "retry": 600,
        "expire": 86400,
        "minimum": minimum,
    }


def generate_events(seed: int, count: int) -> list[dict[str, Any]]:
    seed = require_int(seed, "seed")
    count = require_int(count, "count", minimum=0)
    rng = random.Random(seed)

    primary = "timing.race.local"
    backups = [
        "backup-01.race.local",
        "backup-02.race.local",
        "backup-03.race.local",
        "backup-04.race.local",
        "backup-05.race.local",
    ]
    qtypes = ["A", "AAAA", "TXT"]

    scheduled: list[dict[str, Any]] = [
        {
            "seq": 1,
            "domain": primary,
            "qtype": "A",
            "query_time": 0,
            "response_type": "NOERROR",
            "negative_type": None,
            "soa": None,
            "answer": {"type": "A", "ttl": 120, "data": "192.0.2.10"},
        },
        {
            "seq": 2,
            "domain": backups[0],
            "qtype": "A",
            "query_time": 0,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": make_soa("race.local", 120, 60, serial=seed + 2),
        },
        {
            "seq": 3,
            "domain": backups[0],
            "qtype": "AAAA",
            "query_time": 10,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": make_soa("race.local", 120, 60, serial=seed + 3),
        },
        {
            "seq": 4,
            "domain": backups[1],
            "qtype": "A",
            "query_time": 15,
            "response_type": "NODATA",
            "negative_type": "NODATA",
            "soa": make_soa("race.local", 300, 30, serial=seed + 4),
        },
        {
            "seq": 5,
            "domain": backups[1],
            "qtype": "AAAA",
            "query_time": 20,
            "response_type": "NODATA",
            "negative_type": "NODATA",
            "soa": make_soa("race.local", 300, 30, serial=seed + 5),
        },
        {
            "seq": 6,
            "domain": primary,
            "qtype": "A",
            "query_time": 25,
            "response_type": "NOERROR",
            "negative_type": None,
            "soa": None,
            "answer": {"type": "A", "ttl": 120, "data": "192.0.2.10"},
        },
        {
            "seq": 7,
            "domain": backups[1],
            "qtype": "A",
            "query_time": 30,
            "response_type": "NODATA",
            "negative_type": "NODATA",
            "soa": make_soa("race.local", 300, 30, serial=seed + 7),
        },
        {
            "seq": 8,
            "domain": backups[0],
            "qtype": "A",
            "query_time": 60,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": make_soa("race.local", 180, 120, serial=seed + 8),
        },
        {
            "seq": 9,
            "domain": backups[0],
            "qtype": "TXT",
            "query_time": 61,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": make_soa("race.local", 180, 120, serial=seed + 9),
        },
        {
            "seq": 10,
            "domain": backups[2],
            "qtype": "A",
            "query_time": 62,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": None,
        },
        {
            "seq": 11,
            "domain": backups[2],
            "qtype": "A",
            "query_time": 63,
            "response_type": "NXDOMAIN",
            "negative_type": "NXDOMAIN",
            "soa": make_soa("race.local", 60, 0, serial=seed + 11),
        },
        {
            "seq": 12,
            "domain": backups[3],
            "qtype": "TXT",
            "query_time": 64,
            "response_type": "NODATA",
            "negative_type": "NODATA",
            "soa": make_soa("race.local", 80, 40, serial=seed + 12),
        },
    ]

    events = scheduled[:count]
    current_time = events[-1]["query_time"] if events else 0
    next_seq = len(events) + 1

    while len(events) < count:
        if next_seq % 7 == 0:
            current_time += rng.randint(1, 8)
            qtype = rng.choice(["A", "AAAA"])
            data = "192.0.2.10" if qtype == "A" else "2001:db8::10"
            events.append(
                {
                    "seq": next_seq,
                    "domain": primary,
                    "qtype": qtype,
                    "query_time": current_time,
                    "response_type": "NOERROR",
                    "negative_type": None,
                    "soa": None,
                    "answer": {"type": qtype, "ttl": 120, "data": data},
                }
            )
        else:
            current_time += rng.choice([0, 1, 2, 3, 5, 8])
            domain = rng.choice(backups)
            qtype = rng.choice(qtypes)
            response_type = rng.choices(
                ["NXDOMAIN", "NODATA"], weights=[3, 2], k=1
            )[0]
            ttl = rng.choice([30, 60, 90, 120, 240, 600])
            minimum = rng.choice([0, 10, 20, 30, 60, 120, 300])
            if next_seq % 17 == 0:
                soa = None
            elif next_seq % 19 == 0:
                soa = make_soa("race.local", ttl, 0, serial=seed + next_seq)
            else:
                soa = make_soa(
                    "race.local", ttl, minimum, serial=seed + next_seq
                )
            events.append(
                {
                    "seq": next_seq,
                    "domain": domain,
                    "qtype": qtype,
                    "query_time": current_time,
                    "response_type": response_type,
                    "negative_type": response_type,
                    "soa": soa,
                }
            )
        next_seq += 1

    return events


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic RFC 2308 negative DNS cache replay tool"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate a deterministic query event stream"
    )
    generate_parser.add_argument("--seed", type=int, required=True)
    generate_parser.add_argument("--count", type=int, required=True)
    generate_parser.add_argument("--output", default="events.jsonl")

    run_parser = subparsers.add_parser(
        "run", help="replay an event stream through the negative cache"
    )
    run_parser.add_argument("--events", default="events.jsonl")
    run_parser.add_argument("--max-negative-ttl", type=int, default=None)
    run_parser.add_argument("--detail-output", default="query-details.jsonl")
    run_parser.add_argument("--summary-output", default="summary.json")
    run_parser.add_argument("--snapshot-output", default="cache-snapshot.json")
    run_parser.add_argument("--cleanup-output", default="cleanups.jsonl")
    run_parser.add_argument("--snapshot-every", type=int, default=0)
    run_parser.add_argument("--snapshot-dir", default="snapshots")
    run_parser.add_argument("--resume-from")

    return parser


def command_generate(args: argparse.Namespace) -> int:
    events = generate_events(args.seed, args.count)
    write_jsonl(args.output, events)
    digest = hashlib.sha256(
        Path(args.output).read_bytes()
    ).hexdigest()
    print(
        json.dumps(
            {
                "output": str(args.output),
                "seed": args.seed,
                "count": len(events),
                "sha256": digest,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    events = load_events(args.events)
    snapshot_state = load_snapshot(args.resume_from) if args.resume_from else None

    if args.max_negative_ttl is None:
        max_negative_ttl = (
            snapshot_state.cache.max_negative_ttl
            if snapshot_state is not None
            else DEFAULT_MAX_NEGATIVE_TTL
        )
    else:
        max_negative_ttl = args.max_negative_ttl
    if snapshot_state is not None and max_negative_ttl != snapshot_state.cache.max_negative_ttl:
        raise ValueError(
            "--max-negative-ttl does not match the resume snapshot"
        )

    def write_periodic_snapshot(snapshot: dict[str, Any]) -> None:
        if args.snapshot_every <= 0:
            return
        path = (
            Path(args.snapshot_dir)
            / f"snapshot-after-{snapshot['created_after_seq']:08d}.json"
        )
        write_json(path, snapshot)

    result = process_events(
        events,
        max_negative_ttl,
        snapshot_state=snapshot_state,
        snapshot_every=args.snapshot_every,
        snapshot_callback=write_periodic_snapshot,
    )
    write_jsonl(args.detail_output, result.details)
    write_jsonl(args.cleanup_output, result.cleanups)
    write_json(args.summary_output, result.summary)
    write_json(args.snapshot_output, result.snapshot)
    print(json.dumps(result.summary, ensure_ascii=False, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return command_generate(args)
        if args.command == "run":
            return command_run(args)
        parser.error(f"unknown command: {args.command}")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
