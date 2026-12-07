from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

import numpy as np
import torch
from PIL import Image, UnidentifiedImageError

from .config import CLASS_NAMES
from .db import ExperimentDB
from .model import load_artifact, model_from_baseline_payload, preprocess_arrays
from .quantization import load_quantized_float_model


ERROR_STATUS = {
    "EMPTY_REQUEST": 400,
    "INVALID_JSON": 400,
    "INVALID_REQUEST": 400,
    "EMPTY_BATCH": 400,
    "BATCH_TOO_LARGE": 413,
    "REQUEST_TOO_LARGE": 413,
    "INVALID_IMAGE": 422,
    "IMAGE_SIZE_MISMATCH": 422,
    "NOT_FOUND": 404,
    "INTERNAL_ERROR": 500,
}


class ServiceError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status = status or ERROR_STATUS.get(code, 400)


def _decode_base64_image(raw: str) -> np.ndarray:
    value = raw.strip()
    if value.startswith("data:"):
        comma = value.find(",")
        if comma < 0:
            raise ValueError("malformed data URI")
        value = value[comma + 1 :]
    value = "".join(value.split())
    value += "=" * ((-len(value)) % 4)
    try:
        payload = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"invalid base64 payload: {exc}") from exc
    if not payload:
        raise ValueError("empty image payload")
    try:
        with Image.open(io.BytesIO(payload)) as image:
            array = np.asarray(image.convert("L"), dtype=np.uint8)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"cannot decode image: {exc}") from exc
    return array


def _extract_image_item(item: Any) -> tuple[str, str | None]:
    if isinstance(item, str):
        return item, None
    if isinstance(item, dict):
        filename = item.get("filename") or item.get("name")
        for key in ("image_base64", "image", "data", "base64"):
            if key in item and isinstance(item[key], str):
                return item[key], filename
    raise ValueError("image item must be a base64 string or an object with image_base64")


def _parse_multipart_form(
    body: bytes, content_type: str
) -> tuple[list[dict[str, str]], dict[str, str]]:
    marker = "boundary="
    lower = content_type.lower()
    position = lower.find(marker)
    if position < 0:
        raise ServiceError("INVALID_REQUEST", "multipart request has no boundary")
    boundary = content_type[position + len(marker) :].strip().strip('"')
    if not boundary:
        raise ServiceError("INVALID_REQUEST", "multipart boundary is empty")
    delimiter = ("--" + boundary).encode("utf-8")
    parts = body.split(delimiter)
    images: list[dict[str, str]] = []
    fields: dict[str, str] = {}
    for part in parts:
        if not part or part in (b"--\r\n", b"--", b"\r\n"):
            continue
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if b"\r\n\r\n" not in part:
            continue
        raw_headers, data = part.split(b"\r\n\r\n", 1)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        headers = {
            key.strip().lower(): value.strip()
            for key, value in (
                line.split(b":", 1)
                for line in raw_headers.split(b"\r\n")
                if b":" in line
            )
        }
        disposition = headers.get(b"content-disposition", b"").decode(
            "utf-8", errors="replace"
        )
        name = None
        filename = None
        for item in disposition.split(";"):
            item = item.strip()
            if item.startswith("name="):
                name = item.split("=", 1)[1].strip().strip('"')
            elif item.startswith("filename="):
                filename = item.split("=", 1)[1].strip().strip('"')
        if filename is not None:
            images.append(
                {
                    "filename": filename,
                    "image_base64": base64.b64encode(data).decode("ascii"),
                }
            )
        elif name:
            fields[name] = data.decode("utf-8", errors="replace")
    return images, fields


