from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .models import (
    MALFORMED_ALPN,
    MALFORMED_EXTENSION_HEADER,
    MALFORMED_EXTENSION_LENGTH,
    MALFORMED_EXTENSION_SECTION_LENGTH,
    MALFORMED_FRAME,
    MALFORMED_HEX,
    MALFORMED_NO_SNI,
    MALFORMED_SNI,
    MALFORMED_SUPPORTED_VERSIONS,
    PARSE_OK,
    PARSE_REJECTED,
    ParseResult,
)


class _ParseFailure(Exception):
    def __init__(
        self, code: str, offset: int, field_path: str, detail: str
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.offset = offset
        self.field_path = field_path
        self.detail = detail


def _u16(data: bytes, offset: int, field_path: str, base: int = 0) -> int:
    if offset + 2 > len(data):
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + min(offset, len(data)),
            field_path,
            f"need 2 bytes at offset {offset}, only {len(data) - offset} remain",
        )
    return int.from_bytes(data[offset : offset + 2], "big")


def _normalize_hex(value: str) -> bytes:
    text = value.strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    text = re.sub(r"[\s:_-]", "", text)
    if len(text) % 2:
        raise _ParseFailure(
            MALFORMED_HEX, 0, "client_hello.hex", "hex input has odd length"
        )
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise _ParseFailure(
            MALFORMED_HEX, 0, "client_hello.hex", f"invalid hex input: {exc}"
        ) from exc


def parse_client_hello_hex(
    client_hello_hex: str,
    connection_id: int = 0,
    arrival_time: float = 0.0,
) -> ParseResult:
    try:
        data = _normalize_hex(client_hello_hex)
    except _ParseFailure as exc:
        return ParseResult(
            connection_id=int(connection_id),
            arrival_time=float(arrival_time),
            parse_status=PARSE_REJECTED,
            framing="none",
            rejection_code=exc.code,
            error_offset=exc.offset,
            field_path=exc.field_path,
            detail=exc.detail,
        )
    return parse_client_hello(data, connection_id, arrival_time)


def parse_client_hello(
    data: bytes,
    connection_id: int = 0,
    arrival_time: float = 0.0,
) -> ParseResult:
    raw = bytes(data)
    try:
        body, body_base, framing = _extract_client_hello_body(raw)
        sni, alpn, versions = _parse_body(body, body_base)
    except _ParseFailure as exc:
        return ParseResult(
            connection_id=int(connection_id),
            arrival_time=float(arrival_time),
            parse_status=PARSE_REJECTED,
            framing=framing if "framing" in locals() else "unknown",
            rejection_code=exc.code,
            error_offset=exc.offset,
            field_path=exc.field_path,
            detail=exc.detail,
        )
    return ParseResult(
        connection_id=int(connection_id),
        arrival_time=float(arrival_time),
        parse_status=PARSE_OK,
        framing=framing,
        sni=sni,
        alpn=tuple(alpn),
        supported_versions=tuple(versions),
    )


def _extract_client_hello_body(raw: bytes) -> Tuple[bytes, int, str]:
    if not raw:
        raise _ParseFailure(
            MALFORMED_FRAME, 0, "client_hello", "empty byte sequence"
        )

    if raw[0] == 0x16:
        framing = "tls_record"
        if len(raw) < 5:
            raise _ParseFailure(
                MALFORMED_FRAME,
                len(raw),
                "tls_record.header",
                "TLS record header is shorter than 5 bytes",
            )
        record_length = int.from_bytes(raw[3:5], "big")
        record_end = 5 + record_length
        if record_end > len(raw):
            raise _ParseFailure(
                MALFORMED_FRAME,
                3,
                "tls_record.length",
                (
                    f"record declares {record_length} bytes but only "
                    f"{len(raw) - 5} are present"
                ),
            )
        content = raw[5:record_end]
        base = 5
    else:
        content = raw
        base = 0
        framing = "raw"

    if not content:
        raise _ParseFailure(
            MALFORMED_FRAME, base, "client_hello", "record payload is empty"
        )

    if content[0] == 0x01:
        framing = "tls_handshake" if framing == "raw" else "tls_record+handshake"
        if len(content) < 4:
            raise _ParseFailure(
                MALFORMED_FRAME,
                base + len(content),
                "handshake.header",
                "handshake header is shorter than 4 bytes",
            )
        handshake_length = int.from_bytes(content[1:4], "big")
        handshake_end = 4 + handshake_length
        if handshake_end > len(content):
            raise _ParseFailure(
                MALFORMED_FRAME,
                base + 1,
                "handshake.length",
                (
                    f"ClientHello declares {handshake_length} bytes but only "
                    f"{len(content) - 4} are present"
                ),
            )
        return content[4:handshake_end], base + 4, framing

    return content, base, framing


