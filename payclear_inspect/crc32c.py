"""CRC32C（Castagnoli，反射多项式 0x82F63B78，初值/异或输出均为 0xFFFFFFFF）。

标准库 ``zlib.crc32`` 使用的是 CRC-32/ISO-HDLC 多项式，无法用于 CRC32C，
因此这里用查表法实现一份自包含、跨 Python 版本结果一致的 CRC32C。
校验向量：crc32c(b"123456789") == 0xE3069283（RFC 3720 附录 B.4）。
"""

# Castagnoli 正常多项式为 0x1EDC6F41；字节级反射查表使用其位反转形式。
_REFLECTED_POLY = 0x82F63B78


def _build_table():
    table = []
    for index in range(256):
        crc = index
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ _REFLECTED_POLY
            else:
                crc >>= 1
        table.append(crc)
    return table


_TABLE = tuple(_build_table())


def crc32c(data, crc=0):
    """计算（或续算）CRC32C。

    Args:
        data: ``bytes``/``bytearray`` 等支持按字节迭代的数据。
        crc: 上一段数据的返回值，用于分段续算；默认 0。

    Returns:
        0..2**32-1 之间的无符号 32 位校验值。
    """
    crc ^= 0xFFFFFFFF
    table = _TABLE
    for byte in data:
        crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def crc32c_file(path, block_size=65536):
    """流式计算整个文件的 CRC32C，避免大文件一次性读入内存。"""
    crc = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(block_size)
            if not chunk:
                break
            crc = crc32c(chunk, crc)
    return crc
