"""公共编解码与折算口径。

头部索引切片使用 struct 定长/长度前缀编码，保证可逐字段还原；
所有摘要使用 hashlib.sha256，千分口径舍入统一为四舍五入（半值向上）。
"""

import hashlib
import struct

HEADER_SLICE_NO = 0
HEADER_FIELDS = (
    "category",
    "gross_g",
    "tare_g",
    "scale_no",
    "impurity_pm",
    "moisture_pm",
    "inspector",
    "inspect_ts",
)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def pack_header(voucher):
    """把 8 个头部字段编码为头部索引切片字节串。"""
    parts = []
    for field in HEADER_FIELDS:
        value = voucher[field]
        if isinstance(value, int):
            encoded = struct.pack(">q", value)
        else:
            encoded = str(value).encode("utf-8")
        parts.append(struct.pack(">I", len(encoded)))
        parts.append(encoded)
    return b"".join(parts)


def unpack_header(blob):
    """头部切片字节串还原为字段字典，与 pack_header 对称。"""
    offset = 0
    result = {}
    int_fields = {"gross_g", "tare_g", "impurity_pm", "moisture_pm"}
    for field in HEADER_FIELDS:
        (length,) = struct.unpack_from(">I", blob, offset)
        offset += 4
        raw = blob[offset:offset + length]
        offset += length
        if field in int_fields:
            result[field] = struct.unpack(">q", raw)[0]
        else:
            result[field] = raw.decode("utf-8")
    return result


def field_digest(field_name, value):
    """逐字段摘要，用于重包差异中声明字段级复用。"""
    payload = field_name.encode("utf-8") + b"|" + str(value).encode("utf-8")
    return sha256_hex(payload)


def voucher_digest(header_digest, photo_digest):
    """整份凭证摘要：头部切片摘要与照片数据摘要组合后再哈希。"""
    payload = b"voucher|" + header_digest.encode("ascii") + b"|" + photo_digest.encode("ascii")
    return sha256_hex(payload)


def round_per_mille(weight_g, per_mille):
    """按千分率扣减：weight*per_mille/1000，四舍五入（半值向上）为整数克。

    舍入依据：整数分子加 500 再整除 1000，等价于 ROUND_HALF_UP。
    """
    numerator = weight_g * per_mille
    return (numerator + 500) // 1000


def settle(voucher):
    """净重与结算重量折算，返回逐字段账目与舍入依据。"""
    gross = int(voucher["gross_g"])
    tare = int(voucher["tare_g"])
    impurity_pm = int(voucher["impurity_pm"])
    moisture_pm = int(voucher["moisture_pm"])

    net = gross - tare
    impurity_deduction = round_per_mille(net, impurity_pm)
    after_impurity = net - impurity_deduction
    moisture_deduction = round_per_mille(after_impurity, moisture_pm)
    settled = after_impurity - moisture_deduction

    return {
        "gross_g": gross,
        "tare_g": tare,
        "net_g": net,
        "impurity_pm": impurity_pm,
        "moisture_pm": moisture_pm,
        "impurity_deduction_g": impurity_deduction,
        "moisture_deduction_g": moisture_deduction,
        "settled_g": settled,
        "rounding_basis": (
            "净重=毛重-皮重(整数克)；扣杂=round_half_up(净重*含杂率/1000)；"
            "扣水=round_half_up((净重-扣杂)*含水率/1000)；"
            "结算重量=净重-扣杂-扣水，全部以整数克输出"
        ),
    }


def iter_chunks(blob, chunk_size):
    for start in range(0, len(blob), chunk_size):
        yield blob[start:start + chunk_size]
