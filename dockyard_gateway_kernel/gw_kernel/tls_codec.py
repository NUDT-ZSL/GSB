"""TLS ClientHello 的确定性构造与带偏移的解析。

字节坐标约定（重要，解析器与独立比对工具共用同一约定）：
``clienthello_hex`` 编码的是完整 TLS Handshake 消息：

* 字节 ``[0]``            HandshakeType，ClientHello 固定为 ``0x01``
* 字节 ``[1..3]``         ClientHello body 长度（24 位大端）
* 字节 ``[4 ..]``         ClientHello body

所有 ``error_offset`` 都是相对该原始字节串起点的 0 基字节偏移。
解析按 RFC 5246 / RFC 8446 的结构逐层推进，第一个错误即返回。
"""

from __future__ import annotations

import re
from typing import Any

HANDSHAKE_CLIENT_HELLO = 0x01
EXT_SERVER_NAME = 0x0000
EXT_ALPN = 0x0010
EXT_SUPPORTED_VERSIONS = 0x002B

FAIL_HEX_INVALID = "CLIENTHELLO_HEX_INVALID"
FAIL_TRUNCATED = "CLIENTHELLO_TRUNCATED"
FAIL_MALFORMED = "CLIENTHELLO_MALFORMED"
FAIL_EXT_LENGTH = "EXTENSION_LENGTH_MISMATCH"
FAIL_SNI_MISSING = "SNI_MISSING"
FAIL_DOMAIN_INVALID = "SNI_DOMAIN_INVALID"

FAILURE_CATEGORY_ZH: dict[str, str] = {
    FAIL_HEX_INVALID: "十六进制内容非法",
    FAIL_TRUNCATED: "ClientHello 结构截断",
    FAIL_MALFORMED: "ClientHello 报文畸形",
    FAIL_EXT_LENGTH: "扩展长度与实际字节不符",
    FAIL_SNI_MISSING: "缺少 SNI 服务名",
    FAIL_DOMAIN_INVALID: "服务名不是合法域名形态",
}

_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def is_valid_domain(name: str | None) -> bool:
    """按主机名 LDH 规则校验：总长 <=253，标签 1..63，字母数字/连字符且不以连字符首尾。"""
    if not isinstance(name, str) or not name:
        return False
    candidate = name[:-1] if name.endswith(".") else name
    if len(candidate) > 253:
        return False
    labels = candidate.split(".")
    if len(labels) < 2 or any(not label for label in labels):
        return False
    return all(_LABEL_RE.match(label) is not None for label in labels)


def version_label(code: int) -> str:
    return {
        0x0301: "TLS 1.0",
        0x0302: "TLS 1.1",
        0x0303: "TLS 1.2",
        0x0304: "TLS 1.3",
    }.get(code, f"0x{code:04x}")


def u8(value: int) -> bytes:
    return bytes([value & 0xFF])


def u16(value: int) -> bytes:
    return (value & 0xFFFF).to_bytes(2, "big")


def u24(value: int) -> bytes:
    return (value & 0xFFFFFF).to_bytes(3, "big")


def build_sni_extension(host: str) -> bytes:
    name_bytes = host.encode("ascii")
    server_name_entry = b"\x00" + u16(len(name_bytes)) + name_bytes
    server_name_list = u16(len(server_name_entry)) + server_name_entry
    return u16(EXT_SERVER_NAME) + u16(len(server_name_list)) + server_name_list


def build_alpn_extension(protocols: list[str] | tuple[str, ...]) -> bytes:
    protocol_list = b"".join(u8(len(proto.encode("ascii"))) + proto.encode("ascii") for proto in protocols)
    data = u16(len(protocol_list)) + protocol_list
    return u16(EXT_ALPN) + u16(len(data)) + data


def build_supported_versions_extension(versions: list[int] | tuple[int, ...]) -> bytes:
    version_bytes = b"".join(u16(version) for version in versions)
    data = u8(len(version_bytes)) + version_bytes
    return u16(EXT_SUPPORTED_VERSIONS) + u16(len(data)) + data


