"""Fixed-seed request/response sequence generator.

All bodies are produced from a seeded RNG so every run is byte-identical.
The generated sequence.json is the design log: every step pins the expected
body digest and length used for the byte-level alignment checks.
"""

import hashlib
import json
import os
import random

from .clock import BASE_EPOCH

SEED = 20231114


def _write_blob(data_dir, name, body):
    bodies_dir = os.path.join(data_dir, "bodies")
    os.makedirs(bodies_dir, exist_ok=True)
    path = os.path.join(bodies_dir, name)
    with open(path, "wb") as handle:
        handle.write(body)
    return {
        "blob": os.path.relpath(path, data_dir),
        "body_digest": hashlib.sha256(body).hexdigest(),
        "body_length": len(body),
    }


def _blob(rng, size):
    return rng.randbytes(size)


def generate(data_dir, capacity_bytes=2300):
    rng = random.Random(SEED)
    os.makedirs(data_dir, exist_ok=True)
    bodies = {}

    def body(name, size):
        made = _blob(rng, size)
        bodies[name] = _write_blob(data_dir, name, made)
        return made

    # --- resource bodies (v1 / v2 where versions matter) -----------------
    body("r1_v1.bin", 180)
    body("r2_v1.bin", 160)
    body("r3_v1.bin", 150)
    body("r3_v2.bin", 158)
    r4_a = body("r4_groupA_v1.bin", 140)
    r4_b = body("r4_groupB_v1.bin", 145)
    body("r5_v1.bin", 120)
    body("r6_v1.bin", 170)
    body("r6_v2.bin", 176)
    body("r7_big1_v1.bin", 2100)
    body("r7_big2_v1.bin", 2200)
    upload_body = body("r8_upload_req.bin", 130)
    body("r8_v1.bin", 150)
    body("r8_v2.bin", 155)
    body("r9_v1.bin", 110)

    # Same-day second boundary: T0 is 2023-11-14 22:13:20 UTC.
    same_day_lm = BASE_EPOCH - 800  # 22:00:00 UTC the same day
    base_lm = BASE_EPOCH - 7200

    resources = {
        "r1": {
            "uri": "/assets/r1/inspection.dat",
            "policy": {"cache_control": "max-age=120"},
            "versions": [
                {"blob": bodies["r1_v1.bin"]["blob"], "etag": '"r1-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
        "r2": {
            "uri": "/assets/r2/checklist.dat",
            "policy": {"cache_control": "no-cache, must-revalidate"},
            "versions": [
                {"blob": bodies["r2_v1.bin"]["blob"], "etag": '"r2-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
        "r3": {
            "uri": "/assets/r3/daily.dat",
            "policy": {"expires_offset": 60},
            "versions": [
                {"blob": bodies["r3_v1.bin"]["blob"], "etag": '"r3-v1"',
                 "last_modified_epoch": same_day_lm},
                {"blob": bodies["r3_v2.bin"]["blob"], "etag": '"r3-v2"',
                 "last_modified_epoch": same_day_lm + 61},
            ],
        },
        "r4": {
            "uri": "/assets/r4/zone.dat",
            "policy": {"cache_control": "max-age=300", "vary": "X-Tunnel-Group"},
            "versions_by_header": {
                "A": {"blob": bodies["r4_groupA_v1.bin"]["blob"],
                      "etag": '"r4-A-v1"', "last_modified_epoch": base_lm},
                "B": {"blob": bodies["r4_groupB_v1.bin"]["blob"],
                      "etag": '"r4-B-v1"', "last_modified_epoch": base_lm},
            },
        },
        "r5": {
            "uri": "/assets/r5/heuristic.dat",
            "policy": {},
            "versions": [
                {"blob": bodies["r5_v1.bin"]["blob"], "etag": '"r5-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
        "r6": {
            "uri": "/assets/r6/etag.dat",
            "policy": {"cache_control": "max-age=30"},
            "versions": [
                {"blob": bodies["r6_v1.bin"]["blob"], "etag": '"r6-v1"',
                 "last_modified_epoch": base_lm},
                {"blob": bodies["r6_v2.bin"]["blob"], "etag": '"r6-v2"',
                 "last_modified_epoch": base_lm + 40},
            ],
        },
        "r7_big1": {
            "uri": "/assets/r7/big-1.dat",
            "policy": {"cache_control": "max-age=600"},
            "versions": [
                {"blob": bodies["r7_big1_v1.bin"]["blob"], "etag": '"big1-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
        "r7_big2": {
            "uri": "/assets/r7/big-2.dat",
            "policy": {"cache_control": "max-age=600"},
            "versions": [
                {"blob": bodies["r7_big2_v1.bin"]["blob"], "etag": '"big2-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
        "r8": {
            "uri": "/assets/r8/upload.dat",
            "policy": {"cache_control": "max-age=120"},
            "upload_blob": bodies["r8_upload_req.bin"]["blob"],
            "versions": [
                {"blob": bodies["r8_v1.bin"]["blob"], "etag": '"r8-v1"',
                 "last_modified_epoch": base_lm},
                {"blob": bodies["r8_v2.bin"]["blob"], "etag": '"r8-v2"',
                 "last_modified_epoch": BASE_EPOCH},
            ],
        },
        "r9": {
            "uri": "/assets/r9/nostore.dat",
            "policy": {"cache_control": "no-store"},
            "versions": [
                {"blob": bodies["r9_v1.bin"]["blob"], "etag": '"r9-v1"',
                 "last_modified_epoch": base_lm},
            ],
        },
    }

    def step(index, offset, resource, method="GET", request_headers=None,
             origin_events=None, version_index=None, note=""):
        return {
            "step": index,
            "offset_seconds": offset,
            "resource": resource,
            "method": method,
            "request_headers": request_headers or [],
            "origin_events": origin_events or [],
            "version_index": version_index,
            "note": note,
        }

    steps = [
        step(1, 0, "r1", note="max-age MISS then store"),
        step(2, 10, "r1", note="fresh HIT"),
        step(3, 0, "r2", note="no-cache stored, must validate"),
        step(4, 5, "r2", note="revalidate, expect 304 replay"),
        step(5, 0, "r3", note="Expires-based freshness, same-day boundary"),
        step(6, 61, "r3", origin_events=[{"type": "bump", "to_version": 1}],
             version_index=1, note="stale -> origin 200 whole-entry replace"),
        step(7, 0, "r4", request_headers=[["X-Tunnel-Group", "A"]],
             note="Vary variant A store"),
        step(8, 1, "r4", request_headers=[["X-Tunnel-Group", "B"]],
             note="Vary variant B isolated key"),
        step(9, 2, "r4", note="missing Vary header must not hit variant A"),
        step(10, 3, "r4", request_headers=[["X-Tunnel-Group", "A"]],
             note="variant A HIT"),
        step(11, 0, "r5", note="no freshness metadata -> non-cacheable"),
        step(12, 1, "r5", note="bypass again"),
        step(13, 0, "r6", note="ETag resource v1 stored"),
        step(14, 31, "r6", origin_events=[{"type": "bump", "to_version": 1}],
             version_index=1, note="stale + ETag change -> 200 replace"),
        step(15, 1, "r6", version_index=1, note="new version HIT"),
        step(16, 10, "r1", note="expired but retained entry -> 304 refresh"),
        step(17, 0, "r7_big1", note="large entry admitted"),
        step(18, 1, "r7_big2", note="LRU eviction under capacity"),
        step(19, 2, "r7_big1", note="evicted key must go back to origin"),
        step(20, 0, "r8", note="pre-upload GET stores v1"),
        step(21, 1, "r8", method="PUT",
             note="upload invalidates cached variants"),
        step(22, 1, "r8", version_index=1, note="post-upload GET is a MISS"),
        step(23, 0, "r9", note="no-store bypass"),
        step(24, 1, "r9", note="no-store bypass again"),
        step(25, 0, "r5", note="non-cacheable resource stays bypassed"),
    ]

    sequence = {
        "meta": {
            "seed": SEED,
            "base_epoch": BASE_EPOCH,
            "capacity_bytes": capacity_bytes,
            "generated_with": "cachekernel.generator",
        },
        "bodies": bodies,
        "resources": resources,
        "steps": steps,
    }

    out_path = os.path.join(data_dir, "sequence.json")
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(sequence, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
    return out_path
