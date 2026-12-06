"""Small shared helpers for the main kernel.

Only the Python standard library is used.  Logical time is integer
milliseconds; SOA TTL fields are integer seconds.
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


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_qname(value):
    if not isinstance(value, str):
        raise ValueError("query name must be a string")
    name = value.strip().lower()
    while name.endswith("."):
        name = name[:-1]
    return name


def normalize_qtype(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("record type must be a non-empty string")
    return value.strip().upper()


def as_int(value, field_name, default=None):
    if value is None and default is not None:
        return default
    if isinstance(value, bool):
        raise ValueError("%s must be an integer" % field_name)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 10)
        except ValueError:
            raise ValueError("%s must be an integer" % field_name)
    raise ValueError("%s must be an integer" % field_name)


def event_key(prefix, item, suffix=""):
    explicit = item.get("id")
    if explicit is not None:
        key = "%s:%s" % (prefix, explicit)
    else:
        key = "%s:%s" % (prefix, sha256_text(canonical_json(item)))
    if suffix:
        key += ":" + suffix
    return key


def effective_negative_ttl_s(soa):
    minimum = as_int(soa.get("minimum"), "soa minimum")
    authority_ttl = as_int(soa.get("authority_ttl", soa.get("ttl")), "soa authority_ttl")
    ttl = min(minimum, authority_ttl)
    sources = []
    if minimum <= authority_ttl:
        sources.append("minimum")
    if authority_ttl <= minimum:
        sources.append("authority_ttl")
    return ttl, minimum, authority_ttl, sources


def classify_resolution(resolution, qtype):
    rcode = resolution.get("rcode", 0)
    if isinstance(rcode, str):
        rcode_text = rcode.strip().upper()
        if rcode_text in ("NXDOMAIN", "NAME_NOT_FOUND", "3"):
            rcode = 3
        elif rcode_text in ("NOERROR", "NO_ERROR", "0"):
            rcode = 0
        else:
            return "ERROR"
    if rcode == 3:
        return "NXDOMAIN"
    if rcode != 0:
        return "ERROR"
    answers = resolution.get("answers", [])
    for answer in answers:
        if isinstance(answer, dict):
            answer_type = answer.get("type")
            if isinstance(answer_type, str) and answer_type.strip():
                if normalize_qtype(answer_type) == qtype:
                    return "POSITIVE"
    return "NODATA"


def positive_ttl_ms(resolution, config):
    if resolution.get("ttl_ms") is not None:
        ttl_ms = as_int(resolution.get("ttl_ms"), "resolution ttl_ms")
        return max(0, ttl_ms), "resolution.ttl_ms"
    if resolution.get("ttl_s") is not None:
        ttl_s = as_int(resolution.get("ttl_s"), "resolution ttl_s")
        return max(0, ttl_s) * 1000, "resolution.ttl_s"
    answer_ttls = []
    for answer in resolution.get("answers", []):
        if isinstance(answer, dict) and answer.get("ttl_s") is not None:
            answer_ttls.append(max(0, as_int(answer.get("ttl_s"), "answer ttl_s")))
    if answer_ttls:
        return min(answer_ttls) * 1000, "min(answers.ttl_s)"
    ttl = max(0, as_int(config.get("default_positive_ttl_s"), "default_positive_ttl_s"))
    return ttl * 1000, "config.default_positive_ttl_s"


def merge_config(raw):
    config = dict(DEFAULT_CONFIG)
    if raw:
        if not isinstance(raw, dict):
            raise ValueError("config must be an object")
        config.update(raw)
    return config

