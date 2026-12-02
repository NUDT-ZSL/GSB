"""HTTP caching rules (RFC 9111 subset) used by both proxy and simulator."""

from .headers import get_header, parse_cache_control

# Status codes that are cacheable by default when freshness metadata exists.
CACHEABLE_STATUSES = {200, 203, 204, 206, 300, 301, 304, 404, 405, 410, 501}


def header_facts(status, headers):
    """Extract the exact header facts a decision is based on."""
    return {
        "status": status,
        "cache_control_raw": get_header(headers, "cache-control"),
        "expires_raw": get_header(headers, "expires"),
        "etag_raw": get_header(headers, "etag"),
        "last_modified_raw": get_header(headers, "last-modified"),
        "vary_raw": get_header(headers, "vary"),
        "age_raw": get_header(headers, "age"),
    }


def vary_headers(headers):
    """Ordered Vary field-name list; '*' is handled separately."""
    raw = get_header(headers, "vary")
    if raw is None:
        return []
    names = [part.strip().lower() for part in raw.split(",") if part.strip()]
    return names


def vary_is_wildcard(headers):
    return "*" in vary_headers(headers)


def evaluate_response(status, headers, clock, request_cache_control=None):
    """Decide store-time cacheability and freshness lifetime.

    Returns the initial decision (cacheable / non-cacheable /
    revalidation-required), header facts and computed lifetime in seconds.
    """
    facts = header_facts(status, headers)
    cc = parse_cache_control(facts["cache_control_raw"])
    request_cc = parse_cache_control(request_cache_control)

    if request_cc.get("no-store") or cc.get("no-store") or "private" in cc:
        return {
            "initial_decision": "non-cacheable",
            "reason": "no-store/private directive",
            "facts": facts,
            "freshness_lifetime": None,
            "must_revalidate": False,
        }

    if vary_is_wildcard(headers):
        return {
            "initial_decision": "non-cacheable",
            "reason": "Vary: * prevents keying",
            "facts": facts,
            "freshness_lifetime": None,
            "must_revalidate": False,
        }

    if status not in CACHEABLE_STATUSES:
        return {
            "initial_decision": "non-cacheable",
            "reason": "status %s is not cacheable" % status,
            "facts": facts,
            "freshness_lifetime": None,
            "must_revalidate": False,
        }

    lifetime = freshness_lifetime(headers, clock)
    no_cache = "no-cache" in cc
    must_revalidate = "must-revalidate" in cc

    if no_cache or lifetime == 0:
        if no_cache:
            reason = "Cache-Control: no-cache requires validation"
        else:
            reason = "zero freshness lifetime (explicit or invalid Expires)"
        # Stored but never reusable without revalidation.
        return {
            "initial_decision": "revalidation-required",
            "reason": reason,
            "facts": facts,
            "freshness_lifetime": 0 if lifetime is None else max(lifetime, 0),
            "must_revalidate": True,
        }

    if lifetime is None:
        return {
            "initial_decision": "non-cacheable",
            "reason": "no explicit freshness metadata and no heuristic",
            "facts": facts,
            "freshness_lifetime": None,
            "must_revalidate": False,
        }

    return {
        "initial_decision": "cacheable",
        "reason": "explicit freshness metadata",
        "facts": facts,
        "freshness_lifetime": max(lifetime, 0),
        "must_revalidate": must_revalidate,
    }


def freshness_lifetime(headers, clock):
    """s-maxage -> max-age -> Expires-Date, RFC 9111 4.2.1/4.2.2."""
    cc = parse_cache_control(get_header(headers, "cache-control"))
    if isinstance(cc.get("s-maxage"), int):
        return cc["s-maxage"]
    if isinstance(cc.get("max-age"), int):
        return cc["max-age"]

    expires_raw = get_header(headers, "expires")
    if expires_raw is not None:
        parsed = clock.parse_http_date(expires_raw)
        if parsed is None:
            # An invalid Expires means "already expired" rather than "no info".
            return 0
        date_raw = get_header(headers, "date")
    else:
        return None

    if date_raw is not None:
        date_value = clock.parse_http_date(date_raw)
    else:
        date_value = clock.now()
    return parsed - date_value


def current_age(entry, clock):
    """Apparent/updated age simplified to (now - stored_at) plus Age header."""
    stored_age = getattr(entry, "age_at_store", 0)
    resident = clock.now() - entry.stored_at
    return max(0, stored_age + resident)


def entry_use_decision(entry, clock):
    """Lookup-time decision for an existing cache entry."""
    age = current_age(entry, clock)
    lifetime = entry.freshness_lifetime
    if entry.force_revalidate or age >= lifetime:
        return "revalidation-required", age
    return "fresh", age


def request_forces_reload(request_headers):
    cc = parse_cache_control(get_header(request_headers, "cache-control"))
    return cc.get("no-cache") is True or cc.get("no-store") is True
