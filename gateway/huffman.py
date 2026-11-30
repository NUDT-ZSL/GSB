"""QPACK static Huffman codec (RFC 7541 Appendix B).

The table is stored compactly as eight hexadecimal digits for the code and
two hexadecimal digits for its bit length.  Keeping the data in one constant
also makes it easy to audit against the RFC.
"""

from __future__ import annotations

from typing import Dict


class HuffmanError(ValueError):
    pass


_DATA = (
    "00001ff80d007fffd8170fffffe21c0fffffe31c0fffffe41c0fffffe51c0fffffe61c0fffffe71c0fffffe81c00ffff"
    "ea183ffffffc1e0fffffe91c0fffffea1c3ffffffd1e0fffffeb1c0fffffec1c0fffffed1c0fffffee1c0fffffef1c0f"
    "fffff01c0ffffff11c0ffffff21c3ffffffe1e0ffffff31c0ffffff41c0ffffff51c0ffffff61c0ffffff71c0ffffff8"
    "1c0ffffff91c0ffffffa1c0ffffffb1c0000001406000003f80a000003f90a00000ffa0c00001ff90d00000015060000"
    "00f808000007fa0b000003fa0a000003fb0a000000f908000007fb0b000000fa08000000160600000017060000001806"
    "00000000050000000105000000020500000019060000001a060000001b060000001c060000001d060000001e06000000"
    "1f060000005c07000000fb0800007ffc0f000000200600000ffb0c000003fc0a00001ffa0d00000021060000005d0700"
    "00005e070000005f07000000600700000061070000006207000000630700000064070000006507000000660700000067"
    "07000000680700000069070000006a070000006b070000006c070000006d070000006e070000006f0700000070070000"
    "0071070000007207000000fc080000007307000000fd0800001ffb0d0007fff01300001ffc0d00003ffc0e0000002206"
    "00007ffd0f00000003050000002306000000040500000024060000000505000000250600000026060000002706000000"
    "060500000074070000007507000000280600000029060000002a0600000007050000002b0600000076070000002c0600"
    "0000080500000009050000002d060000007707000000780700000079070000007a070000007b0700007ffe0f000007fc"
    "0b00003ffd0e00001ffd0d0ffffffc1c000fffe614003fffd216000fffe714000fffe814003fffd316003fffd416003f"
    "ffd516007fffd917003fffd616007fffda17007fffdb17007fffdc17007fffdd17007fffde1700ffffeb18007fffdf17"
    "00ffffec1800ffffed18003fffd716007fffe01700ffffee18007fffe117007fffe217007fffe317007fffe417001fff"
    "dc15003fffd816007fffe517003fffd916007fffe617007fffe71700ffffef18003fffda16001fffdd15000fffe91400"
    "3fffdb16003fffdc16007fffe817007fffe917001fffde15007fffea17003fffdd16003fffde1600fffff018001fffdf"
    "15003fffdf16007fffeb17007fffec17001fffe015001fffe115003fffe016001fffe215007fffed17003fffe116007f"
    "ffee17007fffef17000fffea14003fffe216003fffe316003fffe416007ffff017003fffe516003fffe616007ffff117"
    "03ffffe01a03ffffe11a000fffeb140007fff113003fffe716007ffff217003fffe81601ffffec1903ffffe21a03ffff"
    "e31a03ffffe41a07ffffde1b07ffffdf1b03ffffe51a00fffff11801ffffed190007fff213001fffe31503ffffe61a07"
    "ffffe01b07ffffe11b03ffffe71a07ffffe21b00fffff218001fffe415001fffe51503ffffe81a03ffffe91a0ffffffd"
    "1c07ffffe31b07ffffe41b07ffffe51b000fffec1400fffff318000fffed14001fffe615003fffe916001fffe715001f"
    "ffe815007ffff317003fffea16003fffeb1601ffffee1901ffffef1900fffff41800fffff51803ffffea1a007ffff417"
    "03ffffeb1a07ffffe61b03ffffec1a03ffffed1a07ffffe71b07ffffe81b07ffffe91b07ffffea1b07ffffeb1b0fffff"
    "fe1c07ffffec1b07ffffed1b07ffffee1b07ffffef1b07fffff01b03ffffee1a3fffffff1e"
)


def _build_trie() -> Dict[int, Dict[int, int]]:
    if len(_DATA) != 257 * 10:
        raise RuntimeError("corrupt Huffman table")
    root: Dict[int, Dict[int, int]] = {}
    for symbol in range(257):
        start = symbol * 10
        code = int(_DATA[start : start + 8], 16)
        length = int(_DATA[start + 8 : start + 10], 16)
        node = root
        for bit_index in range(length - 1, -1, -1):
            bit = (code >> bit_index) & 1
            node = node.setdefault(bit, {})
        if 2 in node:
            raise RuntimeError("Huffman code is not prefix-free")
        node[2] = symbol
    return root


_TRIE = _build_trie()


def decode(data: bytes) -> bytes:
    """Decode a QPACK Huffman string, validating EOS padding."""

    node = _TRIE
    output = bytearray()
    bits_since_symbol = 0
    trailing_ones = 0
    for byte in data:
        for shift in range(7, -1, -1):
            bit = (byte >> shift) & 1
            bits_since_symbol += 1
            trailing_ones = trailing_ones + 1 if bit else 0
            node = node.get(bit, {})
            if not node:
                raise HuffmanError("invalid Huffman code")
            if 2 in node:
                symbol = node[2]
                if symbol == 256:
                    raise HuffmanError("EOS symbol is not permitted")
                output.append(symbol)
                node = _TRIE
                bits_since_symbol = 0
                trailing_ones = 0
    if node is not _TRIE and not (
        bits_since_symbol <= 7 and trailing_ones == bits_since_symbol
    ):
        raise HuffmanError("invalid Huffman padding")
    return bytes(output)


def encode(data: bytes) -> bytes:
    """Encode bytes with the static Huffman table.

    This helper is mainly used by vector builders and tests.  It emits the
    mandatory all-ones padding when required.
    """

    accumulator = 0
    bit_count = 0
    output = bytearray()
    for byte in data:
        start = byte * 10
        code = int(_DATA[start : start + 8], 16)
        length = int(_DATA[start + 8 : start + 10], 16)
        accumulator = (accumulator << length) | code
        bit_count += length
        while bit_count >= 8:
            bit_count -= 8
            output.append((accumulator >> bit_count) & 0xFF)
            accumulator &= (1 << bit_count) - 1
    if bit_count:
        padding = 8 - bit_count
        accumulator = (accumulator << padding) | ((1 << padding) - 1)
        output.append(accumulator & 0xFF)
    return bytes(output)
