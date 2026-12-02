"""Deterministic origin state shared by the real HTTP origin and simulator."""

import hashlib
import json
import os

from .headers import get_header


class OriginState:
    """Serves the fixed sequence and honors conditional validation."""

    def __init__(self, clock, data_dir, sequence=None, sequence_path=None):
        if sequence is None:
            with open(sequence_path, "r", encoding="utf-8") as handle:
                sequence = json.load(handle)
        self.sequence = sequence
        self.clock = clock
        self.data_dir = data_dir
        self.resources = self.sequence["resources"]
        self.uri_to_resource = {
            spec["uri"]: name for name, spec in self.resources.items()
        }
        self.versions = {name: 0 for name in self.resources}
        self.variant_versions = {name: {} for name in self.resources}
        self.access_log = []

    def apply_events(self, step_info):
        for event in step_info.get("origin_events", []):
            if event["type"] == "bump":
                self.versions[step_info["resource"]] = event["to_version"]

    def _load_body(self, blob):
        with open(os.path.join(self.data_dir, blob), "rb") as handle:
            return handle.read()

    def _resolve_version(self, resource_name, request_headers):
        spec = self.resources[resource_name]
        if "versions_by_header" in spec:
            group = get_header(request_headers, "x-tunnel-group")
            group = "A" if group == "A" else "B"
            index = self.variant_versions[resource_name].get(group, 0)
            return spec["versions_by_header"][group], index
        index = self.versions[resource_name]
        return spec["versions"][index], index

    def _metadata_headers(self, spec, version_info, now):
        policy = spec["policy"]
        headers = [("Date", self.clock.http_date(now))]
        if policy.get("cache_control"):
            headers.append(("Cache-Control", policy["cache_control"]))
        if policy.get("expires_offset") is not None:
            headers.append(
                ("Expires", self.clock.http_date(now + policy["expires_offset"]))
            )
        headers.append(("ETag", version_info["etag"]))
        headers.append(
            (
                "Last-Modified",
                self.clock.http_date(version_info["last_modified_epoch"]),
            )
        )
        if policy.get("vary"):
            headers.append(("Vary", policy["vary"]))
        return headers

    def _conditional_match(self, request_headers, version_info):
        """Return (matched, mechanism) honoring ETag precedence."""
        if_none_match = get_header(request_headers, "if-none-match")
        if if_none_match is not None:
            return if_none_match == version_info["etag"], "If-None-Match"
        ims = get_header(request_headers, "if-modified-since")
        if ims is not None:
            ims_epoch = self.clock.parse_http_date(ims)
            matched = version_info["last_modified_epoch"] <= ims_epoch
            return matched, "If-Modified-Since"
        return False, None

    def handle(self, step_info, method, uri, request_headers, request_body=b""):
        """Pure decision used identically by sockets and the simulator."""
        self.apply_events(step_info)
        now = self.clock.now()
        resource_name = self.uri_to_resource.get(uri)
        if resource_name is None:
            return self._respond(
                method,
                uri,
                404,
                [("Date", self.clock.http_date(now))],
                b"",
                request_headers,
            )
        spec = self.resources[resource_name]

        if method == "PUT":
            self.versions[resource_name] = 1
            self.variant_versions[resource_name] = {}
            version_info, _ = self._resolve_version(resource_name, request_headers)
            headers = [
                ("Date", self.clock.http_date(now)),
                ("ETag", version_info["etag"]),
                (
                    "Last-Modified",
                    self.clock.http_date(version_info["last_modified_epoch"]),
                ),
            ]
            body = b'{"result":"accepted"}\n'
            response = self._respond(
                method, uri, 201, headers, body, request_headers
            )
            response["upload"] = {
                "request_body_digest": hashlib.sha256(request_body).hexdigest(),
                "request_body_length": len(request_body),
            }
            self.access_log.append(response["evidence"])
            return response

        version_info, version_index = self._resolve_version(
            resource_name, request_headers
        )
        metadata_headers = self._metadata_headers(spec, version_info, now)
        matched, mechanism = self._conditional_match(
            request_headers, version_info
        )
        if matched:
            evidence = {
                "step": step_info["step"],
                "method": method,
                "uri": uri,
                "request_headers_raw": list(request_headers),
                "status": 304,
                "response_headers_raw": list(metadata_headers),
                "validation_mechanism": mechanism,
                "version_index": version_index,
            }
            self.access_log.append(evidence)
            return {
                "status": 304,
                "headers": metadata_headers,
                "body": b"",
                "evidence": evidence,
            }

        body = self._load_body(version_info["blob"])
        headers = metadata_headers + [
            ("Content-Length", str(len(body))),
        ]
        response = self._respond(method, uri, 200, headers, body, request_headers)
        response["evidence"]["version_index"] = version_index
        response["evidence"]["validation_mechanism"] = mechanism
        self.access_log.append(response["evidence"])
        return response

    def _respond(self, method, uri, status, headers, body, request_headers=None):
        evidence = {
            "method": method,
            "uri": uri,
            "request_headers_raw": list(request_headers or []),
            "status": status,
            "response_headers_raw": list(headers),
        }
        return {
            "status": status,
            "headers": headers,
            "body": body,
            "evidence": evidence,
        }
