"""Persistent DNS cache, negative-TTL and upstream-selection kernel."""

import hashlib
import json
import sqlite3

from .common import (
    as_int,
    canonical_json,
    classify_resolution,
    effective_negative_ttl_s,
    event_key,
    merge_config,
    normalize_qname,
    normalize_qtype,
    positive_ttl_ms,
    sha256_text,
)


SCHEMA_VERSION = "dns-kernel-schema-v1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS soa_state (
    zone TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    serial INTEGER NOT NULL,
    minimum INTEGER NOT NULL,
    authority_ttl INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS soa_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    zone TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    serial INTEGER NOT NULL,
    minimum INTEGER NOT NULL,
    authority_ttl INTEGER NOT NULL,
    change_type TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cache_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qname TEXT NOT NULL,
    qtype TEXT NOT NULL,
    kind TEXT NOT NULL,
    zone TEXT NOT NULL,
    source TEXT NOT NULL,
    upstream_id TEXT,
    origin_query_id TEXT NOT NULL,
    resolution_id TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ttl_ms INTEGER NOT NULL,
    ttl_rule TEXT NOT NULL,
    soa_event_id TEXT,
    soa_serial INTEGER,
    soa_minimum INTEGER,
    soa_authority_ttl INTEGER,
    active INTEGER NOT NULL,
    invalidated_at INTEGER,
    invalidation_reason TEXT,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_key
ON cache_entries(qname, qtype, active, expires_at);

CREATE INDEX IF NOT EXISTS idx_cache_nx
ON cache_entries(qname, kind, active, expires_at);

