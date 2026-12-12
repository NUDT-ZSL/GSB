from __future__ import annotations

import os
import resource
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return float(usage.ru_maxrss) / 1024.0


def child_peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return float(usage.ru_maxrss) / 1024.0


@contextmanager
def timed_stage(name: str, sink: list[dict] | None = None) -> Iterator[dict]:
    started = time.perf_counter()
    record = {"stage": name, "started_unix": time.time()}
    try:
        yield record
    finally:
        record["elapsed_seconds"] = time.perf_counter() - started
        record["peak_rss_mib"] = peak_rss_mib()
        if sink is not None:
            sink.append(record)


def file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def json_dumps(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)


def write_json(path: str | Path, value: object) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json_dumps(value) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def append_jsonl(path: str | Path, rows: list[dict] | Iterator[dict]) -> None:
    import json

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
