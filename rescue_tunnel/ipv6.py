"""IPv6 地址与前缀的规范化工具。"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass


class IPv6ParseError(ValueError):
    """输入不是合法的 IPv6 地址或前缀。"""


@dataclass(frozen=True)
class NormalizedPrefix:
    original: str
    address_expanded: str
    normalized: str
    network_expanded: str
    prefix_length: int
    host_bits_cleared: bool
    network: ipaddress.IPv6Network

    def to_dict(self) -> dict:
        return {
            "original": self.original,
            "address_expanded": self.address_expanded,
            "normalized": self.normalized,
            "network_expanded": self.network_expanded,
            "prefix_length": self.prefix_length,
            "host_bits_cleared": self.host_bits_cleared,
        }


def normalize_ipv6_prefix(value: object, default_prefix_len: int = 128) -> NormalizedPrefix:
    """展开 IPv6 文本、清除主机位，并给出规范网络前缀。

    带 ``/`` 的输入使用显式前缀长度；不带 ``/`` 的输入默认按 /128 处理。
    """

    if not isinstance(value, str) or not value.strip():
        raise IPv6ParseError("IPv6 地址为空或不是字符串")
    original = value.strip()
    if "/" in original:
        address_text, prefix_text = original.rsplit("/", 1)
        if not prefix_text.isdigit():
            raise IPv6ParseError(f"非法前缀长度: {prefix_text!r}")
        prefix_length = int(prefix_text)
    else:
        address_text = original
        prefix_length = default_prefix_len
    address_text = address_text.strip()
    if "%" in address_text:
        address_text = address_text.split("%", 1)[0]
    try:
        address = ipaddress.IPv6Address(address_text)
    except ipaddress.AddressValueError as exc:
        raise IPv6ParseError(f"非法 IPv6 地址: {address_text!r}") from exc
    if not 0 <= prefix_length <= 128:
        raise IPv6ParseError(f"IPv6 前缀长度越界: {prefix_length}")
    try:
        network = ipaddress.IPv6Network((address, prefix_length), strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError) as exc:
        raise IPv6ParseError(f"非法 IPv6 前缀: {original!r}") from exc
    return NormalizedPrefix(
        original=original,
        address_expanded=address.exploded,
        normalized=f"{network.network_address.exploded}/{prefix_length}",
        network_expanded=network.network_address.exploded,
        prefix_length=prefix_length,
        host_bits_cleared=address != network.network_address,
        network=network,
    )


def contains(prefix: NormalizedPrefix, address: ipaddress.IPv6Address) -> bool:
    return address in prefix.network


def parse_address(value: object) -> ipaddress.IPv6Address:
    normalized = normalize_ipv6_prefix(value, default_prefix_len=128)
    return ipaddress.IPv6Address(normalized.address_expanded)