def _parse_body(
    body: bytes, base: int
) -> Tuple[str, List[str], List[int]]:
    if len(body) < 2:
        raise _ParseFailure(
            MALFORMED_FRAME, base, "client_hello.legacy_version", "missing version"
        )
    pos = 2
    if len(body) < pos + 32:
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + len(body),
            "client_hello.random",
            "ClientHello random is shorter than 32 bytes",
        )
    pos += 32

    session_id_length = _byte_at(body, pos, "client_hello.session_id.length", base)
    pos += 1
    if pos + session_id_length > len(body):
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + pos,
            "client_hello.session_id",
            "session id length exceeds the available bytes",
        )
    pos += session_id_length

    cipher_length = _u16(
        body, pos, "client_hello.cipher_suites.length", base
    )
    cipher_offset = pos
    pos += 2
    if pos + cipher_length > len(body):
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + cipher_offset,
            "client_hello.cipher_suites.length",
            "cipher suite length exceeds the available bytes",
        )
    pos += cipher_length

    compression_length = _byte_at(
        body, pos, "client_hello.compression_methods.length", base
    )
    compression_offset = pos
    pos += 1
    if pos + compression_length > len(body):
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + compression_offset,
            "client_hello.compression_methods.length",
            "compression method length exceeds the available bytes",
        )
    pos += compression_length

    extensions_start = pos
    if pos == len(body):
        raise _ParseFailure(
            MALFORMED_NO_SNI,
            base + len(body),
            "client_hello.extensions.sni",
            "ClientHello has no extensions section and therefore no SNI",
        )

    extensions_length = _u16(
        body, pos, "client_hello.extensions.length", base
    )
    extensions_length_field = pos
    pos += 2
    if pos + extensions_length > len(body):
        raise _ParseFailure(
            MALFORMED_EXTENSION_SECTION_LENGTH,
            base + extensions_length_field,
            "client_hello.extensions.length",
            (
                f"extensions section declares {extensions_length} bytes but "
                f"only {len(body) - pos} are present"
            ),
        )
    extensions_end = pos + extensions_length

    sni: Optional[str] = None
    alpn: List[str] = []
    versions: List[int] = []
    extension_index = 0
    cursor = pos
    while cursor < extensions_end:
        remaining = extensions_end - cursor
        if remaining < 4:
            raise _ParseFailure(
                MALFORMED_EXTENSION_HEADER,
                base + cursor,
                "client_hello.extensions[]",
                (
                    f"extension header needs 4 bytes but only {remaining} "
                    "remain in the declared extensions section"
                ),
            )
        extension_type = int.from_bytes(body[cursor : cursor + 2], "big")
        extension_length_field = cursor + 2
        extension_length = int.from_bytes(
            body[extension_length_field : extension_length_field + 2], "big"
        )
        payload_start = cursor + 4
        available = extensions_end - payload_start
        field_prefix = f"client_hello.extensions[{extension_index}]"
        if extension_length > available:
            raise _ParseFailure(
                MALFORMED_EXTENSION_LENGTH,
                base + extension_length_field,
                f"{field_prefix}.length",
                (
                    f"extension type {extension_type} declares "
                    f"{extension_length} payload bytes but only {available} "
                    "remain in the extensions section"
                ),
            )
        payload_end = payload_start + extension_length
        payload = body[payload_start:payload_end]

        if extension_type == 0:
            sni = _parse_sni(payload, base + payload_start, field_prefix)
        elif extension_type == 16:
            alpn = _parse_alpn(payload, base + payload_start, field_prefix)
        elif extension_type == 43:
            versions = _parse_supported_versions(
                payload, base + payload_start, field_prefix
            )

        cursor = payload_end
        extension_index += 1

    if sni is None:
        raise _ParseFailure(
            MALFORMED_NO_SNI,
            base + extensions_end,
            "client_hello.extensions.sni",
            "SNI extension is absent or contains no host_name entry",
        )
    return sni, alpn, versions


