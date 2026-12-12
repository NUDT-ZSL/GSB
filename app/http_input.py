from __future__ import annotations

import json
import re
from urllib.parse import parse_qs

from .models import NormalizedInputs
from .parsing import load_paths, parse_submission_object, parse_uploaded_files


_DISPOSITION_NAME = re.compile(r'name="([^"]*)"', re.I)
_DISPOSITION_FILENAME = re.compile(r'filename="([^"]*)"', re.I)
_KNOWN_FIELDS = {"replicas", "artifacts", "requests", "events", "files", "input_paths"}


def _header_value(headers: bytes, name: str) -> str:
    for line in headers.decode("utf-8", errors="replace").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip().lower() == name.lower():
            return value.strip()
    return ""


def parse_multipart(body: bytes, boundary: str) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    delimiter = b"--" + boundary.encode("latin-1")
    chunks = body.split(delimiter)
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}
    for chunk in chunks:
        if not chunk or chunk in {b"--\r\n", b"--", b"\r\n"}:
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"--\r\n"):
            chunk = chunk[:-4]
        elif chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        if b"\r\n\r\n" in chunk:
            raw_headers, content = chunk.split(b"\r\n\r\n", 1)
        elif b"\n\n" in chunk:
            raw_headers, content = chunk.split(b"\n\n", 1)
        else:
            continue
        disposition = _header_value(raw_headers, "Content-Disposition")
        name_match = _DISPOSITION_NAME.search(disposition)
        filename_match = _DISPOSITION_FILENAME.search(disposition)
        name = name_match.group(1) if name_match else "upload"
        filename = filename_match.group(1) if filename_match else ""
        if filename:
            files.append((filename or name, content))
        else:
            fields[name] = content.decode("utf-8", errors="replace")
    return files, fields


def _extension_for_text(text: str) -> str:
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        return ".json"
    return ".csv"


def parse_request_body(content_type: str, body: bytes) -> NormalizedInputs:
    media_type = content_type.split(";", 1)[0].strip().lower()
    params = {}
    if ";" in content_type:
        for item in content_type.split(";")[1:]:
            if "=" in item:
                key, value = item.split("=", 1)
                params[key.strip().lower()] = value.strip().strip('"')

    if media_type == "multipart/form-data":
        boundary = params.get("boundary", "")
        if not boundary:
            raise ValueError("multipart/form-data requires a boundary")
        files, fields = parse_multipart(body, boundary)
        if files:
            if fields:
                for name, value in fields.items():
                    if name in _KNOWN_FIELDS and value.strip():
                        files.append((f"{name}{_extension_for_text(value)}", value.encode("utf-8")))
            return parse_uploaded_files(files)
        if fields:
            payload_text = fields.get("payload") or fields.get("data")
            if payload_text:
                payload = json.loads(payload_text)
                if isinstance(payload, dict) and isinstance(payload.get("input_paths"), (list, dict)):
                    return load_paths(payload["input_paths"])
                return parse_submission_object(payload)
            files = [
                (f"{name}{_extension_for_text(value)}", value.encode("utf-8"))
                for name, value in fields.items()
                if name in _KNOWN_FIELDS and value.strip()
            ]
            if files:
                return parse_uploaded_files(files)
        raise ValueError("multipart submission contains no data files or fields")

    if media_type == "application/x-www-form-urlencoded":
        fields = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        if "payload" in fields:
            payload = json.loads(fields["payload"][0])
            if isinstance(payload, dict) and isinstance(payload.get("input_paths"), (list, dict)):
                return load_paths(payload["input_paths"])
            return parse_submission_object(payload)
        if "input_paths" in fields:
            return load_paths(json.loads(fields["input_paths"][0]))
        files = [
            (f"{name}{_extension_for_text(values[0])}", values[0].encode("utf-8"))
            for name, values in fields.items()
            if name in _KNOWN_FIELDS and values and values[0].strip()
        ]
        if files:
            return parse_uploaded_files(files)
        raise ValueError("form submission contains no recognized fields")

    if media_type in {"application/json", "application/ld+json"}:
        payload = json.loads(body.decode("utf-8-sig"))
        if isinstance(payload, dict):
            if isinstance(payload.get("input_paths"), (list, dict)):
                return load_paths(payload["input_paths"])
            uploads = payload.get("uploaded_files")
            if isinstance(uploads, list):
                files: list[tuple[str, bytes]] = []
                for index, item in enumerate(uploads):
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or item.get("filename") or f"input-{index + 1}.json")
                    content = item.get("content") or item.get("text") or ""
                    files.append((name, content.encode("utf-8") if isinstance(content, str) else bytes(content)))
                if files:
                    return parse_uploaded_files(files)
        return parse_submission_object(payload)

    if media_type == "text/plain" and body.lstrip().startswith((b"{", b"[")):
        return parse_submission_object(json.loads(body.decode("utf-8-sig")))

    return parse_uploaded_files([("submission.ndjson", body)])