def build_client_hello(
    *,
    sni: str | None = None,
    alpn: list[str] | tuple[str, ...] = (),
    supported_versions: list[int] | tuple[int, ...] = (0x0303, 0x0304),
    legacy_version: int = 0x0303,
    random_bytes: bytes | None = None,
    session_id: bytes = b"",
    extra_extensions: tuple[bytes, ...] = (),
    omit_extensions: tuple[str, ...] = (),
) -> bytes:
    """构造结构合法的 ClientHello Handshake 消息（确定性，无随机源）。"""
    if random_bytes is None:
        random_bytes = bytes((index * 37 + 11) & 0xFF for index in range(32))
    if len(random_bytes) != 32:
        raise ValueError("random_bytes 必须为 32 字节")

    body = u16(legacy_version) + random_bytes
    body += u8(len(session_id)) + session_id
    cipher_suites = bytes.fromhex("13011302c02fcca8")
    body += u16(len(cipher_suites)) + cipher_suites
    compression_methods = b"\x00"
    body += u8(len(compression_methods)) + compression_methods

    extensions = b""
    if sni is not None and "sni" not in omit_extensions:
        extensions += build_sni_extension(sni)
    if alpn and "alpn" not in omit_extensions:
        extensions += build_alpn_extension(alpn)
    if supported_versions and "supported_versions" not in omit_extensions:
        extensions += build_supported_versions_extension(supported_versions)
    for extension in extra_extensions:
        extensions += extension

    body += u16(len(extensions)) + extensions
    return u8(HANDSHAKE_CLIENT_HELLO) + u24(len(body)) + body


def patch_u16(raw: bytes, offset: int, value: int) -> bytes:
    mutated = bytearray(raw)
    mutated[offset:offset + 2] = u16(value)
    return bytes(mutated)


def locate_extensions(raw: bytes) -> dict[int, dict[str, int]]:
    """扫描 ClientHello 扩展区，返回 ``{扩展类型: 偏移信息}``。

    仅用于确定性造数时定点篡改长度字段；结构无法走完时返回已识别部分。
    """
    if len(raw) < 4 or raw[0] != HANDSHAKE_CLIENT_HELLO:
        return {}
    handshake_length = int.from_bytes(raw[1:4], "big")
    body_end = min(4 + handshake_length, len(raw))
    cursor = 4 + 2 + 32
    if cursor >= body_end:
        return {}
    session_id_len = raw[cursor]
    cursor += 1 + session_id_len
    if cursor + 2 > body_end:
        return {}
    cipher_suites_len = int.from_bytes(raw[cursor:cursor + 2], "big")
    cursor += 2 + cipher_suites_len
    if cursor + 1 > body_end:
        return {}
    compression_len = raw[cursor]
    cursor += 1 + compression_len
    if cursor + 2 > body_end:
        return {}
    extensions_total_len = int.from_bytes(raw[cursor:cursor + 2], "big")
    extensions_len_offset = cursor
    cursor += 2
    extensions_start = cursor
    extensions_end = min(extensions_start + extensions_total_len, body_end, len(raw))

    located: dict[int, dict[str, int]] = {}
    scan = extensions_start
    while scan + 4 <= extensions_end:
        extension_type = int.from_bytes(raw[scan:scan + 2], "big")
        extension_len = int.from_bytes(raw[scan + 2:scan + 4], "big")
        located[extension_type] = {
            "type_off": scan,
            "len_off": scan + 2,
            "data_off": scan + 4,
            "length": extension_len,
            "ext_total_len_off": extensions_len_offset,
        }
        if scan + 4 + extension_len > extensions_end:
            break
        scan += 4 + extension_len
    return located


class TlsParseError(Exception):
    def __init__(self, code: str, offset: int | None, detail: str):
        super().__init__(detail)
        self.code = code
        self.offset = offset
        self.detail = detail


def _ok_result(
    *,
    sni: str,
    sni_offset: int,
    alpn: list[str],
    versions: list[int],
    legacy_version: int,
    extensions_seen: list[int],
) -> dict[str, Any]:
    highest = max(versions) if versions else legacy_version
    return {
        "ok": True,
        "failure_code": None,
        "error_offset": None,
        "failure_reason": None,
        "sni": sni,
        "sni_name_offset": sni_offset,
        "alpn": alpn,
        "supported_versions": [f"0x{version:04x}" for version in versions],
        "legacy_version_hex": f"0x{legacy_version:04x}",
        "protocol_version_code": f"0x{highest:04x}",
        "protocol_version": version_label(highest),
        "extensions_seen": [f"0x{code:04x}" for code in extensions_seen],
    }


