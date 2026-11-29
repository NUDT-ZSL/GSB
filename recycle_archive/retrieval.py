"""调阅内核：复合键定位头部、按需还原数据切片并出具读取证明。"""

from .common import HEADER_SLICE_NO, sha256_hex
from .archiver import read_header_via_index


def _locate_header_key(conn, package_id, version_no):
    """首片定位：复合键 (package_id, version_no, 0) 主键等值查询。"""
    row = conn.execute(
        """
        SELECT package_id, version_no, slice_no, digest, length
        FROM header_slices
        WHERE package_id=? AND version_no=? AND slice_no=?
        """,
        (package_id, version_no, HEADER_SLICE_NO),
    ).fetchone()
    if row is None:
        return None
    return {
        "first_slice_key": [row["package_id"], row["version_no"], row["slice_no"]],
        "locate_basis": (
            "按复合键主键等值定位 header_slices(package_id, version_no, slice_no=0)，"
            "无需扫描数据切片"
        ),
        "digest": row["digest"],
        "length": row["length"],
    }


def list_versions(conn, package_id=None, start_ts=None, end_ts=None):
    """按包件号与检验时间段过滤版本，时间段作用于头部检验时刻。"""
    sql = """
        SELECT v.package_id AS package_id, v.version_no AS version_no
        FROM voucher_versions v
        WHERE 1=1
    """
    params = []
    if package_id is not None:
        sql += " AND v.package_id=?"
        params.append(package_id)
    if start_ts is not None:
        sql += " AND v.created_ts>=?"
        params.append(start_ts)
    if end_ts is not None:
        sql += " AND v.created_ts<=?"
        params.append(end_ts)
    sql += " ORDER BY v.package_id, v.version_no"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _read_data_slices(conn, package_id, version_no):
    rows = conn.execute(
        """
        SELECT m.slice_no, m.digest, m.length, d.content AS content
        FROM slice_manifest m
        LEFT JOIN data_slices d ON m.digest=d.digest
        WHERE m.package_id=? AND m.version_no=? AND m.kind='data'
        ORDER BY m.slice_no
        """,
        (package_id, version_no),
    ).fetchall()
    assembled = bytearray()
    data_listing = []
    for row in rows:
        if row["content"] is None:
            raise KeyError(
                f"数据切片已被回收且无法还原: {package_id} v{version_no} slice {row['slice_no']}"
            )
        conn.log_read(
            "data",
            package_id,
            version_no,
            row["slice_no"],
            row["digest"],
            row["length"],
        )
        assembled.extend(row["content"])
        data_listing.append(
            {
                "slice_no": row["slice_no"],
                "slice_key": [package_id, version_no, row["slice_no"]],
                "digest": row["digest"],
                "length": row["length"],
            }
        )
    return bytes(assembled), data_listing


def retrieve(conn, package_id, version_no, mode="header_only"):
    """调阅单个凭证版本。

    mode=header_only：只读头部索引切片，不触碰任何数据切片。
    mode=full：头部之后按清单顺序读取数据切片并重组照片。
    """
    conn.reset_read_log()
    location = _locate_header_key(conn, package_id, version_no)
    if location is None:
        raise KeyError(f"头部切片缺失: {package_id} v{version_no}")

    header = read_header_via_index(conn, package_id, version_no)
    result = {
        "package_id": package_id,
        "version_no": version_no,
        "mode": mode,
        "first_slice": location,
        "header_fields": header,
        "read_slices": list(conn.read_log),
    }

    if mode == "header_only":
        result["data_slices_read"] = []
        result["data_slice_read_count"] = 0
        result["no_data_slice_proof"] = (
            "本次调阅仅对 header_slices 执行复合键主键查询；read_log 中 kind=data 记录数为 0，"
            "照片等大字段所在 data_slices 未被打开"
        )
        return result

    if mode != "full":
        raise ValueError("mode 仅支持 header_only / full")

    photo, data_listing = _read_data_slices(conn, package_id, version_no)
    photo_digest = sha256_hex(photo)
    meta = conn.execute(
        "SELECT photo_digest, voucher_digest FROM voucher_versions WHERE package_id=? AND version_no=?",
        (package_id, version_no),
    ).fetchone()
    result["photo"] = {
        "byte_length": len(photo),
        "sha256": photo_digest,
        "digest_match": photo_digest == meta["photo_digest"],
    }
    result["voucher_digest"] = meta["voucher_digest"]
    result["data_slices_read"] = data_listing
    result["data_slice_read_count"] = len(data_listing)
    result["read_slices"] = list(conn.read_log)
    return result


def query(conn, package_id=None, start_ts=None, end_ts=None, mode="header_only"):
    """按包件号/时间段批量调阅。"""
    targets = list_versions(conn, package_id, start_ts, end_ts)
    results = []
    errors = []
    for item in targets:
        try:
            results.append(
                retrieve(conn, item["package_id"], item["version_no"], mode=mode)
            )
        except KeyError as exc:
            if mode != "full":
                raise
            errors.append(
                {
                    "package_id": item["package_id"],
                    "version_no": item["version_no"],
                    "error": "data_slice_unavailable",
                    "message": str(exc).strip("'"),
                }
            )
    return {"results": results, "errors": errors}
