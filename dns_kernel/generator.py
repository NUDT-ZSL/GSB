"""Deterministic sample generator without random or external packages."""

import hashlib
import json

from .common import canonical_json


class HashPRNG:
    """A small deterministic byte stream derived from a seed and labels."""

    def __init__(self, seed):
        self.seed = int(seed)
        self.counter = 0

    def _block(self):
        text = "%s:%s" % (self.seed, self.counter)
        self.counter += 1
        return hashlib.sha256(text.encode("utf-8")).digest()

    def integer(self, minimum, maximum):
        if minimum > maximum:
            raise ValueError("invalid PRNG range")
        span = maximum - minimum + 1
        value = int.from_bytes(self._block()[:8], "big")
        return minimum + (value % span)

    def choice(self, values):
        if not values:
            raise ValueError("cannot choose from an empty sequence")
        return values[self.integer(0, len(values) - 1)]


def generate_sample(seed=1011):
    seed = int(seed)
    rng = HashPRNG(seed)
    sources = ["branch-a", "branch-b", "test-lan", "remote-office"]
    qnames = []
    resolutions = []
    health_samples = []
    soa_records = []
    queries = []
    sequence = [0]

    def next_seq():
        sequence[0] += 1
        return sequence[0]

    def add_soa(t, zone, serial, minimum, authority_ttl):
        event_id = "SOA%04d" % (len(soa_records) + 1)
        soa_records.append(
            {
                "id": event_id,
                "t": t,
                "seq": next_seq(),
                "zone": zone,
                "serial": serial,
                "minimum": minimum,
                "authority_ttl": authority_ttl,
            }
        )

    def add_sample(t, upstream_id, success, rtt_ms=None):
        event_id = "H%04d" % (len(health_samples) + 1)
        health_samples.append(
            {
                "id": event_id,
                "t": t,
                "seq": next_seq(),
                "upstream_id": upstream_id,
                "success": bool(success),
                "rtt_ms": rtt_ms,
                "reason": "rtt_sample" if success else "timeout",
            }
        )

    def add_query(
        t,
        qname,
        qtype,
        kind,
        zone,
        ttl_s=None,
        arrival_group=None,
    ):
        query_id = "Q%04d" % (len(queries) + 1)
        source = rng.choice(sources)
        query = {
            "id": query_id,
            "t": t,
            "seq": next_seq(),
            "qname": qname,
            "qtype": qtype,
            "zone": zone,
            "source": source,
        }
        if arrival_group is not None:
            query["arrival_group"] = arrival_group
        queries.append(query)
        resolutions.append(
            _resolution_for(
                query_id,
                t,
                qname,
                qtype,
                kind,
                zone,
                ttl_s,
                source,
                rng,
            )
        )
        qnames.append(qname)
        return query_id

    add_soa(0, "lab.example", 1000, 30, 60)
    add_soa(0, "test.example", 2000, 12, 12)

    east_first = rng.integer(4990, 5010)
    east_second = east_first + rng.integer(2, 20)
    east_third = east_second + rng.integer(2, 20)
    add_sample(0, "upstream-east", True, rng.integer(18, 24))
    add_sample(0, "upstream-west", True, rng.integer(33, 39))
    add_sample(0, "upstream-backup", True, rng.integer(50, 59))

    add_query(
        1000, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )
    add_query(
        1500, "missing.lab.example", "AAAA", "NXDOMAIN", "lab.example"
    )
    add_query(2000, "nodata.lab.example", "A", "NODATA", "lab.example")
    add_query(2500, "nodata.lab.example", "A", "NODATA", "lab.example")
    add_query(3000, "nodata.lab.example", "AAAA", "NODATA", "lab.example")
    add_query(
        4000,
        "ok.lab.example",
        "A",
        "POSITIVE",
        "lab.example",
        ttl_s=10,
    )
    add_query(
        4500,
        "ok.lab.example",
        "A",
        "POSITIVE",
        "lab.example",
        ttl_s=10,
    )

    add_sample(east_first, "upstream-east", False, None)
    add_sample(east_second, "upstream-east", False, None)
    add_sample(east_third, "upstream-east", False, None)
    add_sample(east_third + 1, "upstream-west", True, rng.integer(32, 40))

    add_query(
        6000, "other.lab.example", "A", "POSITIVE", "lab.example", ttl_s=10
    )
    add_query(
        7000, "other.lab.example", "A", "POSITIVE", "lab.example", ttl_s=10
    )
    add_query(
        14000, "ok.lab.example", "A", "POSITIVE", "lab.example", ttl_s=10
    )

    first_change = 13500 + rng.integer(0, 100)
    add_soa(first_change, "lab.example", 1001, 18, 60)
    add_query(
        15000, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )
    add_query(15100, "nodata.lab.example", "A", "NODATA", "lab.example")
    add_query(
        15200, "nodata.lab.example", "AAAA", "NODATA", "lab.example"
    )

    second_change = 17000 + rng.integer(0, 100)
    add_soa(second_change, "lab.example", 1002, 5, 60)
    add_query(
        21000, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )
    add_query(21050, "nodata.lab.example", "A", "NODATA", "lab.example")
    add_query(
        22000, "missing.lab.example", "AAAA", "NXDOMAIN", "lab.example"
    )
    add_query(
        23000, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )
    add_query(
        23999, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )

    recover_first = 24000
    recover_second = 24001
    add_sample(recover_first, "upstream-east", True, rng.integer(17, 24))
    add_sample(
        recover_second, "upstream-east", True, rng.integer(16, 23)
    )

    add_query(
        26000, "missing.lab.example", "A", "NXDOMAIN", "lab.example"
    )
    add_query(
        30000,
        "burst-a.lab.example",
        "A",
        "POSITIVE",
        "lab.example",
        ttl_s=20,
        arrival_group="concurrent-30000",
    )
    add_query(
        30000,
        "burst-a.lab.example",
        "AAAA",
        "POSITIVE",
        "lab.example",
        ttl_s=20,
        arrival_group="concurrent-30000",
    )
    add_query(
        30000,
        "burst-b.lab.example",
        "TXT",
        "POSITIVE",
        "lab.example",
        ttl_s=20,
        arrival_group="concurrent-30000",
    )
    add_query(
        30000,
        "burst-c.test.example",
        "A",
        "POSITIVE",
        "test.example",
        ttl_s=12,
        arrival_group="concurrent-30000",
    )
    add_query(
        30000,
        "missing.lab.example",
        "A",
        "NXDOMAIN",
        "lab.example",
        arrival_group="concurrent-30000",
    )
    add_query(
        30000,
        "missing.lab.example",
        "AAAA",
        "NXDOMAIN",
        "lab.example",
        arrival_group="concurrent-30000",
    )

    payload = {
        "schema": "dns-kernel-sample-v1",
        "meta": {
            "seed": seed,
            "scenario": "soa-change-upstream-recovery-concurrency",
            "logical_time_unit": "ms",
            "soa_ttl_unit": "s",
            "generator": "dns_kernel.generator.generate_sample",
            "event_order_policy": "at equal t: SOA, health sample, query; then seq",
        },
        "config": {
            "failure_threshold": 3,
            "recovery_threshold": 2,
            "rtt_ewma_alpha": 0.5,
            "rtt_window": 5,
            "default_positive_ttl_s": 300,
        },
        "upstreams": [
            {
                "id": "upstream-east",
                "priority": 0,
                "base_rtt_ms": 20,
            },
            {
                "id": "upstream-west",
                "priority": 1,
                "base_rtt_ms": 35,
            },
            {
                "id": "upstream-backup",
                "priority": 2,
                "base_rtt_ms": 55,
            },
        ],
        "soa_records": soa_records,
        "health_samples": health_samples,
        "queries": queries,
        "resolutions": resolutions,
    }
    payload["meta"]["sample_digest"] = hashlib.sha256(
        canonical_json(payload).encode("utf-8")
    ).hexdigest()
    return payload


def _resolution_for(
    query_id,
    t,
    qname,
    qtype,
    kind,
    zone,
    ttl_s,
    source,
    rng,
):
    resolution_id = "R%04d" % (
        int(query_id[1:]) if query_id[1:].isdigit() else len(qname)
    )
    resolution = {
        "id": resolution_id,
        "query_id": query_id,
        "t": t,
        "qname": qname,
        "qtype": qtype,
        "zone": zone,
        "source": "resolver:%s" % source,
        "answers": [],
    }
    if kind == "NXDOMAIN":
        resolution["rcode"] = "NXDOMAIN"
        return resolution
    if kind == "NODATA":
        resolution["rcode"] = 0
        return resolution
    if kind == "POSITIVE":
        resolution["rcode"] = 0
        token = rng.integer(1000, 9999)
        resolution["answers"] = [
            {
                "type": qtype,
                "ttl_s": int(ttl_s if ttl_s is not None else 300),
                "value": "%s-%s-%s" % (qtype, token, qname),
            }
        ]
        return resolution
    raise ValueError("unsupported generated response kind: %s" % kind)


def write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

