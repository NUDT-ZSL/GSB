from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from collections.abc import Iterable, Mapping
from typing import Any

from .config import CSV_FIELDS, DATASET_VERSION

_CSV_DECIMALS = {
    "cod_mg_l": 3,
    "ammonia_n_mg_l": 3,
    "ph": 2,
    "flow_m3_h": 2,
}


def _csv_value(field: str, value: Any) -> str:
    if value is None:
        return ""
    if field in _CSV_DECIMALS and isinstance(value, (int, float)):
        return f"{float(value):.{_CSV_DECIMALS[field]}f}"
    return str(value)


def serialize_csv(records: Iterable[Mapping[str, Any]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=CSV_FIELDS,
        extrasaction="ignore",
        lineterminator="\r\n",
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writeheader()
    for record in records:
        writer.writerow(
            {field: _csv_value(field, record.get(field)) for field in CSV_FIELDS}
        )
    return output.getvalue().encode("utf-8")


def serialize_json(
    records: Iterable[Mapping[str, Any]],
    *,
    query: Mapping[str, Any],
    version: str = DATASET_VERSION,
) -> bytes:
    materialized = [dict(record) for record in records]
    document = {
        "dataset_version": version,
        "query": dict(query),
        "count": len(materialized),
        "records": materialized,
    }
    text = json.dumps(
        document,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    return (text + "\n").encode("utf-8")


def gzip_bytes(body: bytes) -> bytes:
    return gzip.compress(body, compresslevel=6, mtime=0)


def encode_representation(body: bytes, content_encoding: str) -> bytes:
    if content_encoding == "identity":
        return body
    if content_encoding == "gzip":
        return gzip_bytes(body)
    raise ValueError(f"unsupported content encoding: {content_encoding!r}")


def compute_etag(
    body: bytes,
    *,
    media_type: str,
    content_encoding: str,
    version: str = DATASET_VERSION,
) -> str:
    digest = hashlib.sha256()
    digest.update(b"wwtp-representation-etag-v1\0")
    digest.update(version.encode("utf-8"))
    digest.update(b"\0")
    digest.update(media_type.encode("ascii"))
    digest.update(b"\0")
    digest.update(content_encoding.encode("ascii"))
    digest.update(b"\0")
    digest.update(body)
    return f'"{digest.hexdigest()}"'
