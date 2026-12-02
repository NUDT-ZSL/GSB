"""Protocol-independent proxy decision engine.

The HTTP handler and the offline simulator both drive ProxyEngine, so the
recorded decisions come from one code path and one rule implementation.
"""

from .headers import (
    CONDITIONAL_HEADERS,
    ENTITY_FRAMING_HEADERS,
    HOP_BY_HOP,
    digest_body,
    get_header,
    remove_headers,
    short_digest,
    snapshot_headers,
)
from .rules import (
    current_age,
    entry_use_decision,
    evaluate_response,
    freshness_lifetime,
    header_facts,
    request_forces_reload,
    vary_headers,
)
from .storage import CacheEntry, CacheStore, build_cache_key


def sanitize_request_headers(request_headers):
    banned = set(HOP_BY_HOP) | set(CONDITIONAL_HEADERS) | ENTITY_FRAMING_HEADERS
    return remove_headers(request_headers, banned)


class ProxyEngine:
    def __init__(self, origin, clock, capacity_bytes):
        self.origin = origin
        self.clock = clock
        self.store = CacheStore(capacity_bytes)
        self.records = []

    def handle(self, step_info, method, uri, request_headers, request_body=b""):
        self.clock.advance(step_info.get("offset_seconds", 0))
        now = self.clock.now()
        raw_request_headers = snapshot_headers(request_headers)
        record = {
            "step": step_info["step"],
            "method": method,
            "uri": uri,
            "request_headers_raw": raw_request_headers,
            "request_body_digest": digest_body(request_body)
            if request_body
            else None,
            "request_body_length": len(request_body),
            "cache_key": None,
            "cache_key_digest": None,
            "hit_class": None,
            "initial_decision": None,
            "initial_reason": None,
            "header_facts": None,
            "age_seconds": None,
            "freshness_lifetime": None,
            "upstream_request_headers_raw": None,
            "upstream_status": None,
            "upstream_headers_raw": None,
            "upstream_body_digest": None,
            "upstream_body_length": None,
            "validation": None,
            "final_status": None,
            "response_headers_raw": None,
            "response_body_digest": None,
            "response_body_length": None,
            "evictions": [],
            "invalidation": None,
            "saved_bytes": 0,
        }

        if method == "PUT":
            return self._handle_put(
                step_info, uri, request_headers, request_body, record, now
            )
        return self._handle_get(
            step_info, uri, request_headers, record, now
        )

    def _handle_get(self, step_info, uri, request_headers, record, now):
        force_reload = request_forces_reload(request_headers)
        entry = None if force_reload else self.store.find_entry(
            uri, request_headers
        )

        if entry is None:
            record["initial_decision"] = "revalidation-required"
            record["initial_reason"] = (
                "client no-cache/no-store" if force_reload
                else "no matching cache entry (MISS)"
            )
            return self._fetch_and_store(
                step_info, uri, request_headers, record, now,
                hit_class="BYPASS" if force_reload else "MISS",
            )

        record["cache_key"] = entry.cache_key
        record["cache_key_digest"] = short_digest(entry.cache_key)
        use, age = entry_use_decision(entry, self.clock)
        record["age_seconds"] = age
        record["freshness_lifetime"] = entry.freshness_lifetime

        if use == "fresh":
            return self._serve_hit(entry, record, now)

        record["initial_decision"] = "revalidation-required"
        record["initial_reason"] = (
            "stale or no-cache entry; conditional revalidation"
        )
        return self._revalidate(
            step_info, uri, request_headers, entry, record, now
        )

    def _serve_hit(self, entry, record, now):
        self.store.touch(entry, now)
        response_headers = snapshot_headers(entry.headers) + [
            ("Age", str(current_age(entry, self.clock))),
            ("X-Cache", "HIT"),
        ]
        record["hit_class"] = "HIT"
        record["initial_decision"] = "fresh-hit"
        record["initial_reason"] = "age below freshness lifetime"
        record["header_facts"] = {
            "etag": get_header(entry.headers, "etag"),
            "last_modified": get_header(entry.headers, "last-modified"),
            "vary": get_header(entry.headers, "vary"),
        }
        record["final_status"] = entry.status
        record["response_headers_raw"] = response_headers
        record["response_body_digest"] = entry.body_digest
        record["response_body_length"] = len(entry.body)
        record["saved_bytes"] = len(entry.body)
        self.records.append(record)
        return {
            "status": entry.status,
            "headers": response_headers,
            "body": entry.body,
            "record": record,
        }

    def _revalidate(self, step_info, uri, request_headers, entry, record, now):
        upstream_headers = sanitize_request_headers(request_headers)
        etag = get_header(entry.headers, "etag")
        last_modified = get_header(entry.headers, "last-modified")
        mechanism = None
        if etag is not None:
            upstream_headers.append(("If-None-Match", etag))
            mechanism = "If-None-Match"
        elif last_modified is not None:
            upstream_headers.append(("If-Modified-Since", last_modified))
            mechanism = "If-Modified-Since"
        record["upstream_request_headers_raw"] = snapshot_headers(
            upstream_headers
        )

        origin_response = self.origin.handle(
            step_info, "GET", uri, upstream_headers
        )
        record["upstream_status"] = origin_response["status"]
        record["upstream_headers_raw"] = snapshot_headers(
            origin_response["headers"]
        )
        record["upstream_body_digest"] = digest_body(origin_response["body"])
        record["upstream_body_length"] = len(origin_response["body"])
        record["validation"] = {
            "mechanism": mechanism,
            "result_status": origin_response["status"],
            "if_none_match": get_header(upstream_headers, "if-none-match"),
            "if_modified_since": get_header(
                upstream_headers, "if-modified-since"
            ),
        }

        if origin_response["status"] == 304:
            return self._apply_not_modified(
                entry, origin_response, record, now
            )
        if origin_response["status"] == 200:
            record["hit_class"] = "REVALIDATE_MISS"
            record["initial_decision"] = "revalidation-required"
            record["initial_reason"] = (
                "conditional revalidation returned a new representation"
            )
            return self._store_origin_response(
                uri, request_headers, origin_response, record, now
            )
        return self._passthrough(origin_response, record)

    def _apply_not_modified(self, entry, origin_response, record, now):
        # RFC 9111: 304 metadata updates the stored entry, body is retained.
        merged = self._merge_304_headers(entry, origin_response["headers"])
        lifetime = freshness_lifetime(merged, self.clock)
        entry.headers = merged
        entry.stored_at = now
        entry.age_at_store = 0
        if lifetime is not None:
            entry.freshness_lifetime = max(lifetime, 0)
        self.store.touch(entry, now)

        response_headers = snapshot_headers(merged) + [
            ("Age", "0"),
            ("X-Cache", "REVALIDATE_HIT"),
        ]
        record["hit_class"] = "REVALIDATE_HIT"
        record["initial_decision"] = "revalidation-required"
        record["header_facts"] = header_facts(
            entry.status, merged
        )
        record["final_status"] = 200
        record["response_headers_raw"] = response_headers
        record["response_body_digest"] = entry.body_digest
        record["response_body_length"] = len(entry.body)
        record["freshness_lifetime"] = entry.freshness_lifetime
        record["saved_bytes"] = len(entry.body)
        self.records.append(record)
        return {
            "status": 200,
            "headers": response_headers,
            "body": entry.body,
            "record": record,
        }

    @staticmethod
    def _merge_304_headers(entry, upstream_headers):
        upstream_names = {name.lower() for name, _ in upstream_headers}
        merged = [
            (name, value)
            for name, value in entry.headers
            if name.lower() not in upstream_names
            and name.lower() != "content-length"
        ]
        for name, value in upstream_headers:
            if name.lower() == "content-length":
                continue
            merged.append((name, value))
        merged.append(("Content-Length", str(len(entry.body))))
        return merged

    def _fetch_and_store(self, step_info, uri, request_headers, record,
                         now, hit_class):
        upstream_headers = sanitize_request_headers(request_headers)
        record["upstream_request_headers_raw"] = snapshot_headers(
            upstream_headers
        )
        origin_response = self.origin.handle(
            step_info, "GET", uri, upstream_headers
        )
        record["upstream_status"] = origin_response["status"]
        record["upstream_headers_raw"] = snapshot_headers(
            origin_response["headers"]
        )
        record["upstream_body_digest"] = digest_body(origin_response["body"])
        record["upstream_body_length"] = len(origin_response["body"])
        record["hit_class"] = hit_class
        return self._store_origin_response(
            uri, request_headers, origin_response, record, now
        )

    def _store_origin_response(self, uri, request_headers, origin_response,
                               record, now):
        status = origin_response["status"]
        headers = origin_response["headers"]
        evaluation = evaluate_response(status, headers, self.clock)
        record["initial_decision"] = evaluation["initial_decision"]
        record["initial_reason"] = evaluation["reason"]
        record["header_facts"] = evaluation["facts"]
        record["freshness_lifetime"] = evaluation["freshness_lifetime"]

        if evaluation["initial_decision"] == "non-cacheable":
            record["hit_class"] = (
                "BYPASS" if record["hit_class"] == "BYPASS" else "MISS"
            )
            return self._passthrough(origin_response, record)

        vary_names = vary_headers(headers)
        cache_key = build_cache_key(uri, vary_names, request_headers)
        record["cache_key"] = cache_key
        record["cache_key_digest"] = short_digest(cache_key)

        age_header = get_header(headers, "age")
        age_at_store = int(age_header) if age_header and age_header.isdigit() else 0
        stored_headers = remove_headers(headers, HOP_BY_HOP)
        entry = CacheEntry(
            cache_key=cache_key,
            uri=uri,
            status=status,
            headers=stored_headers,
            body=origin_response["body"],
            stored_at=now,
            freshness_lifetime=evaluation["freshness_lifetime"] or 0,
            vary_names=vary_names,
            force_revalidate=(
                evaluation["initial_decision"] == "revalidation-required"
            ),
            age_at_store=age_at_store,
        )
        record["evictions"] = self.store.put(entry, now)
        return self._passthrough(origin_response, record)

    def _passthrough(self, origin_response, record):
        response_headers = snapshot_headers(origin_response["headers"]) + [
            ("X-Cache", "MISS"),
        ]
        record["final_status"] = origin_response["status"]
        record["response_headers_raw"] = response_headers
        record["response_body_digest"] = digest_body(origin_response["body"])
        record["response_body_length"] = len(origin_response["body"])
        self.records.append(record)
        return {
            "status": origin_response["status"],
            "headers": response_headers,
            "body": origin_response["body"],
            "record": record,
        }

    def _handle_put(self, step_info, uri, request_headers, request_body,
                    record, now):
        upstream_headers = sanitize_request_headers(request_headers)
        record["upstream_request_headers_raw"] = snapshot_headers(
            upstream_headers
        )
        origin_response = self.origin.handle(
            step_info, "PUT", uri, upstream_headers, request_body
        )
        record["upstream_status"] = origin_response["status"]
        record["upstream_headers_raw"] = snapshot_headers(
            origin_response["headers"]
        )
        record["upstream_body_digest"] = digest_body(origin_response["body"])
        record["upstream_body_length"] = len(origin_response["body"])
        record["invalidation"] = self.store.invalidate_uri(uri)
        record["hit_class"] = "UPLOAD_INVALIDATE"
        record["initial_decision"] = "non-cacheable"
        record["initial_reason"] = "unsafe method; variants invalidated"
        return self._passthrough(origin_response, record)

    def statistics(self):
        total = len(self.records)
        hits = sum(1 for item in self.records if item["hit_class"] == "HIT")
        revalidate_hits = sum(
            1 for item in self.records if item["hit_class"] == "REVALIDATE_HIT"
        )
        saved = sum(item["saved_bytes"] for item in self.records)
        upstream = sum(
            item["upstream_body_length"] or 0
            for item in self.records
            if item["method"] == "GET"
        )
        return {
            "total_requests": total,
            "cache_hits": hits,
            "revalidate_hits": revalidate_hits,
            "hit_rate": round((hits + revalidate_hits) / total, 6)
            if total
            else 0,
            "saved_bytes": saved,
            "upstream_get_bytes": upstream,
            "eviction_count": len(self.store.eviction_log),
        }