class InferenceService:
    def __init__(
        self,
        model_path: str | Path,
        db_path: str | Path,
        *,
        max_batch_size: int = 16,
        num_threads: int = 1,
    ) -> None:
        if max_batch_size < 1:
            raise ValueError("max_batch_size must be positive")
        torch.set_num_threads(num_threads)
        self.model_path = Path(model_path)
        self.db = ExperimentDB(db_path)
        self.max_batch_size = int(max_batch_size)
        payload = load_artifact(self.model_path)
        self.kind = payload["kind"]
        if self.kind == "baseline":
            self.model = model_from_baseline_payload(payload)
        elif self.kind == "quantized":
            self.model, payload = load_quantized_float_model(self.model_path)
        else:
            raise ValueError(f"unsupported model kind: {self.kind}")
        self.model.eval()
        self.model_id = payload["model_id"]
        self.config = self.model.config
        self.class_names = CLASS_NAMES[: self.config.num_classes]
        sidecar = self.model_path.with_suffix(".json")
        if sidecar.exists():
            with open(sidecar, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
            self.model_size_bytes = int(meta.get("artifact_size_bytes", 0))
        else:
            self.model_size_bytes = int(self.model_path.stat().st_size)
        self._lock = threading.Lock()

    @property
    def image_size(self) -> int:
        return int(self.config.input_size)

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "model_id": self.model_id,
            "model_kind": self.kind,
            "model_size_bytes": self.model_size_bytes,
            "image_size": self.image_size,
            "num_classes": int(self.config.num_classes),
            "class_names": self.class_names,
            "max_batch_size": self.max_batch_size,
            "database": str(self.db.path),
        }

    def predict_batch(
        self,
        items: list[Any],
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        request_id = request_id or uuid.uuid4().hex
        if not items:
            raise ServiceError(
                "EMPTY_BATCH",
                "images array is empty; submit at least one image",
            )
        if len(items) > self.max_batch_size:
            raise ServiceError(
                "BATCH_TOO_LARGE",
                f"batch contains {len(items)} images; maximum is {self.max_batch_size}",
                details={"image_count": len(items), "max_batch_size": self.max_batch_size},
            )

        processing_started = time.perf_counter()
        decoded: list[np.ndarray] = []
        filenames: list[str | None] = []
        for index, item in enumerate(items):
            try:
                encoded, filename = _extract_image_item(item)
                image = _decode_base64_image(encoded)
            except ValueError as exc:
                raise ServiceError(
                    "INVALID_IMAGE",
                    f"image at index {index} is invalid: {exc}",
                    details={"index": index},
                ) from exc
            if image.shape != (self.image_size, self.image_size):
                raise ServiceError(
                    "IMAGE_SIZE_MISMATCH",
                    (
                        f"image at index {index} has shape {image.shape}, "
                        f"expected {(self.image_size, self.image_size)}"
                    ),
                    details={
                        "index": index,
                        "actual_height": int(image.shape[0]),
                        "actual_width": int(image.shape[1]),
                        "expected_height": self.image_size,
                        "expected_width": self.image_size,
                    },
                )
            decoded.append(image)
            filenames.append(filename)

        with torch.inference_mode():
            tensor = preprocess_arrays(decoded, self.image_size)
            logits = self.model(tensor)
            probabilities = torch.softmax(logits, dim=1)
            confidences, predictions = torch.max(probabilities, dim=1)
        processing_ms = (time.perf_counter() - processing_started) * 1000.0

        batch_id = uuid.uuid4().hex
        results = [
            {
                "index": index,
                "class_id": int(predictions[index].item()),
                "class_name": self.class_names[int(predictions[index].item())],
                "confidence": float(confidences[index].item()),
                "filename": filenames[index],
            }
            for index in range(len(decoded))
        ]
        with self._lock:
            record_ids = self.db.record_batch(
                batch_id=batch_id,
                request_id=request_id,
                model_id=self.model_id,
                processing_ms=processing_ms,
                results=results,
            )
        for result, record_id in zip(results, record_ids):
            result["record_id"] = record_id

        return {
            "ok": True,
            "request_id": request_id,
            "batch_id": batch_id,
            "model_id": self.model_id,
            "model_kind": self.kind,
            "image_count": len(results),
            "batch_size": len(results),
            "batch_processing_ms": processing_ms,
            "batch_latency_ms": processing_ms,
            "elapsed_ms": processing_ms,
            "results": results,
        }


def make_handler(service: InferenceService) -> type[BaseHTTPRequestHandler]:
    class PlanktonRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "PlanktonInference/1.0"

        def _send_json(self, status: int, document: dict[str, Any]) -> None:
            body = json.dumps(
                document, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _error(
            self, error: ServiceError, request_id: str | None = None
        ) -> None:
            self._send_json(
                error.status,
                {
                    "ok": False,
                    "request_id": request_id,
                    "error_code": error.code,
                    "code": error.code,
                    "error": {
                        "code": error.code,
                        "message": error.message,
                        "details": error.details,
                    },
                },
            )

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path.rstrip("/")
            if path in ("/health", "/v1/health"):
                self._send_json(200, service.health())
                return
            self._error(ServiceError("NOT_FOUND", f"unknown endpoint: {path}"))

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path.rstrip("/")
            if path not in ("/infer", "/v1/infer", "/predict"):
                self._error(ServiceError("NOT_FOUND", f"unknown endpoint: {path}"))
                return
            request_id = self.headers.get("X-Request-ID")
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._error(
                    ServiceError("INVALID_REQUEST", "invalid Content-Length header"),
                    request_id,
                )
                return
            if content_length <= 0:
                self._error(
                    ServiceError(
                        "EMPTY_REQUEST",
                        "request body is empty; a JSON document with images is required",
                    ),
                    request_id,
                )
                return
            if content_length > 64 * 1024 * 1024:
                self._error(
                    ServiceError(
                        "REQUEST_TOO_LARGE",
                        "request body exceeds the 64 MB limit",
                        details={"content_length": content_length},
                    ),
                    request_id,
                )
                return
            body = self.rfile.read(content_length)
            if not body:
                self._error(
                    ServiceError("EMPTY_REQUEST", "request body is empty"),
                    request_id,
                )
                return
            content_type = self.headers.get("Content-Type", "")
            if content_type.lower().startswith("multipart/form-data"):
                try:
                    images, fields = _parse_multipart_form(body, content_type)
                except ServiceError as exc:
                    self._error(exc, request_id)
                    return
                request_id = fields.get("request_id") or request_id or uuid.uuid4().hex
                if not images:
                    self._error(
                        ServiceError(
                            "EMPTY_BATCH",
                            "multipart request contains no image file parts",
                        ),
                        request_id,
                    )
                    return
                try:
                    response = service.predict_batch(images, request_id=request_id)
                except ServiceError as exc:
                    self._error(exc, request_id)
                    return
                except Exception as exc:
                    print(f"[plankton-service] internal error: {exc}", file=sys.stderr)
                    self._error(
                        ServiceError(
                            "INTERNAL_ERROR",
                            "internal inference error; the service is still running",
                        ),
                        request_id,
                    )
                    return
                self._send_json(200, response)
                return
            try:
                document = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._error(
                    ServiceError(
                        "INVALID_JSON", f"request body is not valid JSON: {exc}"
                    ),
                    request_id,
                )
                return
            if isinstance(document, list):
                images = document
            elif isinstance(document, dict):
                request_id = str(document.get("request_id") or request_id or uuid.uuid4().hex)
                images = document.get("images")
            else:
                self._error(
                    ServiceError(
                        "INVALID_REQUEST",
                        "JSON body must be an object with an images array or an array",
                    ),
                    request_id,
                )
                return
            if not isinstance(images, list):
                self._error(
                    ServiceError(
                        "EMPTY_BATCH",
                        "images must be a non-empty array of base64-encoded images",
                    ),
                    request_id,
                )
                return
            try:
                response = service.predict_batch(images, request_id=request_id)
            except ServiceError as exc:
                self._error(exc, request_id)
                return
            except Exception as exc:  # keep the server alive on unexpected failures
                print(f"[plankton-service] internal error: {exc}", file=sys.stderr)
                self._error(
                    ServiceError(
                        "INTERNAL_ERROR",
                        "internal inference error; the service is still running",
                    ),
                    request_id,
                )
                return
            self._send_json(200, response)

        def log_message(self, format: str, *args: Any) -> None:
            print(
                f"[plankton-service] {self.address_string()} - {format % args}",
                file=sys.stderr,
            )

    return PlanktonRequestHandler


def create_server(
    model_path: str | Path,
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    max_batch_size: int = 16,
    num_threads: int = 1,
) -> tuple[ThreadingHTTPServer, InferenceService]:
    service = InferenceService(
        model_path,
        db_path,
        max_batch_size=max_batch_size,
        num_threads=num_threads,
    )
    server = ThreadingHTTPServer((host, int(port)), make_handler(service))
    server.daemon_threads = True
    server.allow_reuse_address = True
    return server, service


@contextmanager
def serve_in_background(
    model_path: str | Path,
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    max_batch_size: int = 16,
    num_threads: int = 1,
) -> Iterator[dict[str, Any]]:
    server, service = create_server(
        model_path,
        db_path,
        host=host,
        port=port,
        max_batch_size=max_batch_size,
        num_threads=num_threads,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    actual_host, actual_port = server.server_address[:2]
    info = {
        "base_url": f"http://{actual_host}:{actual_port}",
        "server": server,
        "service": service,
    }
    try:
        yield info
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local batch inference service for plankton microscopy images"
    )
    parser.add_argument(
        "--model-path",
        default="artifacts/models/distilled.pt",
        help="baseline or int8 quantized model artifact",
    )
    parser.add_argument(
        "--db-path", default="artifacts/db/experiments.db", help="SQLite database path"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--max-batch-size", type=int, default=16)
    parser.add_argument("--num-threads", type=int, default=1)
    args = parser.parse_args(argv)
    server, service = create_server(
        args.model_path,
        args.db_path,
        host=args.host,
        port=args.port,
        max_batch_size=args.max_batch_size,
        num_threads=args.num_threads,
    )
    health = service.health()
    print(
        f"[plankton-service] listening on http://{args.host}:{args.port} "
        f"model={health['model_id']} kind={health['model_kind']} "
        f"image_size={health['image_size']} max_batch={health['max_batch_size']}"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