def parse_client_hello(raw: bytes) -> dict[str, Any]:
    """解析 ClientHello 原始字节，成功返回字段字典，失败抛出 :class:`TlsParseError`。"""
    if len(raw) < 4:
        raise TlsParseError(FAIL_TRUNCATED, 0, "Handshake 头不足 4 字节，报文截断")
    if raw[0] != HANDSHAKE_CLIENT_HELLO:
        raise TlsParseError(
            FAIL_MALFORMED, 0, f"HandshakeType=0x{raw[0]:02x}，不是 client_hello(0x01)"
        )

    handshake_length = int.from_bytes(raw[1:4], "big")
    body_end = 4 + handshake_length
    if body_end > len(raw):
        raise TlsParseError(
            FAIL_TRUNCATED,
            1,
            f"Handshake 长度字段声明 body={handshake_length} 字节，实际仅剩 {len(raw) - 4} 字节",
        )

    pos = 4

    def need(size: int, code: str, offset: int, what: str) -> None:
        if pos + size > body_end:
            raise TlsParseError(code, offset, f"{what} 越界：需要 {size} 字节，逻辑位置 {pos}，body 结束于 {body_end}")

    need(2, FAIL_TRUNCATED, pos, "legacy_version")
    legacy_version = int.from_bytes(raw[pos:pos + 2], "big")
    pos += 2

    need(32, FAIL_TRUNCATED, pos, "random")
    pos += 32

    need(1, FAIL_TRUNCATED, pos, "session_id 长度")
    session_id_len = raw[pos]
    session_len_offset = pos
    pos += 1
    if pos + session_id_len > body_end:
        raise TlsParseError(
            FAIL_TRUNCATED, session_len_offset, f"session_id 声明 {session_id_len} 字节但实际不足"
        )
    pos += session_id_len

    need(2, FAIL_TRUNCATED, pos, "cipher_suites 长度")
    cipher_suites_len = int.from_bytes(raw[pos:pos + 2], "big")
    cipher_len_offset = pos
    pos += 2
    if pos + cipher_suites_len > body_end:
        raise TlsParseError(
            FAIL_TRUNCATED, cipher_len_offset, f"cipher_suites 声明 {cipher_suites_len} 字节但实际不足"
        )
    pos += cipher_suites_len

    need(1, FAIL_TRUNCATED, pos, "compression_methods 长度")
    compression_len = raw[pos]
    compression_len_offset = pos
    pos += 1
    if pos + compression_len > body_end:
        raise TlsParseError(
            FAIL_TRUNCATED, compression_len_offset, f"compression_methods 声明 {compression_len} 字节但实际不足"
        )
    pos += compression_len

    need(2, FAIL_EXT_LENGTH, pos, "extensions 总长度")
    extensions_total_len = int.from_bytes(raw[pos:pos + 2], "big")
    extensions_len_offset = pos
    pos += 2
    extensions_start = pos
    extensions_end = extensions_start + extensions_total_len
    if extensions_end > body_end:
        raise TlsParseError(
            FAIL_EXT_LENGTH,
            extensions_len_offset,
            f"扩展总长度字段声明 {extensions_total_len} 字节，超出 ClientHello body 剩余 "
            f"{body_end - extensions_start} 字节",
        )

    sni: str | None = None
    sni_name_offset: int | None = None
    saw_sni_extension = False
    alpn: list[str] = []
    versions: list[int] = []
    extensions_seen: list[int] = []

    cursor = extensions_start
    while cursor < extensions_end:
        if cursor + 4 > extensions_end:
            raise TlsParseError(
                FAIL_EXT_LENGTH, cursor, "扩展头（type+length）不足 4 字节，扩展区残余无法构成扩展"
            )
        extension_type = int.from_bytes(raw[cursor:cursor + 2], "big")
        extension_len = int.from_bytes(raw[cursor + 2:cursor + 4], "big")
        length_field_offset = cursor + 2
        data_offset = cursor + 4
        extensions_seen.append(extension_type)

        if data_offset + extension_len > extensions_end:
            raise TlsParseError(
                FAIL_EXT_LENGTH,
                length_field_offset,
                f"扩展 type=0x{extension_type:04x} 长度字段声明 {extension_len} 字节，"
                f"超出扩展区剩余 {extensions_end - data_offset} 字节",
            )
        data_end = data_offset + extension_len

        if extension_type == EXT_SERVER_NAME:
            saw_sni_extension = True
            if extension_len < 2:
                raise TlsParseError(
                    FAIL_EXT_LENGTH, data_offset, "SNI 扩展缺少 ServerNameList 长度字段"
                )
            list_len = int.from_bytes(raw[data_offset:data_offset + 2], "big")
            list_len_offset = data_offset
            if 2 + list_len > extension_len:
                raise TlsParseError(
                    FAIL_EXT_LENGTH,
                    list_len_offset,
                    f"SNI ServerNameList 长度 {list_len} 与扩展实际字节 {extension_len - 2} 不符",
                )
            entry_cursor = data_offset + 2
            list_end = data_offset + 2 + list_len
            host_name: str | None = None
            while entry_cursor < list_end:
                if entry_cursor + 3 > list_end:
                    raise TlsParseError(
                        FAIL_EXT_LENGTH, entry_cursor, "SNI name 条目头（name_type+name_length）截断"
                    )
                name_type = raw[entry_cursor]
                name_len = int.from_bytes(raw[entry_cursor + 1:entry_cursor + 3], "big")
                name_len_offset = entry_cursor + 1
                name_offset = entry_cursor + 3
                entry_cursor = name_offset + name_len
                if entry_cursor > list_end:
                    raise TlsParseError(
                        FAIL_EXT_LENGTH, name_len_offset, f"SNI name 长度 {name_len} 超出 ServerNameList"
                    )
                if name_type == 0:
                    host_bytes = raw[name_offset:name_offset + name_len]
                    host_name = host_bytes.decode("ascii", errors="replace")
                    sni_name_offset = name_offset
                    break
            if host_name is None:
                raise TlsParseError(
                    FAIL_SNI_MISSING, list_len_offset, "SNI 扩展存在但 ServerNameList 中没有 host_name(type=0) 条目"
                )
            sni = host_name

        elif extension_type == EXT_ALPN:
            if extension_len < 2:
                raise TlsParseError(FAIL_EXT_LENGTH, data_offset, "ALPN 扩展缺少 ProtocolNameList 长度字段")
            protocol_list_len = int.from_bytes(raw[data_offset:data_offset + 2], "big")
            protocol_cursor = data_offset + 2
            protocol_end = data_offset + 2 + protocol_list_len
            while protocol_cursor < protocol_end:
                protocol_len = raw[protocol_cursor]
                protocol_cursor += 1
                protocol = raw[protocol_cursor:protocol_cursor + protocol_len].decode("ascii", errors="replace")
                protocol_cursor += protocol_len
                alpn.append(protocol)

        elif extension_type == EXT_SUPPORTED_VERSIONS:
            if extension_len < 1:
                raise TlsParseError(FAIL_EXT_LENGTH, data_offset, "supported_versions 缺少长度字段")
            versions_len = raw[data_offset]
            version_cursor = data_offset + 1
            for _ in range(versions_len // 2):
                versions.append(int.from_bytes(raw[version_cursor:version_cursor + 2], "big"))
                version_cursor += 2

        cursor = data_end

    if not saw_sni_extension or sni is None:
        raise TlsParseError(
            FAIL_SNI_MISSING,
            extensions_len_offset,
            "ClientHello 扩展区中不存在 SNI(0x0000) 扩展",
        )

    if not is_valid_domain(sni):
        raise TlsParseError(
            FAIL_DOMAIN_INVALID,
            sni_name_offset if sni_name_offset is not None else extensions_len_offset,
            f"SNI 服务名 {sni!r} 不符合合法域名形态（LDH 标签规则）",
        )

    return _ok_result(
        sni=sni,
        sni_offset=sni_name_offset if sni_name_offset is not None else extensions_len_offset,
        alpn=alpn,
        versions=versions,
        legacy_version=legacy_version,
        extensions_seen=extensions_seen,
    )


def parse_client_hello_hex(clienthello_hex: str) -> dict[str, Any]:
    """十六进制入口：任何畸形都收敛为失败记录字典，不抛异常。"""
    try:
        raw = bytes.fromhex(clienthello_hex.strip())
    except (ValueError, AttributeError):
        return {
            "ok": False,
            "failure_code": FAIL_HEX_INVALID,
            "error_offset": 0,
            "failure_reason": "ClientHello 十六进制串包含非法字符或长度为奇数",
            "sni": None,
            "alpn": [],
            "protocol_version": None,
            "protocol_version_code": None,
            "legacy_version_hex": None,
            "supported_versions": [],
            "extensions_seen": [],
        }
    try:
        return parse_client_hello(raw)
    except TlsParseError as error:
        return {
            "ok": False,
            "failure_code": error.code,
            "error_offset": error.offset,
            "failure_reason": error.detail,
            "sni": None,
            "alpn": [],
            "protocol_version": None,
            "protocol_version_code": None,
            "legacy_version_hex": None,
            "supported_versions": [],
            "extensions_seen": [],
        }