CREATE TABLE IF NOT EXISTS soa_reappraisals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL,
    qname TEXT NOT NULL,
    qtype TEXT NOT NULL,
    zone TEXT NOT NULL,
    changed_at INTEGER NOT NULL,
    soa_event_id TEXT NOT NULL,
    old_expires_at INTEGER NOT NULL,
    new_expires_at INTEGER NOT NULL,
    old_ttl_ms INTEGER NOT NULL,
    new_ttl_ms INTEGER NOT NULL,
    decision TEXT NOT NULL,
    changed_fields TEXT NOT NULL,
    field_sources_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS upstream_state (
    upstream_id TEXT PRIMARY KEY,
    priority INTEGER NOT NULL,
    base_rtt_ms INTEGER NOT NULL,
    healthy INTEGER NOT NULL,
    consecutive_failures INTEGER NOT NULL,
    consecutive_successes INTEGER NOT NULL,
    rtt_samples_json TEXT NOT NULL,
    ewma_rtt_ms INTEGER,
    last_sample_at INTEGER,
    removed_at INTEGER,
    recovered_at INTEGER,
    removal_count INTEGER NOT NULL,
    recovery_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS health_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    upstream_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_outcomes (
    query_id TEXT PRIMARY KEY,
    event_seq INTEGER NOT NULL,
    logical_time INTEGER NOT NULL,
    qname TEXT NOT NULL,
    qtype TEXT NOT NULL,
    zone TEXT NOT NULL,
    source TEXT NOT NULL,
    arrival_group TEXT,
    status TEXT NOT NULL,
    cache_result TEXT NOT NULL,
    hit_kind TEXT,
    hit_basis TEXT,
    recheck_reason TEXT,
    selected_upstream TEXT,
    previous_upstream TEXT,
    upstream_switched INTEGER NOT NULL,
    forwarded INTEGER NOT NULL,
    resolution_id TEXT,
    resolution_classification TEXT,
    cache_entry_id INTEGER,
    cache_entry_origin_query_id TEXT,
    expires_at INTEGER,
    ttl_ms INTEGER,
    rationale_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_key TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    processed_order INTEGER NOT NULL
);
"""


class KernelError(RuntimeError):
    pass


class SnapshotError(KernelError):
    pass


def _row_dict(cursor, row):
    return {description[0]: row[index] for index, description in enumerate(cursor.description)}


def _fetch_all_dicts(conn, sql, parameters=()):
    cursor = conn.execute(sql, parameters)
    return [_row_dict(cursor, row) for row in cursor.fetchall()]


def _open(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def initialize_database(conn, drop=False):
    if drop:
        for table in (
            "processed_events",
            "query_outcomes",
            "health_events",
            "soa_reappraisals",
            "cache_entries",
            "soa_events",
            "upstream_state",
            "soa_state",
            "meta",
        ):
            conn.execute("DROP TABLE IF EXISTS %s" % table)
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def _meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return default if row is None else row[0]


def _meta_set(conn, key, value):
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _state_payload(conn):
    """Canonical representation used for snapshot replacement detection."""
    payload = {}
    for table in (
        "meta",
        "soa_state",
        "soa_events",
        "cache_entries",
        "soa_reappraisals",
        "upstream_state",
        "health_events",
        "query_outcomes",
        "processed_events",
    ):
        rows = _fetch_all_dicts(conn, "SELECT * FROM %s ORDER BY rowid" % table)
        if table == "meta":
            rows = [row for row in rows if row["key"] != "state_digest"]
        for row in rows:
            for key in tuple(row.keys()):
                if key.endswith("_json"):
                    try:
                        row[key] = json.loads(row[key])
                    except (TypeError, ValueError):
                        pass
        payload[table] = rows
    return payload


def compute_state_digest(conn):
    payload = _state_payload(conn)
    return sha256_text(canonical_json(payload))


def verify_database(conn, expected_digest=None):
    stored = _meta_get(conn, "state_digest")
    if stored is None:
        return {
            "sealed": False,
            "stored_digest": None,
            "computed_digest": compute_state_digest(conn),
            "expected_digest": expected_digest,
            "ok": expected_digest is None,
        }
    computed = compute_state_digest(conn)
    ok = computed == stored
    if expected_digest is not None:
        ok = ok and expected_digest == stored
    result = {
        "sealed": True,
        "stored_digest": stored,
        "computed_digest": computed,
        "expected_digest": expected_digest,
        "ok": ok,
    }
    if not ok:
        raise SnapshotError(
            "snapshot digest mismatch: stored=%s computed=%s expected=%s"
            % (stored, computed, expected_digest)
        )
    return result


def sample_digest(sample):
    normalized = dict(sample)
    if isinstance(sample.get("meta"), dict):
        meta = dict(sample["meta"])
        meta.pop("sample_digest", None)
        normalized["meta"] = meta
    return sha256_text(canonical_json(normalized))


def _event_tuple(item, priority, fallback_index):
    logical_time = as_int(item.get("t", item.get("logical_time")), "event logical time")
    sequence = as_int(item.get("seq", fallback_index), "event seq")
    identity = str(item.get("id", ""))
    return (logical_time, priority, sequence, identity)


def iter_sample_events(sample):
    events = []
    for index, item in enumerate(sample.get("soa_records", [])):
        events.append(("soa", item, _event_tuple(item, 0, index)))
    for index, item in enumerate(sample.get("health_samples", [])):
        events.append(("health", item, _event_tuple(item, 1, index)))
    for index, item in enumerate(sample.get("queries", [])):
        events.append(("query", item, _event_tuple(item, 2, index)))
    events.sort(key=lambda item: (item[2], item[0], item[1].get("id", "")))
    return events


def _find_resolution(sample, query):
    resolutions = sample.get("resolutions", [])
    query_id = query.get("id", query.get("query_id"))
    explicit = query.get("resolution_id")
    if explicit is not None:
        for resolution in resolutions:
            if resolution.get("id") == explicit:
                return resolution
    for resolution in resolutions:
        if resolution.get("query_id") == query_id:
            return resolution
    return None


def _zone_for(qname, qtype, query, resolution, soa_state):
    candidates = []
    for value in (
        (resolution or {}).get("zone"),
        query.get("zone"),
    ):
        if value:
            candidates.append(normalize_qname(value))
    for zone in candidates:
        if zone in soa_state:
            return zone
    matches = [
        zone
        for zone in soa_state
        if qname == zone or qname.endswith("." + zone)
    ]
    if matches:
        return sorted(matches, key=lambda value: (-len(value), value))[0]
    if candidates:
        return candidates[0]
    raise KernelError("cannot identify authoritative zone for %s/%s" % (qname, qtype))


class DNSCacheKernel:
    def __init__(self, conn, sample, config, dataset_id, query_limit=None):
        self.conn = conn
        self.sample = sample
        self.config = config
        self.dataset_id = dataset_id
        self.query_limit = query_limit
        self.events = iter_sample_events(sample)
        self.meta = {}
        self.soa_state = {}
        self._load_soa_state()
        self._ensure_upstreams()
        self.new_query_count = 0
        self.processed_order = self._next_processed_order()

    def _load_soa_state(self):
        rows = self.conn.execute("SELECT * FROM soa_state ORDER BY logical_time, rowid").fetchall()
        for row in rows:
            self.soa_state[row["zone"]] = {
                "event_id": row["event_id"],
                "t": row["logical_time"],
                "serial": row["serial"],
                "minimum": row["minimum"],
                "authority_ttl": row["authority_ttl"],
            }

    def _next_processed_order(self):
        row = self.conn.execute(
            "SELECT COALESCE(MAX(processed_order), 0) FROM processed_events"
        ).fetchone()
        return int(row[0]) + 1

    def _ensure_upstreams(self):
        for upstream in self.sample.get("upstreams", []):
            upstream_id = str(upstream.get("id"))
            if not upstream_id or upstream_id == "None":
                raise KernelError("upstream id is required")
            exists = self.conn.execute(
                "SELECT 1 FROM upstream_state WHERE upstream_id=?", (upstream_id,)
            ).fetchone()
            if exists is not None:
                continue
            priority = as_int(upstream.get("priority", 100), "upstream priority")
            base_rtt = as_int(upstream.get("base_rtt_ms", 100), "upstream base_rtt_ms")
            self.conn.execute(
                "INSERT INTO upstream_state("
                "upstream_id, priority, base_rtt_ms, healthy, consecutive_failures, "
                "consecutive_successes, rtt_samples_json, ewma_rtt_ms, last_sample_at, "
                "removed_at, recovered_at, removal_count, recovery_count"
                ") VALUES(?, ?, ?, 1, 0, 0, '[]', ?, NULL, NULL, NULL, 0, 0)",
                (upstream_id, priority, base_rtt, base_rtt),
            )

    def _is_processed(self, key):
        row = self.conn.execute(
            "SELECT 1 FROM processed_events WHERE event_key=?", (key,)
        ).fetchone()
        return row is not None

    def _mark_processed(self, key, event_type, logical_time):
        self.conn.execute(
            "INSERT INTO processed_events(event_key, event_type, logical_time, processed_order) "
            "VALUES(?, ?, ?, ?)",
            (key, event_type, logical_time, self.processed_order),
        )
        self.processed_order += 1

    def run(self):
        for event_type, item, order in self.events:
            logical_time = order[0]
            if self.query_limit is not None and self.new_query_count >= self.query_limit:
                break
            if event_type == "soa":
                key = event_key("soa", item)
                if not self._is_processed(key):
                    self._apply_soa(item, logical_time, key)
                    self._mark_processed(key, "soa", logical_time)
            elif event_type == "health":
                key = event_key("health", item)
                if not self._is_processed(key):
                    self._apply_health_sample(item, logical_time)
                    self._mark_processed(key, "health", logical_time)
            else:
                query_id = str(item.get("id", item.get("query_id", "")))
                if not query_id:
                    raise KernelError("query id is required")
                if self.conn.execute(
                    "SELECT 1 FROM query_outcomes WHERE query_id=?", (query_id,)
                ).fetchone() is not None:
                    continue
                self._apply_query(item, logical_time, order[2])
                self._mark_processed("query:" + query_id, "query", logical_time)
                self.new_query_count += 1
        _meta_set(self.conn, "last_logical_time", str(self._last_logical_time()))

    def _last_logical_time(self):
        row = self.conn.execute(
            "SELECT COALESCE(MAX(logical_time), 0) FROM processed_events"
        ).fetchone()
        return int(row[0])

    def _apply_soa(self, item, logical_time, key):
        zone = normalize_qname(item.get("zone"))
        serial = as_int(item.get("serial", 0), "soa serial")
        minimum = as_int(item.get("minimum"), "soa minimum")
        authority_ttl = as_int(item.get("authority_ttl", item.get("ttl")), "soa authority_ttl")
        previous = self.soa_state.get(zone)
        if previous is None:
            change_type = "initial"
        elif (
            previous["minimum"] != minimum
            or previous["authority_ttl"] != authority_ttl
        ):
            change_type = "ttl_changed"
        elif previous["serial"] != serial:
            change_type = "serial_only"
        else:
            change_type = "unchanged"
        self.soa_state[zone] = {
            "event_id": str(item.get("id", key)),
            "t": logical_time,
            "serial": serial,
            "minimum": minimum,
            "authority_ttl": authority_ttl,
        }
        self.conn.execute(
            "INSERT INTO soa_state(zone, event_id, logical_time, serial, minimum, authority_ttl) "
            "VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(zone) DO UPDATE SET "
            "event_id=excluded.event_id, logical_time=excluded.logical_time, "
            "serial=excluded.serial, minimum=excluded.minimum, "
            "authority_ttl=excluded.authority_ttl",
            (zone, str(item.get("id", key)), logical_time, serial, minimum, authority_ttl),
        )
        self.conn.execute(
            "INSERT INTO soa_events("
            "event_id, zone, logical_time, serial, minimum, authority_ttl, change_type"
            ") VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                str(item.get("id", key)),
                zone,
                logical_time,
                serial,
                minimum,
                authority_ttl,
                change_type,
            ),
        )
        entries = self.conn.execute(
            "SELECT * FROM cache_entries "
            "WHERE zone=? AND active=1 AND kind IN ('nxdomain', 'nodata') "
            "ORDER BY id",
            (zone,),
        ).fetchall()
        for entry in entries:
            if (
                entry["soa_minimum"] == minimum
                and entry["soa_authority_ttl"] == authority_ttl
            ):
                continue
            self._reappraise_negative(
                entry,
                logical_time,
                str(item.get("id", key)),
                serial,
                minimum,
                authority_ttl,
            )

    def _reappraise_negative(
        self,
        entry,
        changed_at,
        soa_event_id,
        soa_serial,
        minimum,
        authority_ttl,
    ):
        effective_ttl_s = min(minimum, authority_ttl)
        new_expiry = int(entry["created_at"]) + effective_ttl_s * 1000
        old_expiry = int(entry["expires_at"])
        old_ttl_ms = int(entry["ttl_ms"])
        new_ttl_ms = effective_ttl_s * 1000
        if old_expiry <= changed_at:
            self.conn.execute(
                "UPDATE cache_entries SET active=0, invalidated_at=?, "
                "invalidation_reason='expired' WHERE id=?",
                (old_expiry, entry["id"]),
            )
            return
        changed_fields = []
        if entry["soa_minimum"] != minimum:
            changed_fields.append("minimum")
        if entry["soa_authority_ttl"] != authority_ttl:
            changed_fields.append("authority_ttl")
        field_sources = {
            "minimum": {
                "old": entry["soa_minimum"],
                "new": minimum,
                "source": "soa_records[%s].minimum" % soa_event_id,
            },
            "authority_ttl": {
                "old": entry["soa_authority_ttl"],
                "new": authority_ttl,
                "source": "soa_records[%s].authority_ttl" % soa_event_id,
            },
        }
        if new_expiry <= changed_at:
            decision = "invalidated"
            self.conn.execute(
                "UPDATE cache_entries SET active=0, expires_at=?, ttl_ms=?, "
                "soa_minimum=?, soa_authority_ttl=?, soa_event_id=?, soa_serial=?, "
                "invalidated_at=?, invalidation_reason='soa_changed_invalidated' WHERE id=?",
                (
                    new_expiry,
                    new_ttl_ms,
                    minimum,
                    authority_ttl,
                    soa_event_id,
                    soa_serial,
                    changed_at,
                    entry["id"],
                ),
            )
        else:
            decision = "renewed" if new_expiry >= old_expiry else "shortened"
            self.conn.execute(
                "UPDATE cache_entries SET expires_at=?, ttl_ms=?, soa_minimum=?, "
                "soa_authority_ttl=?, soa_event_id=?, soa_serial=? WHERE id=?",
                (
                    new_expiry,
                    new_ttl_ms,
                    minimum,
                    authority_ttl,
                    soa_event_id,
                    soa_serial,
                    entry["id"],
                ),
            )
        self.conn.execute(
            "INSERT INTO soa_reappraisals("
            "entry_id, qname, qtype, zone, changed_at, soa_event_id, "
            "old_expires_at, new_expires_at, old_ttl_ms, new_ttl_ms, decision, "
            "changed_fields, field_sources_json"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry["id"],
                entry["qname"],
                entry["qtype"],
                entry["zone"],
                changed_at,
                soa_event_id,
                old_expiry,
                new_expiry,
                old_ttl_ms,
                new_ttl_ms,
                decision,
                json.dumps(changed_fields, separators=(",", ":")),
                canonical_json(field_sources),
            ),
        )

    def _apply_health_sample(self, item, logical_time):
        upstream_id = str(item.get("upstream_id", item.get("upstream", "")))
        row = self.conn.execute(
            "SELECT * FROM upstream_state WHERE upstream_id=?", (upstream_id,)
        ).fetchone()
        if row is None:
            base_rtt = as_int(item.get("base_rtt_ms", 100), "base_rtt_ms")
            self.conn.execute(
                "INSERT INTO upstream_state("
                "upstream_id, priority, base_rtt_ms, healthy, consecutive_failures, "
                "consecutive_successes, rtt_samples_json, ewma_rtt_ms, last_sample_at, "
                "removed_at, recovered_at, removal_count, recovery_count"
                ") VALUES(?, 100, ?, 1, 0, 0, '[]', ?, NULL, NULL, NULL, 0, 0)",
                (upstream_id, base_rtt, base_rtt),
            )
            row = self.conn.execute(
                "SELECT * FROM upstream_state WHERE upstream_id=?", (upstream_id,)
            ).fetchone()
        success = item.get("success")
        if success is None:
            success = item.get("rtt_ms") is not None
        success = bool(success)
        samples = json.loads(row["rtt_samples_json"])
        healthy = int(row["healthy"])
        failures = int(row["consecutive_failures"])
        successes = int(row["consecutive_successes"])
        ewma = row["ewma_rtt_ms"]
        health_event_type = None
        health_event_reason = None
        if success:
            rtt = as_int(item.get("rtt_ms"), "health sample rtt_ms")
            rtt = max(0, rtt)
            samples.append(rtt)
            window = max(1, as_int(self.config.get("rtt_window"), "rtt_window"))
            samples = samples[-window:]
            alpha = float(self.config.get("rtt_ewma_alpha"))
            ewma = int(round(alpha * rtt + (1.0 - alpha) * float(ewma)))
            failures = 0
            successes += 1
            recovery_threshold = as_int(
                self.config.get("recovery_threshold"), "recovery_threshold"
            )
            if healthy == 0 and successes >= recovery_threshold:
                healthy = 1
                health_event_type = "recovered"
                health_event_reason = "consecutive_successes>=%d" % recovery_threshold
                self.conn.execute(
                    "UPDATE upstream_state SET recovered_at=?, recovery_count=recovery_count+1 "
                    "WHERE upstream_id=?",
                    (logical_time, upstream_id),
                )
        else:
            failures += 1
            successes = 0
            failure_threshold = as_int(
                self.config.get("failure_threshold"), "failure_threshold"
            )
            if healthy == 1 and failures >= failure_threshold:
                healthy = 0
                health_event_type = "removed"
                health_event_reason = "consecutive_failures>=%d" % failure_threshold
                self.conn.execute(
                    "UPDATE upstream_state SET removed_at=?, removal_count=removal_count+1 "
                    "WHERE upstream_id=?",
                    (logical_time, upstream_id),
                )
        self.conn.execute(
            "UPDATE upstream_state SET healthy=?, consecutive_failures=?, "
            "consecutive_successes=?, rtt_samples_json=?, ewma_rtt_ms=?, last_sample_at=? "
            "WHERE upstream_id=?",
            (
                healthy,
                failures,
                successes,
                json.dumps(samples, separators=(",", ":")),
                ewma,
                logical_time,
                upstream_id,
            ),
        )
        if health_event_type is not None:
            detail = {
                "consecutive_failures": failures,
                "consecutive_successes": successes,
                "rtt_ms": item.get("rtt_ms"),
                "success": success,
            }
            self.conn.execute(
                "INSERT OR IGNORE INTO health_events("
                "event_key, upstream_id, logical_time, event_type, reason, detail_json"
                ") VALUES(?, ?, ?, ?, ?, ?)",
                (
                    event_key("health", item, health_event_type),
                    upstream_id,
                    logical_time,
                    health_event_type,
                    health_event_reason,
                    canonical_json(detail),
                ),
            )

    def _healthy_upstreams(self):
        return self.conn.execute(
            "SELECT * FROM upstream_state WHERE healthy=1 "
            "ORDER BY COALESCE(ewma_rtt_ms, base_rtt_ms), priority, upstream_id"
        ).fetchall()

    def _select_upstream(self):
        row = self._healthy_upstreams()
        if row:
            return row[0]["upstream_id"], "min(ewma_rtt_ms,priority,id)"
        return None, "no_healthy_upstream"

    def _lookup_cache(self, qname, qtype, logical_time):
        exact = self.conn.execute(
            "SELECT * FROM cache_entries WHERE qname=? AND qtype=? AND active=1 "
            "AND expires_at>? ORDER BY id DESC LIMIT 1",
            (qname, qtype, logical_time),
        ).fetchone()
        if exact is not None:
            return exact, "exact"
        fallback = self.conn.execute(
            "SELECT * FROM cache_entries WHERE qname=? AND kind='nxdomain' AND active=1 "
            "AND expires_at>? ORDER BY id DESC LIMIT 1",
            (qname, logical_time),
        ).fetchone()
        if fallback is not None:
            return fallback, "nxdomain_fallback"
        return None, None

    def _miss_reason(self, qname, qtype, logical_time):
        latest = self.conn.execute(
            "SELECT * FROM cache_entries WHERE qname=? "
            "AND (qtype=? OR kind='nxdomain') "
            "ORDER BY id DESC LIMIT 1",
            (qname, qtype),
        ).fetchone()
        if latest is not None and latest["active"] == 1 and latest["expires_at"] <= logical_time:
            self.conn.execute(
                "UPDATE cache_entries SET active=0, invalidated_at=?, "
                "invalidation_reason='expired' WHERE id=?",
                (logical_time, latest["id"]),
            )
            return "expired", latest
        if latest is not None and latest["invalidation_reason"] == "soa_changed_invalidated":
            return "soa_changed_invalidated", latest
        if latest is not None and latest["invalidation_reason"] == "expired":
            return "expired", latest
        return "no_entry", None

    def _apply_query(self, query, logical_time, sequence):
        qname = normalize_qname(query.get("qname", query.get("name")))
        qtype = normalize_qtype(query.get("qtype", query.get("type")))
        source = str(query.get("source", ""))
        query_id = str(query.get("id", query.get("query_id")))
        resolution = _find_resolution(self.sample, query)
        zone = _zone_for(qname, qtype, query, resolution, self.soa_state)
        selected, selection_basis = self._select_upstream()
        previous_row = self.conn.execute(
            "SELECT selected_upstream FROM query_outcomes WHERE qname=? AND forwarded=1 "
            "ORDER BY logical_time DESC, event_seq DESC, rowid DESC LIMIT 1",
            (qname,),
        ).fetchone()
        previous = None if previous_row is None else previous_row[0]
        archive = {
            "query": {
                "raw_qname": query.get("qname", query.get("name")),
                "normalized_qname": qname,
                "qtype": qtype,
                "source": source,
                "zone": zone,
                "logical_time_ms": logical_time,
            },
            "selection": {
                "selected_upstream": selected,
                "previous_upstream_for_qname": previous,
                "basis": selection_basis,
                "health_clock": logical_time,
            },
        }
        hit, hit_basis = self._lookup_cache(qname, qtype, logical_time)
        forwarded = False
        switched = False
        resolution_classification = None
        cache_entry_id = None
        cache_origin = None
        expires_at = None
        ttl_ms = None
        recheck_reason = None
        if hit is not None:
            status = "direct_hit" if hit["kind"] == "positive" else "negative_hit"
            cache_result = hit["kind"]
            cache_entry_id = hit["id"]
            cache_origin = hit["origin_query_id"]
            expires_at = hit["expires_at"]
            ttl_ms = hit["ttl_ms"]
            archive["cache_match"] = {
                "entry_id": hit["id"],
                "origin_query_id": hit["origin_query_id"],
                "kind": hit["kind"],
                "hit_basis": hit_basis,
                "expires_at": hit["expires_at"],
                "ttl_ms": hit["ttl_ms"],
                "ttl_rule": hit["ttl_rule"],
                "source_fields": json.loads(hit["payload_json"]).get("field_sources", {}),
            }
            archive["resolution_used"] = False
        else:
            recheck_reason, stale_entry = self._miss_reason(qname, qtype, logical_time)
            status = "rechecked"
            cache_result = "miss"
            forwarded = selected is not None
            switched = bool(forwarded and previous is not None and previous != selected)
            archive["cache_miss"] = {
                "reason": recheck_reason,
                "stale_entry_id": None if stale_entry is None else stale_entry["id"],
                "logical_time_ms": logical_time,
            }
            if resolution is None:
                status = "unresolved"
                archive["resolution_used"] = False
                archive["unresolved"] = "no resolution record for query"
            else:
                resolution_id = resolution.get("id")
                resolution_classification = classify_resolution(resolution, qtype)
                archive["resolution_used"] = True
                archive["resolution"] = {
                    "id": resolution_id,
                    "rcode": resolution.get("rcode", 0),
                    "answer_count": len(resolution.get("answers", [])),
                    "classification": resolution_classification,
                    "classification_basis": (
                        "rcode=NXDOMAIN"
                        if resolution_classification == "NXDOMAIN"
                        else (
                            "rcode=NOERROR and matching answer present"
                            if resolution_classification == "POSITIVE"
                            else (
                                "rcode=NOERROR and no matching answer"
                                if resolution_classification == "NODATA"
                                else "non-cacheable rcode"
                            )
                        )
                    ),
                }
                if resolution_classification in ("POSITIVE", "NXDOMAIN", "NODATA"):
                    entry_id, cache_origin, expires_at, ttl_ms = self._store_resolution(
                        query,
                        resolution,
                        qname,
                        qtype,
                        zone,
                        source,
                        selected,
                        logical_time,
                        resolution_classification,
                        archive,
                    )
                    cache_entry_id = entry_id
                else:
                    status = "unresolved"
        switched_int = 1 if switched else 0
        rationale = canonical_json(archive)
        self.conn.execute(
            "INSERT INTO query_outcomes("
            "query_id, event_seq, logical_time, qname, qtype, zone, source, arrival_group, "
            "status, cache_result, hit_kind, hit_basis, recheck_reason, selected_upstream, "
            "previous_upstream, upstream_switched, forwarded, resolution_id, "
            "resolution_classification, cache_entry_id, cache_entry_origin_query_id, "
            "expires_at, ttl_ms, rationale_json"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                query_id,
                sequence,
                logical_time,
                qname,
                qtype,
                zone,
                source,
                query.get("arrival_group"),
                status,
                cache_result,
                None if hit is None else hit["kind"],
                hit_basis if hit is not None else None,
                recheck_reason,
                selected,
                previous,
                switched_int,
                int(forwarded),
                None if resolution is None else resolution.get("id"),
                resolution_classification,
                cache_entry_id,
                cache_origin,
                expires_at,
                ttl_ms,
                rationale,
            ),
        )

    def _store_resolution(
        self,
        query,
        resolution,
        qname,
        qtype,
        zone,
        source,
        selected_upstream,
        logical_time,
        classification,
        archive,
    ):
        origin_query_id = str(query.get("id", query.get("query_id")))
        resolution_id = resolution.get("id")
        upstream_id = resolution.get("upstream_id", selected_upstream)
        entry_source = str(resolution.get("source", source))
        payload = {
            "classification_basis": archive.get("resolution", {}).get(
                "classification_basis"
            ),
            "resolution_id": resolution_id,
            "resolution_ttl_s": resolution.get("ttl_s"),
            "answers": resolution.get("answers", []),
        }
        if classification == "POSITIVE":
            ttl_ms, ttl_rule = positive_ttl_ms(resolution, self.config)
            expires_at = logical_time + ttl_ms
            self.conn.execute(
                "INSERT INTO cache_entries("
                "qname, qtype, kind, zone, source, upstream_id, origin_query_id, "
                "resolution_id, created_at, expires_at, ttl_ms, ttl_rule, active, "
                "payload_json"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    qname,
                    qtype,
                    "positive",
                    zone,
                    entry_source,
                    upstream_id,
                    origin_query_id,
                    resolution_id,
                    logical_time,
                    expires_at,
                    ttl_ms,
                    ttl_rule,
                    canonical_json(payload),
                ),
            )
            entry_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            payload["expires_at"] = expires_at
            payload["ttl_ms"] = ttl_ms
            payload["field_sources"] = {"ttl": ttl_rule, "positive": True}
            self.conn.execute(
                "UPDATE cache_entries SET payload_json=? WHERE id=?",
                (canonical_json(payload), entry_id),
            )
            archive["archive"] = {
                "kind": "positive",
                "cache_key": [qname, qtype],
                "zone": zone,
                "source": entry_source,
                "upstream_id": upstream_id,
                "created_at": logical_time,
                "expires_at": expires_at,
                "ttl_ms": ttl_ms,
                "ttl_rule": ttl_rule,
            }
        else:
            soa = self.soa_state.get(zone)
            if soa is None:
                raise KernelError("negative response for %s has no SOA record" % qname)
            ttl_s, minimum, authority_ttl, field_sources = effective_negative_ttl_s(soa)
            ttl_ms = ttl_s * 1000
            expires_at = logical_time + ttl_ms
            payload["field_sources"] = {
                "minimum": {
                    "value": minimum,
                    "source": "soa_records[%s].minimum" % soa["event_id"],
                },
                "authority_ttl": {
                    "value": authority_ttl,
                    "source": "soa_records[%s].authority_ttl" % soa["event_id"],
                },
                "effective_ttl": {
                    "value_s": ttl_s,
                    "rule": "min(minimum, authority_ttl)",
                    "selected_fields": field_sources,
                },
            }
            payload["expires_at"] = expires_at
            payload["ttl_ms"] = ttl_ms
            self.conn.execute(
                "INSERT INTO cache_entries("
                "qname, qtype, kind, zone, source, upstream_id, origin_query_id, "
                "resolution_id, created_at, expires_at, ttl_ms, ttl_rule, "
                "soa_event_id, soa_serial, soa_minimum, soa_authority_ttl, active, "
                "payload_json"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    qname,
                    qtype,
                    classification.lower() if classification == "NXDOMAIN" else "nodata",
                    zone,
                    entry_source,
                    upstream_id,
                    origin_query_id,
                    resolution_id,
                    logical_time,
                    expires_at,
                    ttl_ms,
                    "min(soa.minimum, soa.authority_ttl)",
                    soa["event_id"],
                    soa["serial"],
                    minimum,
                    authority_ttl,
                    canonical_json(payload),
                ),
            )
            entry_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            archive["archive"] = {
                "kind": classification,
                "cache_key": [qname, qtype],
                "zone": zone,
                "source": entry_source,
                "upstream_id": upstream_id,
                "created_at": logical_time,
                "expires_at": expires_at,
                "ttl_ms": ttl_ms,
                "ttl_rule": "min(soa.minimum, soa.authority_ttl)",
                "soa_event_id": soa["event_id"],
                "soa_serial": soa["serial"],
                "soa_minimum": minimum,
                "soa_authority_ttl": authority_ttl,
                "field_sources": payload["field_sources"],
            }
        return entry_id, origin_query_id, expires_at, ttl_ms


def _cache_entry_dict(row):
    result = dict(row)
    result["active"] = bool(result["active"])
    result["payload"] = json.loads(result.pop("payload_json"))
    return result


def _query_outcome_dict(row):
    result = dict(row)
    result["upstream_switched"] = bool(result["upstream_switched"])
    result["forwarded"] = bool(result["forwarded"])
    result["rationale"] = json.loads(result.pop("rationale_json"))
    result.pop("event_seq", None)
    return result


def build_report(conn, dataset_id):
    entries = [
        _cache_entry_dict(row)
        for row in conn.execute("SELECT * FROM cache_entries ORDER BY id").fetchall()
    ]
    reappraisals = _fetch_all_dicts(
        conn, "SELECT * FROM soa_reappraisals ORDER BY id"
    )
    soa_events = _fetch_all_dicts(conn, "SELECT * FROM soa_events ORDER BY id")
    for item in reappraisals:
        item["changed_fields"] = json.loads(item["changed_fields"])
        item["field_sources"] = json.loads(item.pop("field_sources_json"))
    health_events = _fetch_all_dicts(conn, "SELECT * FROM health_events ORDER BY id")
    for item in health_events:
        item["detail"] = json.loads(item.pop("detail_json"))
    upstreams = _fetch_all_dicts(conn, "SELECT * FROM upstream_state ORDER BY upstream_id")
    for item in upstreams:
        item["healthy"] = bool(item["healthy"])
        item["rtt_samples_ms"] = json.loads(item.pop("rtt_samples_json"))
    queries = [
        _query_outcome_dict(row)
        for row in conn.execute(
            "SELECT * FROM query_outcomes ORDER BY logical_time, event_seq, rowid"
        ).fetchall()
    ]
    per_qname = {}
    for query in queries:
        aggregate = per_qname.setdefault(
            query["qname"],
            {
                "query_count": 0,
                "direct_hits": 0,
                "negative_cache_hits": 0,
                "nxdomain_hits": 0,
                "nodata_hits": 0,
                "nxdomain_fallback_hits": 0,
                "rechecks": 0,
                "recheck_no_entry": 0,
                "recheck_expired": 0,
                "recheck_soa_changed_invalidated": 0,
                "unresolved": 0,
                "upstream_switches": 0,
                "upstreams_used": [],
            },
        )
        aggregate["query_count"] += 1
        if query["status"] == "direct_hit":
            aggregate["direct_hits"] += 1
        if query["status"] == "negative_hit":
            aggregate["negative_cache_hits"] += 1
            if query["hit_kind"] == "nxdomain":
                aggregate["nxdomain_hits"] += 1
            if query["hit_kind"] == "nodata":
                aggregate["nodata_hits"] += 1
            if query["hit_basis"] == "nxdomain_fallback":
                aggregate["nxdomain_fallback_hits"] += 1
        if query["status"] in ("rechecked", "unresolved"):
            aggregate["rechecks"] += 1
            if query["recheck_reason"] == "no_entry":
                aggregate["recheck_no_entry"] += 1
            elif query["recheck_reason"] == "expired":
                aggregate["recheck_expired"] += 1
            elif query["recheck_reason"] == "soa_changed_invalidated":
                aggregate["recheck_soa_changed_invalidated"] += 1
        if query["status"] == "unresolved":
            aggregate["unresolved"] += 1
        if query["upstream_switched"]:
            aggregate["upstream_switches"] += 1
        if query["forwarded"] and query["selected_upstream"] not in aggregate["upstreams_used"]:
            aggregate["upstreams_used"].append(query["selected_upstream"])
    totals = {
        "queries": len(queries),
        "direct_hits": sum(1 for item in queries if item["status"] == "direct_hit"),
        "negative_cache_hits": sum(
            1 for item in queries if item["status"] == "negative_hit"
        ),
        "nxdomain_hits": sum(
            1
            for item in queries
            if item["status"] == "negative_hit" and item["hit_kind"] == "nxdomain"
        ),
        "nodata_hits": sum(
            1
            for item in queries
            if item["status"] == "negative_hit" and item["hit_kind"] == "nodata"
        ),
        "nxdomain_fallback_hits": sum(
            1 for item in queries if item["hit_basis"] == "nxdomain_fallback"
        ),
        "rechecks": sum(
            1 for item in queries if item["status"] in ("rechecked", "unresolved")
        ),
        "recheck_no_entry": sum(
            1 for item in queries if item["recheck_reason"] == "no_entry"
        ),
        "recheck_expired": sum(
            1 for item in queries if item["recheck_reason"] == "expired"
        ),
        "recheck_soa_changed_invalidated": sum(
            1
            for item in queries
            if item["recheck_reason"] == "soa_changed_invalidated"
        ),
        "unresolved": sum(1 for item in queries if item["status"] == "unresolved"),
        "forwarded_queries": sum(1 for item in queries if item["forwarded"]),
        "upstream_switches": sum(
            1 for item in queries if item["upstream_switched"]
        ),
        "soa_reappraisals": len(reappraisals),
        "soa_invalidations": sum(
            1 for item in reappraisals if item["decision"] == "invalidated"
        ),
        "upstream_removals": sum(
            1 for item in health_events if item["event_type"] == "removed"
        ),
        "upstream_recoveries": sum(
            1 for item in health_events if item["event_type"] == "recovered"
        ),
    }
    return {
        "schema": "dns-kernel-report-v1",
        "dataset_id": dataset_id,
        "state_digest": _meta_get(conn, "state_digest"),
        "query_limit_reached": None,
        "queries": queries,
        "soa_events": soa_events,
        "cache_entries": entries,
        "soa_reappraisals": reappraisals,
        "upstream_states": upstreams,
        "health_events": health_events,
        "per_query_name": per_qname,
        "totals": totals,
    }


def run_sample(sample, db_path, query_limit=None, fresh=False, expected_digest=None):
    conn = _open(db_path)
    try:
        if fresh or not _table_exists(conn, "meta"):
            initialize_database(conn, drop=fresh)
        else:
            verify_database(conn, expected_digest)
        config = merge_config(sample.get("config", {}))
        digest = sample_digest(sample)
        declared_digest = (sample.get("meta") or {}).get("sample_digest")
        if declared_digest is not None and declared_digest != digest:
            raise SnapshotError(
                "sample digest mismatch: declared=%s computed=%s"
                % (declared_digest, digest)
            )
        stored_dataset = _meta_get(conn, "dataset_id")
        if stored_dataset is not None and stored_dataset != digest:
            raise SnapshotError(
                "database belongs to dataset %s, input digest is %s"
                % (stored_dataset, digest)
            )
        stored_config = _meta_get(conn, "config_json")
        if stored_config is not None and stored_config != canonical_json(config):
            raise SnapshotError("database config differs from input config")
        _meta_set(conn, "schema_version", SCHEMA_VERSION)
        _meta_set(conn, "dataset_id", digest)
        _meta_set(conn, "config_json", canonical_json(config))
        kernel = DNSCacheKernel(conn, sample, config, digest, query_limit=query_limit)
        kernel.run()
        digest_value = compute_state_digest(conn)
        _meta_set(conn, "state_digest", digest_value)
        conn.commit()
        report = build_report(conn, digest)
        report["query_limit_reached"] = (
            query_limit is not None and kernel.new_query_count >= query_limit
        )
        return report
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def status_database(db_path):
    conn = _open(db_path)
    try:
        if not _table_exists(conn, "meta"):
            return {"exists": True, "initialized": False}
        verify = verify_database(conn)
        report = build_report(conn, _meta_get(conn, "dataset_id"))
        return {
            "exists": True,
            "initialized": True,
            "sealed": verify["sealed"],
            "state_digest": _meta_get(conn, "state_digest"),
            "dataset_id": _meta_get(conn, "dataset_id"),
            "last_logical_time": as_int(
                _meta_get(conn, "last_logical_time", "0"), "last_logical_time"
            ),
            "totals": report["totals"],
        }
    finally:
        conn.close()

