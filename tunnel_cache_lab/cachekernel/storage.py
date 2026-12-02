"""Bounded cache storage keyed by URI plus the Vary-selected request headers."""

from .headers import digest_body, get_header, short_digest


def vary_selection(vary_names, request_headers):
    """Return the ((field, value), ...) selection for a request.

    A Vary-declared header absent from the request is recorded as the empty
    string, so a missing header can never borrow another variant's entry.
    """
    selection = []
    for name in vary_names:
        value = get_header(request_headers, name)
        selection.append((name, "" if value is None else value))
    return tuple(selection)


def build_cache_key(uri, vary_names, request_headers):
    selection = vary_selection(vary_names, request_headers)
    if not selection:
        return uri
    rendered = ";".join("%s=%s" % pair for pair in selection)
    return "%s|vary{%s}" % (uri, rendered)


class CacheEntry:
    def __init__(
        self,
        cache_key,
        uri,
        status,
        headers,
        body,
        stored_at,
        freshness_lifetime,
        vary_names,
        force_revalidate=False,
        age_at_store=0,
    ):
        self.cache_key = cache_key
        self.uri = uri
        self.status = status
        # Ordered list of (name, value), hop-by-hop headers already removed.
        self.headers = headers
        self.body = body
        self.stored_at = stored_at
        self.freshness_lifetime = freshness_lifetime
        self.vary_names = list(vary_names)
        self.force_revalidate = force_revalidate
        self.age_at_store = age_at_store
        self.last_used = stored_at
        self.sequence = 0

    @property
    def body_digest(self):
        return digest_body(self.body)

    def entry_bytes(self):
        header_bytes = sum(
            len(name.encode("utf-8")) + len(value.encode("utf-8"))
            for name, value in self.headers
        )
        key_bytes = len(self.cache_key.encode("utf-8"))
        return key_bytes + header_bytes + len(self.body)

    def metadata(self):
        return {
            "cache_key": self.cache_key,
            "cache_key_digest": short_digest(self.cache_key),
            "uri": self.uri,
            "status": self.status,
            "stored_at": self.stored_at,
            "freshness_lifetime": self.freshness_lifetime,
            "vary_names": self.vary_names,
            "force_revalidate": self.force_revalidate,
            "last_used": self.last_used,
            "sequence": self.sequence,
            "body_digest": self.body_digest,
            "body_length": len(self.body),
            "entry_bytes": self.entry_bytes(),
            "etag": get_header(self.headers, "etag"),
            "last_modified": get_header(self.headers, "last-modified"),
        }


class CacheStore:
    def __init__(self, capacity_bytes):
        self.capacity_bytes = int(capacity_bytes)
        self.used_bytes = 0
        self._entries = {}
        self._counter = 0
        self.eviction_log = []

    def get(self, cache_key):
        entry = self._entries.get(cache_key)
        if entry is not None:
            entry.last_used = entry.last_used
        return entry

    def find_entry(self, uri, request_headers):
        """Locate the variant whose Vary selection matches this request."""
        for entry in self._entries.values():
            if entry.uri != uri:
                continue
            candidate_key = build_cache_key(
                uri, entry.vary_names, request_headers
            )
            if candidate_key == entry.cache_key:
                return entry
        return None

    def uri_entries(self, uri):
        return [
            entry for entry in self._entries.values() if entry.uri == uri
        ]

    def touch(self, entry, now):
        entry.last_used = now
        self._counter += 1
        entry.sequence = self._counter

    def put(self, entry, now):
        """Insert or whole-entry replace, evicting LRU entries to fit."""
        if entry.cache_key in self._entries:
            old = self._entries[entry.cache_key]
            self.used_bytes -= old.entry_bytes()
            del self._entries[entry.cache_key]

        self.touch(entry, now)
        evictions = self._enforce_capacity(entry)
        self._entries[entry.cache_key] = entry
        self.used_bytes += entry.entry_bytes()
        return evictions

    def _enforce_capacity(self, incoming):
        evictions = []
        # Entries larger than the configured capacity are still admitted once,
        # but every smaller LRU entry is evicted first; this mirrors a bounded
        # store and keeps eviction evidence explicit.
        while (
            self._entries
            and self.used_bytes + incoming.entry_bytes() > self.capacity_bytes
            and incoming.cache_key not in self._entries
        ):
            candidates = sorted(
                self._entries.values(),
                key=lambda item: (item.last_used, item.sequence),
            )
            candidate_order = [
                {
                    "cache_key_digest": short_digest(item.cache_key),
                    "last_used": item.last_used,
                    "sequence": item.sequence,
                    "entry_bytes": item.entry_bytes(),
                }
                for item in candidates
            ]
            victim = candidates[0]
            self.used_bytes -= victim.entry_bytes()
            del self._entries[victim.cache_key]
            record = {
                "evicted_cache_key": victim.cache_key,
                "evicted_cache_key_digest": short_digest(victim.cache_key),
                "candidate_order": candidate_order,
                "bytes_freed": victim.entry_bytes(),
                "used_bytes_after": self.used_bytes,
                "capacity_bytes": self.capacity_bytes,
                "body_digest": victim.body_digest,
            }
            self.eviction_log.append(record)
            evictions.append(record)
        return evictions

    def invalidate_uri(self, uri):
        """Drop every Vary variant of a URI (used after uploads)."""
        victims = [
            key for key, entry in self._entries.items() if entry.uri == uri
        ]
        records = []
        for key in victims:
            entry = self._entries.pop(key)
            self.used_bytes -= entry.entry_bytes()
            records.append(
                {
                    "invalidated_cache_key": key,
                    "cache_key_digest": short_digest(key),
                    "body_digest": entry.body_digest,
                    "used_bytes_after": self.used_bytes,
                }
            )
        return records

    def snapshot(self):
        return {
            "capacity_bytes": self.capacity_bytes,
            "used_bytes": self.used_bytes,
            "entries": [entry.metadata() for entry in self._entries.values()],
            "eviction_count": len(self.eviction_log),
        }
