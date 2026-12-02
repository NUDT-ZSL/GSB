"""Inspection-device HTTP client built on http.client."""

import http.client

from .headers import digest_body, get_header, snapshot_headers


def request(host, port, method, path, headers, body=b"", step=0):
    connection = http.client.HTTPConnection(host, port, timeout=10)
    request_headers = [("X-Sequence-Step", str(step))] + list(headers)
    connection.request(method, path, body=body, headers=dict(request_headers))
    response = connection.getresponse()
    response_body = response.read()
    raw_headers = snapshot_headers(response.getheaders())
    connection.close()
    return {
        "status": response.status,
        "headers": raw_headers,
        "body": response_body,
        "body_digest": digest_body(response_body),
        "body_length": len(response_body),
        "etag": get_header(raw_headers, "etag"),
        "last_modified": get_header(raw_headers, "last-modified"),
        "x_cache": get_header(raw_headers, "x-cache"),
    }
