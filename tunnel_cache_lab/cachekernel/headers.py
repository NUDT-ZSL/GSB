"""Header parsing, ordering-preserving snapshots and redaction helpers."""

import hashlib

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}

# Request headers the proxy synthesizes itself; never copied from clients.
CONDITIONAL_HEADERS = {
    "if-none-match",
    "if-modified-since",
    "if-match",
    "if-unmodified-since",
}

# Entity framing is rebuilt per connection; never forward the client's copy.
ENTITY_FRAMING_HEADERS = {"content-length", "transfer-encoding"}

FACT_HEADERS = (
    "cache-control",
    "expires",
    "etag",
    "last-modified",
    "vary",
    "age",
    "content-length",
)


def parse_cache_control(value):
    """Parse a Cache-Control header into {token: True|int|str}, order kept."""
    result = {}
    if not value:
        return result
    for directive in value.split(","):
        token = directive.strip()
        if not token:
            continue
        if "=" in token:
            name, raw_value = token.split("=", 1)
            name = name.strip().lower()
            raw_value = raw_value.strip().strip('"')
            try:
                result[name] = int(raw_value)
            except ValueError:
                result[name] = raw_value
        else:
            result[token.lower()] = True
    return result


def get_header(headers, name):
    """Case-insensitive lookup on (name, value) tuples, returns raw value."""
    wanted = name.lower()
    for header_name, value in headers:
        if header_name.lower() == wanted:
            return value
    return None


def remove_headers(headers, names):
    """Return new tuples without the named (case-insensitive) headers."""
    banned = {name.lower() for name in names}
    return [
        (name, value)
        for name, value in headers
        if name.lower() not in banned
    ]


def snapshot_headers(headers):
    """Deep copy preserving exact original order and spelling."""
    return [(name, value) for name, value in headers]


def digest_body(body):
    return hashlib.sha256(body).hexdigest()


def digest_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def short_digest(text):
    """Stable redacted identifier used in diff alerts and eviction logs."""
    return digest_text(text)[:16]


def first_diff_offset(left, right):
    """First differing byte offset; -1 means identical, None means length-only."""
    for index, (a_byte, b_byte) in enumerate(zip(left, right)):
        if a_byte != b_byte:
            return index
    if len(left) == len(right):
        return -1
    return min(len(left), len(right))
