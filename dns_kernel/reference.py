"""Independent reference judge for expiry times and upstream selection.

This module deliberately does not import ``dns_kernel.engine`` or its helper
functions.  It recomputes the truth from the event file in memory.
"""

import hashlib
import json


DEFAULT_CONFIG = {
    "failure_threshold": 3,
    "recovery_threshold": 2,
    "rtt_ewma_alpha": 0.5,
    "rtt_window": 5,
    "default_positive_ttl_s": 300,
}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _norm_name(value):
    if not isinstance(value, str):
        raise ValueError("query name must be a string")
    name = value.strip().lower()
    while name.endswith("."):
        name = name[:-1]
    return name


def _norm_type(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("record type must be a non-empty string")
    return value.strip().upper()


def _integer(value, label):
    if value is None:
        raise ValueError("%s is required" % label)
    if isinstance(value, bool):
        raise ValueError("%s must be an integer" % label)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 10)
        except ValueError:
            raise ValueError("%s must be an integer" % label)
    raise ValueError("%s must be an integer" % label)


def _classify(resolution, qtype):
    rcode = resolution.get("rcode", 0)
    if isinstance(rcode, str):
        text = rcode.strip().upper()
        if text in ("NXDOMAIN", "NAME_NOT_FOUND", "3"):
            rcode = 3
        elif text in ("NOERROR", "NO_ERROR", "0"):
            rcode = 0
        else:
            return "ERROR"
    if rcode == 3:
        return "NXDOMAIN"
    if rcode != 0:
        return "ERROR"
    for answer in resolution.get("answers", []):
        if isinstance(answer, dict):
            answer_type = answer.get("type")
            if isinstance(answer_type, str) and answer_type.strip():
                if _norm_type(answer_type) == qtype:
                    return "POSITIVE"
    return "NODATA"


def _positive_ttl(resolution, config):
    if resolution.get("ttl_ms") is not None:
        return max(0, _integer(resolution["ttl_ms"], "ttl_ms")), "resolution.ttl_ms"
    if resolution.get("ttl_s") is not None:
        return (
            max(0, _integer(resolution["ttl_s"], "ttl_s")) * 1000,
            "resolution.ttl_s",
        )
    answer_ttls = []
    for answer in resolution.get("answers", []):
        if isinstance(answer, dict) and answer.get("ttl_s") is not None:
            answer_ttls.append(max(0, _integer(answer["ttl_s"], "answer ttl_s")) * 1000)
    if answer_ttls:
        return min(answer_ttls), "min(answers.ttl_s)"
    return (
        max(0, _integer(config["default_positive_ttl_s"], "default_positive_ttl_s"))
        * 1000,
        "config.default_positive_ttl_s",
    )


def _events(sample):
    rows = []
    for item in sample.get("soa_records", []):
        rows.append((_order(item, 0), "soa", item))
    for item in sample.get("health_samples", []):
        rows.append((_order(item, 1), "health", item))
    for item in sample.get("queries", []):
        rows.append((_order(item, 2), "query", item))
    rows.sort(key=lambda row: (row[0], row[1], str(row[2].get("id", ""))))
    return rows


def _order(item, priority):
    return (
        _integer(item.get("t", item.get("logical_time")), "event logical time"),
        priority,
        _integer(item.get("seq", 0), "event seq"),
        str(item.get("id", "")),
    )


