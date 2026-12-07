from __future__ import annotations

import base64
import json
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def encode_image_file(path: str | Path) -> dict[str, str]:
    return {
        "filename": Path(path).name,
        "image_base64": base64.b64encode(Path(path).read_bytes()).decode("ascii"),
    }


def submit_batch(
    base_url: str,
    image_paths: list[str | Path],
    *,
    request_id: str | None = None,
    chunk_size: int | None = None,
    timeout: float = 60.0,
) -> list[dict[str, Any]]:
    payloads = [encode_image_file(path) for path in image_paths]
    if chunk_size is not None and chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    if chunk_size is None:
        chunks = [payloads]
    else:
        chunks = [payloads[start : start + chunk_size] for start in range(0, len(payloads), chunk_size)]
    responses = []
    for index, chunk in enumerate(chunks):
        document = {
            "request_id": (
                f"{request_id or uuid.uuid4().hex}-{index:03d}"
                if len(chunks) > 1
                else (request_id or uuid.uuid4().hex)
            ),
            "images": chunk,
        }
        request = Request(
            f"{base_url.rstrip('/')}/v1/infer",
            data=json.dumps(document).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                responses.append(json.loads(response.read().decode("utf-8")))
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"HTTP {exc.code} from inference service: {body}"
            ) from exc
        except URLError as exc:
            raise RuntimeError(f"cannot reach inference service: {exc}") from exc
    return responses