def _byte_at(data: bytes, offset: int, field_path: str, base: int) -> int:
    if offset >= len(data):
        raise _ParseFailure(
            MALFORMED_FRAME,
            base + min(offset, len(data)),
            field_path,
            f"missing byte at offset {offset}",
        )
    return data[offset]


def _parse_sni(payload: bytes, base: int, field_prefix: str) -> Optional[str]:
    if not payload:
        return None
    if len(payload) < 2:
        raise _ParseFailure(
            MALFORMED_SNI,
            base,
            f"{field_prefix}.server_name_list_length",
            "SNI payload is shorter than its 2-byte list length",
        )
    list_length = int.from_bytes(payload[:2], "big")
    if 2 + list_length > len(payload):
        raise _ParseFailure(
            MALFORMED_SNI,
            base,
            f"{field_prefix}.server_name_list_length",
            (
                f"SNI list declares {list_length} bytes but only "
                f"{len(payload) - 2} are present"
            ),
        )
    cursor = 2
    while cursor < 2 + list_length:
        if cursor + 3 > len(payload):
            raise _ParseFailure(
                MALFORMED_SNI,
                base + cursor,
                f"{field_prefix}.server_name",
                "truncated server name header",
            )
        name_type = payload[cursor]
        name_length = int.from_bytes(payload[cursor + 1 : cursor + 3], "big")
        cursor += 3
        if cursor + name_length > len(payload):
            raise _ParseFailure(
                MALFORMED_SNI,
                base + cursor,
                f"{field_prefix}.server_name.length",
                "server name length exceeds the SNI list",
            )
        if name_type == 0:
            try:
                return payload[cursor : cursor + name_length].decode("ascii")
            except UnicodeDecodeError as exc:
                raise _ParseFailure(
                    MALFORMED_SNI,
                    base + cursor,
                    f"{field_prefix}.host_name",
                    f"host_name is not ASCII: {exc}",
                ) from exc
        cursor += name_length
    return None


def _parse_alpn(payload: bytes, base: int, field_prefix: str) -> List[str]:
    if not payload:
        return []
    if len(payload) < 2:
        raise _ParseFailure(
            MALFORMED_ALPN,
            base,
            f"{field_prefix}.protocol_name_list_length",
            "ALPN payload is shorter than its 2-byte list length",
        )
    list_length = int.from_bytes(payload[:2], "big")
    if 2 + list_length > len(payload):
        raise _ParseFailure(
            MALFORMED_ALPN,
            base,
            f"{field_prefix}.protocol_name_list_length",
            "ALPN list length exceeds the extension payload",
        )
    cursor = 2
    result: List[str] = []
    while cursor < 2 + list_length:
        if cursor + 1 > len(payload):
            raise _ParseFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{field_prefix}.protocol_name",
                "truncated ALPN protocol length",
            )
        protocol_length = payload[cursor]
        cursor += 1
        if cursor + protocol_length > len(payload):
            raise _ParseFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{field_prefix}.protocol_name.length",
                "ALPN protocol length exceeds the extension payload",
            )
        try:
            protocol = payload[
                cursor : cursor + protocol_length
            ].decode("ascii")
        except UnicodeDecodeError as exc:
            raise _ParseFailure(
                MALFORMED_ALPN,
                base + cursor,
                f"{field_prefix}.protocol_name",
                f"ALPN protocol is not ASCII: {exc}",
            ) from exc
        result.append(protocol)
        cursor += protocol_length
    return result


def _parse_supported_versions(
    payload: bytes, base: int, field_prefix: str
) -> List[int]:
    if not payload:
        return []
    declared_length = payload[0]
    if 1 + declared_length > len(payload):
        raise _ParseFailure(
            MALFORMED_SUPPORTED_VERSIONS,
            base,
            f"{field_prefix}.versions_length",
            "supported_versions length exceeds the extension payload",
        )
    if declared_length % 2:
        raise _ParseFailure(
            MALFORMED_SUPPORTED_VERSIONS,
            base,
            f"{field_prefix}.versions_length",
            "supported_versions has an odd byte count",
        )
    return [
        int.from_bytes(payload[index : index + 2], "big")
        for index in range(1, 1 + declared_length, 2)
    ]