class ReferenceJudge:
    def __init__(self, sample):
        self.sample = sample
        config = dict(DEFAULT_CONFIG)
        config.update(sample.get("config", {}))
        self.config = config
        self.soa = {}
        self.entries = []
        self.entry_sequence = 0
        self.upstreams = {}
        self.health_events = []
        self.soa_events = []
        self.reappraisals = []
        self.queries = []
        self.last_upstream_by_qname = {}
        self.resolutions = {}
        for resolution in sample.get("resolutions", []):
            self.resolutions[resolution.get("query_id")] = resolution
        for upstream in sample.get("upstreams", []):
            upstream_id = str(upstream.get("id"))
            base = _integer(upstream.get("base_rtt_ms", 100), "base_rtt_ms")
            self.upstreams[upstream_id] = {
                "upstream_id": upstream_id,
                "priority": _integer(upstream.get("priority", 100), "priority"),
                "base_rtt_ms": base,
                "healthy": True,
                "consecutive_failures": 0,
                "consecutive_successes": 0,
                "rtt_samples_ms": [],
                "ewma_rtt_ms": base,
                "last_sample_at": None,
                "removed_at": None,
                "recovered_at": None,
                "removal_count": 0,
                "recovery_count": 0,
            }

    def run(self):
        for _, event_type, item in _events(self.sample):
            if event_type == "soa":
                self._soa_event(item)
            elif event_type == "health":
                self._health_event(item)
            else:
                self._query_event(item)
        return self.report()

    def _soa_event(self, item):
        zone = _norm_name(item.get("zone"))
        t = _integer(item.get("t"), "soa t")
        minimum = _integer(item.get("minimum"), "soa minimum")
        authority = _integer(
            item.get("authority_ttl", item.get("ttl")), "soa authority_ttl"
        )
        previous = self.soa.get(zone)
        if previous is None:
            change_type = "initial"
        elif (
            previous["minimum"] != minimum
            or previous["authority_ttl"] != authority
        ):
            change_type = "ttl_changed"
        elif previous["serial"] != _integer(item.get("serial", 0), "soa serial"):
            change_type = "serial_only"
        else:
            change_type = "unchanged"
        self.soa_events.append(
            {
                "event_id": str(item.get("id", "")),
                "zone": zone,
                "logical_time": t,
                "serial": _integer(item.get("serial", 0), "soa serial"),
                "minimum": minimum,
                "authority_ttl": authority,
                "change_type": change_type,
            }
        )
        self.soa[zone] = {
            "event_id": str(item.get("id", "")),
            "t": t,
            "serial": _integer(item.get("serial", 0), "soa serial"),
            "minimum": minimum,
            "authority_ttl": authority,
        }
        for entry in self.entries:
            if not entry["active"]:
                continue
            if entry["zone"] != zone or entry["kind"] not in ("nxdomain", "nodata"):
                continue
            if (
                entry["soa_minimum"] == minimum
                and entry["soa_authority_ttl"] == authority
            ):
                continue
            if entry["expires_at"] <= t:
                entry["active"] = False
                entry["invalidated_at"] = entry["expires_at"]
                entry["invalidation_reason"] = "expired"
                continue
            old_expiry = entry["expires_at"]
            old_ttl = entry["ttl_ms"]
            new_ttl = min(minimum, authority) * 1000
            new_expiry = entry["created_at"] + new_ttl
            changed = []
            if entry["soa_minimum"] != minimum:
                changed.append("minimum")
            if entry["soa_authority_ttl"] != authority:
                changed.append("authority_ttl")
            if new_expiry <= t:
                decision = "invalidated"
                entry["active"] = False
                entry["invalidated_at"] = t
                entry["invalidation_reason"] = "soa_changed_invalidated"
            elif new_expiry >= old_expiry:
                decision = "renewed"
            else:
                decision = "shortened"
            entry["expires_at"] = new_expiry
            entry["ttl_ms"] = new_ttl
            entry["soa_event_id"] = self.soa[zone]["event_id"]
            entry["soa_serial"] = self.soa[zone]["serial"]
            entry["soa_minimum"] = minimum
            entry["soa_authority_ttl"] = authority
            self.reappraisals.append(
                {
                    "origin_query_id": entry["origin_query_id"],
                    "qname": entry["qname"],
                    "qtype": entry["qtype"],
                    "zone": zone,
                    "changed_at": t,
                    "soa_event_id": self.soa[zone]["event_id"],
                    "old_expires_at": old_expiry,
                    "new_expires_at": new_expiry,
                    "old_ttl_ms": old_ttl,
                    "new_ttl_ms": new_ttl,
                    "decision": decision,
                    "changed_fields": changed,
                    "field_sources": {
                        "minimum": {
                            "new": minimum,
                            "source": "soa_records[%s].minimum"
                            % self.soa[zone]["event_id"],
                        },
                        "authority_ttl": {
                            "new": authority,
                            "source": "soa_records[%s].authority_ttl"
                            % self.soa[zone]["event_id"],
                        },
                    },
                }
            )

    def _health_event(self, item):
        upstream_id = str(item.get("upstream_id", item.get("upstream", "")))
        t = _integer(item.get("t"), "health t")
        state = self.upstreams.get(upstream_id)
        if state is None:
            base = _integer(item.get("base_rtt_ms", 100), "base_rtt_ms")
            state = {
                "upstream_id": upstream_id,
                "priority": 100,
                "base_rtt_ms": base,
                "healthy": True,
                "consecutive_failures": 0,
                "consecutive_successes": 0,
                "rtt_samples_ms": [],
                "ewma_rtt_ms": base,
                "last_sample_at": None,
                "removed_at": None,
                "recovered_at": None,
                "removal_count": 0,
                "recovery_count": 0,
            }
            self.upstreams[upstream_id] = state
        success = item.get("success")
        if success is None:
            success = item.get("rtt_ms") is not None
        success = bool(success)
        if success:
            rtt = max(0, _integer(item.get("rtt_ms"), "health rtt_ms"))
            state["rtt_samples_ms"].append(rtt)
            state["rtt_samples_ms"] = state["rtt_samples_ms"][
                -max(1, _integer(self.config["rtt_window"], "rtt_window")) :
            ]
            alpha = float(self.config["rtt_ewma_alpha"])
            prior = state["ewma_rtt_ms"]
            state["ewma_rtt_ms"] = int(round(alpha * rtt + (1.0 - alpha) * prior))
            state["consecutive_failures"] = 0
            state["consecutive_successes"] += 1
            if (
                not state["healthy"]
                and state["consecutive_successes"]
                >= _integer(self.config["recovery_threshold"], "recovery_threshold")
            ):
                state["healthy"] = True
                state["recovered_at"] = t
                state["recovery_count"] += 1
                self.health_events.append(
                    {
                        "upstream_id": upstream_id,
                        "logical_time": t,
                        "event_type": "recovered",
                        "reason": "consecutive_successes>=%s"
                        % self.config["recovery_threshold"],
                    }
                )
        else:
            state["consecutive_failures"] += 1
            state["consecutive_successes"] = 0
            if (
                state["healthy"]
                and state["consecutive_failures"]
                >= _integer(self.config["failure_threshold"], "failure_threshold")
            ):
                state["healthy"] = False
                state["removed_at"] = t
                state["removal_count"] += 1
                self.health_events.append(
                    {
                        "upstream_id": upstream_id,
                        "logical_time": t,
                        "event_type": "removed",
                        "reason": "consecutive_failures>=%s"
                        % self.config["failure_threshold"],
                    }
                )
        state["last_sample_at"] = t

    def _select(self):
        healthy = [state for state in self.upstreams.values() if state["healthy"]]
        if not healthy:
            return None
        healthy.sort(
            key=lambda state: (
                state["ewma_rtt_ms"],
                state["priority"],
                state["upstream_id"],
            )
        )
        return healthy[0]["upstream_id"]

    def _query_event(self, item):
        qname = _norm_name(item.get("qname", item.get("name")))
        qtype = _norm_type(item.get("qtype", item.get("type")))
        t = _integer(item.get("t"), "query t")
        query_id = str(item.get("id", item.get("query_id", "")))
        resolution = self._resolution_for(item)
        zone = self._zone(qname, item, resolution)
        selected = self._select()
        previous = self.last_upstream_by_qname.get(qname)
        hit = self._hit(qname, qtype, t)
        forwarded = False
        switched = False
        recheck_reason = None
        status = None
        cache_result = None
        hit_kind = None
        hit_basis = None
        entry = None
        origin = None
        expires_at = None
        ttl_ms = None
        classification = None
        if hit is not None:
            entry, hit_basis = hit
            hit_kind = entry["kind"]
            status = "direct_hit" if hit_kind == "positive" else "negative_hit"
            cache_result = hit_kind
            origin = entry["origin_query_id"]
            expires_at = entry["expires_at"]
            ttl_ms = entry["ttl_ms"]
        else:
            recheck_reason, stale = self._miss_reason(qname, qtype, t)
            status = "rechecked"
            cache_result = "miss"
            forwarded = selected is not None
            switched = bool(
                forwarded and previous is not None and previous != selected
            )
            if resolution is None:
                status = "unresolved"
            else:
                classification = _classify(resolution, qtype)
                if classification in ("POSITIVE", "NXDOMAIN", "NODATA"):
                    entry = self._make_entry(
                        query_id,
                        item,
                        resolution,
                        qname,
                        qtype,
                        zone,
                        selected,
                        t,
                        classification,
                    )
                    origin = query_id
                    expires_at = entry["expires_at"]
                    ttl_ms = entry["ttl_ms"]
                else:
                    status = "unresolved"
        if forwarded:
            self.last_upstream_by_qname[qname] = selected
        self.queries.append(
            {
                "query_id": query_id,
                "logical_time": t,
                "qname": qname,
                "qtype": qtype,
                "zone": zone,
                "source": str(item.get("source", "")),
                "status": status,
                "cache_result": cache_result,
                "hit_kind": hit_kind,
                "hit_basis": hit_basis,
                "recheck_reason": recheck_reason,
                "selected_upstream": selected,
                "previous_upstream": previous,
                "upstream_switched": switched,
                "forwarded": forwarded,
                "resolution_id": None if resolution is None else resolution.get("id"),
                "resolution_classification": classification,
                "cache_entry_origin_query_id": origin,
                "expires_at": expires_at,
                "ttl_ms": ttl_ms,
            }
        )

    def _resolution_for(self, query):
        explicit = query.get("resolution_id")
        if explicit is not None:
            for resolution in self.sample.get("resolutions", []):
                if resolution.get("id") == explicit:
                    return resolution
        query_id = query.get("id", query.get("query_id"))
        for resolution in self.sample.get("resolutions", []):
            if resolution.get("query_id") == query_id:
                return resolution
        return None

    def _zone(self, qname, query, resolution):
        values = []
        if resolution is not None and resolution.get("zone"):
            values.append(_norm_name(resolution["zone"]))
        if query.get("zone"):
            values.append(_norm_name(query["zone"]))
        for value in values:
            if value in self.soa:
                return value
        matches = [
            zone
            for zone in self.soa
            if qname == zone or qname.endswith("." + zone)
        ]
        if matches:
            matches.sort(key=lambda value: (-len(value), value))
            return matches[0]
        if values:
            return values[0]
        raise ValueError("cannot identify zone for %s/%s" % (qname, _norm_type(query.get("qtype", query.get("type")))))

    def _hit(self, qname, qtype, t):
        exact = None
        for entry in self.entries:
            if (
                entry["active"]
                and entry["qname"] == qname
                and entry["qtype"] == qtype
                and entry["expires_at"] > t
            ):
                exact = entry
        if exact is not None:
            return exact, "exact"
        fallback = None
        for entry in self.entries:
            if (
                entry["active"]
                and entry["qname"] == qname
                and entry["kind"] == "nxdomain"
                and entry["expires_at"] > t
            ):
                fallback = entry
        if fallback is not None:
            return fallback, "nxdomain_fallback"
        return None

    def _miss_reason(self, qname, qtype, t):
        latest = None
        for entry in self.entries:
            if entry["qname"] == qname and (
                entry["qtype"] == qtype or entry["kind"] == "nxdomain"
            ):
                latest = entry
        if latest is not None and latest["active"] and latest["expires_at"] <= t:
            latest["active"] = False
            latest["invalidated_at"] = t
            latest["invalidation_reason"] = "expired"
            return "expired", latest
        if (
            latest is not None
            and latest["invalidation_reason"] == "soa_changed_invalidated"
        ):
            return "soa_changed_invalidated", latest
        if latest is not None and latest["invalidation_reason"] == "expired":
            return "expired", latest
        return "no_entry", None

    def _make_entry(
        self,
        query_id,
        query,
        resolution,
        qname,
        qtype,
        zone,
        selected,
        t,
        classification,
    ):
        self.entry_sequence += 1
        source = str(resolution.get("source", query.get("source", "")))
        upstream_id = resolution.get("upstream_id", selected)
        entry = {
            "_sequence": self.entry_sequence,
            "origin_query_id": query_id,
            "resolution_id": resolution.get("id"),
            "qname": qname,
            "qtype": qtype,
            "zone": zone,
            "source": source,
            "upstream_id": upstream_id,
            "created_at": t,
            "active": True,
            "invalidated_at": None,
            "invalidation_reason": None,
            "soa_event_id": None,
            "soa_serial": None,
            "soa_minimum": None,
            "soa_authority_ttl": None,
        }
        if classification == "POSITIVE":
            entry["kind"] = "positive"
            entry["ttl_ms"], entry["ttl_rule"] = _positive_ttl(
                resolution, self.config
            )
        else:
            soa = self.soa.get(zone)
            if soa is None:
                raise ValueError("negative response for %s has no SOA" % qname)
            entry["kind"] = (
                "nxdomain" if classification == "NXDOMAIN" else "nodata"
            )
            entry["ttl_ms"] = min(soa["minimum"], soa["authority_ttl"]) * 1000
            entry["ttl_rule"] = "min(soa.minimum, soa.authority_ttl)"
            entry["soa_event_id"] = soa["event_id"]
            entry["soa_serial"] = soa["serial"]
            entry["soa_minimum"] = soa["minimum"]
            entry["soa_authority_ttl"] = soa["authority_ttl"]
        entry["expires_at"] = t + entry["ttl_ms"]
        self.entries.append(entry)
        return entry

    def report(self):
        public_entries = []
        for entry in self.entries:
            public_entries.append(
                {
                    key: value
                    for key, value in entry.items()
                    if key != "_sequence"
                }
            )
        totals = {
            "queries": len(self.queries),
            "direct_hits": sum(
                1 for item in self.queries if item["status"] == "direct_hit"
            ),
            "negative_cache_hits": sum(
                1 for item in self.queries if item["status"] == "negative_hit"
            ),
            "nxdomain_hits": sum(
                1
                for item in self.queries
                if item["status"] == "negative_hit"
                and item["hit_kind"] == "nxdomain"
            ),
            "nodata_hits": sum(
                1
                for item in self.queries
                if item["status"] == "negative_hit" and item["hit_kind"] == "nodata"
            ),
            "nxdomain_fallback_hits": sum(
                1 for item in self.queries if item["hit_basis"] == "nxdomain_fallback"
            ),
            "rechecks": sum(
                1
                for item in self.queries
                if item["status"] in ("rechecked", "unresolved")
            ),
            "recheck_no_entry": sum(
                1 for item in self.queries if item["recheck_reason"] == "no_entry"
            ),
            "recheck_expired": sum(
                1 for item in self.queries if item["recheck_reason"] == "expired"
            ),
            "recheck_soa_changed_invalidated": sum(
                1
                for item in self.queries
                if item["recheck_reason"] == "soa_changed_invalidated"
            ),
            "unresolved": sum(
                1 for item in self.queries if item["status"] == "unresolved"
            ),
            "forwarded_queries": sum(1 for item in self.queries if item["forwarded"]),
            "upstream_switches": sum(
                1 for item in self.queries if item["upstream_switched"]
            ),
            "soa_reappraisals": len(self.reappraisals),
            "soa_invalidations": sum(
                1
                for item in self.reappraisals
                if item["decision"] == "invalidated"
            ),
            "upstream_removals": sum(
                1 for item in self.health_events if item["event_type"] == "removed"
            ),
            "upstream_recoveries": sum(
                1 for item in self.health_events if item["event_type"] == "recovered"
            ),
        }
        return {
            "schema": "dns-kernel-reference-v1",
            "dataset_id": _sample_digest(self.sample),
            "queries": self.queries,
            "soa_events": self.soa_events,
            "cache_entries": public_entries,
            "soa_reappraisals": self.reappraisals,
            "upstream_states": list(self.upstreams.values()),
            "health_events": self.health_events,
            "totals": totals,
        }


def reference_report(sample):
    return ReferenceJudge(sample).run()


def _sample_digest(sample):
    normalized = dict(sample)
    if isinstance(sample.get("meta"), dict):
        meta = dict(sample["meta"])
        meta.pop("sample_digest", None)
        normalized["meta"] = meta
    return hashlib.sha256(_canonical(normalized).encode("utf-8")).hexdigest()

