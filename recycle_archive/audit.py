"""独立基准核对：全量扫描 raw_vouchers/raw_photo_blobs，比对调阅结果。"""

from .archiver import read_header_via_index
from .common import pack_header, settle, sha256_hex, voucher_digest
from .retrieval import retrieve


def _recalc_basis(raw):
    account = settle(raw)
    return {
        "package_id": raw["package_id"],
        "version_no": raw["version_no"],
        "net_g": account["net_g"],
        "settled_g": account["settled_g"],
        "rounding_basis": account["rounding_basis"],
    }


def baseline_audit(conn):
    """逐条扫描原始凭证，核对头部调阅命中的净重、结算重量、凭证摘要。"""
    raw_rows = conn.execute(
        "SELECT * FROM raw_vouchers ORDER BY package_id, version_no"
    ).fetchall()

    checked = 0
    first_mismatch = None

    for raw in raw_rows:
        raw = dict(raw)
        package_id = raw["package_id"]
        version_no = raw["version_no"]
        header_key = [package_id, version_no, 0]

        header = read_header_via_index(conn, package_id, version_no)
        expected = settle(raw)
        actual = settle(header)

        meta = conn.execute(
            "SELECT header_digest, photo_digest, voucher_digest, data_reclaimed FROM voucher_versions WHERE package_id=? AND version_no=?",
            (package_id, version_no),
        ).fetchone()

        photo_row = conn.execute(
            "SELECT content, sha256 FROM raw_photo_blobs WHERE blob_id=?",
            (raw["photo_blob_id"],),
        ).fetchone()
        # 独立基准：从原始凭证重新打包头部并计算摘要，不引用库存 header_digest
        independent_header_digest = sha256_hex(pack_header(raw))
        expected_voucher_digest = voucher_digest(
            independent_header_digest, photo_row["sha256"]
        )

        comparisons = (
            ("net_g", actual["net_g"], expected["net_g"], header_key),
            ("settled_g", actual["settled_g"], expected["settled_g"], header_key),
            (
                "voucher_digest",
                meta["voucher_digest"],
                expected_voucher_digest,
                header_key,
            ),
            (
                "header_digest",
                meta["header_digest"],
                independent_header_digest,
                header_key,
            ),
        )

        for field_name, actual_value, expected_value, slice_key in comparisons:
            checked += 1
            if actual_value != expected_value and first_mismatch is None:
                recalc = _recalc_basis(raw)
                first_mismatch = {
                    "package_id": package_id,
                    "version_no": version_no,
                    "field_name": field_name,
                    "expected": expected_value,
                    "actual": actual_value,
                    "involved_slice_key": slice_key,
                    "recalc_basis": recalc,
                }

        # 对未回收版本做完整数据切片重组核对，证明按需读取链路与基准一致
        if meta["data_reclaimed"] == 0:
            full = retrieve(conn, package_id, version_no, mode="full")
            if full["photo"]["sha256"] != photo_row["sha256"]:
                if first_mismatch is None:
                    first_mismatch = {
                        "package_id": package_id,
                        "version_no": version_no,
                        "field_name": "photo_digest",
                        "expected": photo_row["sha256"],
                        "actual": full["photo"]["sha256"],
                        "involved_slice_key": [
                            item["slice_key"] for item in full["data_slices_read"]
                        ],
                        "recalc_basis": _recalc_basis(raw),
                    }

    return {
        "raw_record_count": len(raw_rows),
        "field_check_count": checked,
        "result": "consistent" if first_mismatch is None else "mismatch_found",
        "first_mismatch": first_mismatch,
    }
