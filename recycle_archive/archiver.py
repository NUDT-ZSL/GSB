"""切片归档内核：头部索引切片、数据切片内容寻址、版本修订与结算。"""

import json

from .common import (
    HEADER_SLICE_NO,
    field_digest,
    iter_chunks,
    pack_header,
    settle,
    sha256_hex,
    unpack_header,
    voucher_digest,
)

CHUNK_SIZE = 2048


def _load_raw_voucher(conn, package_id, version_no):
    row = conn.execute(
        "SELECT * FROM raw_vouchers WHERE package_id=? AND version_no=?",
        (package_id, version_no),
    ).fetchone()
    if row is None:
        raise KeyError(f"原始凭证不存在: {package_id} v{version_no}")
    return dict(row)


def _load_photo(conn, blob_id):
    row = conn.execute(
        "SELECT content, sha256 FROM raw_photo_blobs WHERE blob_id=?",
        (blob_id,),
    ).fetchone()
    return row["content"], row["sha256"]


def _upsert_data_slice(conn, digest, content):
    """内容寻址写入：相同摘要只存一份，引用计数按清单行数累加。"""
    existing = conn.execute(
        "SELECT digest FROM data_slices WHERE digest=?", (digest,)
    ).fetchone()
    if existing is None:
        conn.execute(
            "INSERT INTO data_slices(digest, content, length, refcount) VALUES (?, ?, ?, 1)",
            (digest, content, len(content)),
        )
    else:
        conn.execute(
            "UPDATE data_slices SET refcount=refcount+1 WHERE digest=?",
            (digest,),
        )


def _version_exists(conn, package_id, version_no):
    return conn.execute(
        "SELECT 1 FROM voucher_versions WHERE package_id=? AND version_no=?",
        (package_id, version_no),
    ).fetchone() is not None


def write_voucher(conn, voucher, photo, parent_version=None):
    """归档一个凭证版本，返回切片清单与摘要信息。

    复合键：(package_id, version_no, slice_no)。
    头部固定占用 slice_no=0；数据切片从 slice_no=1 起编号。
    """
    package_id = voucher["package_id"]
    version_no = voucher["version_no"]

    if _version_exists(conn, package_id, version_no):
        return None

    header_blob = pack_header(voucher)
    header_digest = sha256_hex(header_blob)
    conn.execute(
        """
        INSERT INTO header_slices(package_id, version_no, slice_no,
                                  content, length, digest, packed_digest)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            package_id,
            version_no,
            HEADER_SLICE_NO,
            header_blob,
            len(header_blob),
            header_digest,
            header_digest,
        ),
    )
    conn.execute(
        """
        INSERT INTO slice_manifest(package_id, version_no, slice_no,
                                   kind, digest, length)
        VALUES (?, ?, ?, 'header', ?, ?)
        """,
        (package_id, version_no, HEADER_SLICE_NO, header_digest, len(header_blob)),
    )

    slice_listing = [
        {
            "slice_no": HEADER_SLICE_NO,
            "kind": "header",
            "slice_key": [package_id, version_no, HEADER_SLICE_NO],
            "length": len(header_blob),
            "digest": header_digest,
        }
    ]

    photo_digest = sha256_hex(photo)
    slice_no = HEADER_SLICE_NO
    for chunk in iter_chunks(photo, CHUNK_SIZE):
        slice_no += 1
        chunk_digest = sha256_hex(chunk)
        _upsert_data_slice(conn, chunk_digest, chunk)
        conn.execute(
            """
            INSERT INTO slice_manifest(package_id, version_no, slice_no,
                                       kind, digest, length)
            VALUES (?, ?, ?, 'data', ?, ?)
            """,
            (package_id, version_no, slice_no, chunk_digest, len(chunk)),
        )
        slice_listing.append(
            {
                "slice_no": slice_no,
                "kind": "data",
                "slice_key": [package_id, version_no, slice_no],
                "length": len(chunk),
                "digest": chunk_digest,
            }
        )

    whole_digest = voucher_digest(header_digest, photo_digest)
    conn.execute(
        """
        INSERT INTO voucher_versions(package_id, version_no, parent_version,
                                     voucher_digest, header_digest, photo_digest,
                                     created_ts, inspector, status, data_reclaimed)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', 0)
        """,
        (
            package_id,
            version_no,
            parent_version,
            whole_digest,
            header_digest,
            photo_digest,
            voucher["inspect_ts"],
            voucher["inspector"],
        ),
    )

    # 同包件旧版本置为 superseded，基线保留不覆盖
    conn.execute(
        """
        UPDATE voucher_versions SET status='superseded'
        WHERE package_id=? AND version_no<>? AND status='active'
        """,
        (package_id, version_no),
    )

    _write_field_digests(conn, voucher, parent_version)

    return {
        "package_id": package_id,
        "version_no": version_no,
        "header_digest": header_digest,
        "photo_digest": photo_digest,
        "voucher_digest": whole_digest,
        "slices": slice_listing,
    }


def _write_field_digests(conn, voucher, parent_version):
    parent = None
    if parent_version is not None:
        parent = _load_raw_voucher(conn, voucher["package_id"], parent_version)

    header_fields = (
        "category",
        "gross_g",
        "tare_g",
        "scale_no",
        "impurity_pm",
        "moisture_pm",
        "inspector",
        "inspect_ts",
    )
    for field in header_fields:
        digest = field_digest(field, voucher[field])
        reused_from = None
        if parent is not None and str(parent[field]) == str(voucher[field]):
            reused_from = parent_version
        conn.execute(
            """
            INSERT INTO field_digests(package_id, version_no, field_name,
                                      digest, reused_from_version)
            VALUES (?, ?, ?, ?, ?)
            """,
            (voucher["package_id"], voucher["version_no"], field, digest, reused_from),
        )


def _mark_event_applied(conn, package_id, version_no):
    conn.execute(
        "UPDATE events SET applied=1 WHERE package_id=? AND version_no=?",
        (package_id, version_no),
    )


def archive_pending_creates(conn):
    """处理所有未应用的 create 事件（可反复运行，已归档版本自动跳过）。"""
    rows = conn.execute(
        "SELECT package_id, version_no FROM events WHERE event_type='create' AND applied=0 ORDER BY seq"
    ).fetchall()
    results = []
    for row in rows:
        voucher = _load_raw_voucher(conn, row["package_id"], row["version_no"])
        photo, _ = _load_photo(conn, voucher["photo_blob_id"])
        archived = write_voucher(conn, voucher, photo, parent_version=None)
        _mark_event_applied(conn, voucher["package_id"], voucher["version_no"])
        if archived is not None:
            results.append(archived)
    conn.commit()
    return results


def read_header_via_index(conn, package_id, version_no):
    """通过复合键定位头部索引切片并还原字段，同时记录一次 header 读取。"""
    row = conn.execute(
        """
        SELECT content, digest, length FROM header_slices
        WHERE package_id=? AND version_no=? AND slice_no=?
        """,
        (package_id, version_no, HEADER_SLICE_NO),
    ).fetchone()
    if row is None:
        raise KeyError(f"头部切片缺失: {package_id} v{version_no}")
    conn.log_read("header", package_id, version_no, HEADER_SLICE_NO,
                  row["digest"], row["length"])
    return unpack_header(row["content"])


def settlement_accounts(conn):
    """逐包逐版重量账目，字段全部取自头部索引切片。"""
    conn.reset_read_log()
    versions = conn.execute(
        "SELECT package_id, version_no FROM voucher_versions ORDER BY package_id, version_no"
    ).fetchall()
    accounts = []
    header_key_sources = {}
    for version in versions:
        package_id = version["package_id"]
        version_no = version["version_no"]
        header_key = [package_id, version_no, HEADER_SLICE_NO]
        header = read_header_via_index(conn, package_id, version_no)
        account = settle(header)
        account["package_id"] = package_id
        account["version_no"] = version_no
        account["field_sources"] = {
            field: {"slice_key": header_key, "slice_kind": "header"}
            for field in (
                "category",
                "gross_g",
                "tare_g",
                "scale_no",
                "impurity_pm",
                "moisture_pm",
                "inspector",
                "inspect_ts",
            )
        }
        accounts.append(account)
        header_key_sources[f"{package_id}#v{version_no}"] = header_key
    return accounts


def _diff_entry(field_name, old_value, new_value, old_digest, new_digest, reused):
    return {
        "field": field_name,
        "old_value": old_value,
        "new_value": new_value,
        "changed": old_value != new_value,
        "old_digest": old_digest,
        "new_digest": new_digest,
        "reused_old_digest": reused,
    }


def process_repack_events(conn):
    """接收退回重包事件：新版本以旧版本为基线归档，并产出逐字段差异。"""
    rows = conn.execute(
        "SELECT package_id, version_no FROM events WHERE event_type='repack' AND applied=0 ORDER BY seq"
    ).fetchall()
    diffs = []
    for row in rows:
        package_id = row["package_id"]
        version_no = row["version_no"]
        parent_no = version_no - 1

        new_voucher = _load_raw_voucher(conn, package_id, version_no)
        new_photo, new_photo_digest = _load_photo(conn, new_voucher["photo_blob_id"])
        archived = write_voucher(conn, new_voucher, new_photo, parent_version=parent_no)
        _mark_event_applied(conn, package_id, version_no)
        if archived is None:
            continue

        parent_voucher = _load_raw_voucher(conn, package_id, parent_no)
        parent_meta = conn.execute(
            "SELECT * FROM voucher_versions WHERE package_id=? AND version_no=?",
            (package_id, parent_no),
        ).fetchone()
        parent_account = settle(parent_voucher)
        new_account = settle(new_voucher)

        field_diff = []
        for field in ("impurity_pm", "moisture_pm"):
            reused = str(parent_voucher[field]) == str(new_voucher[field])
            field_diff.append(
                _diff_entry(
                    field,
                    parent_voucher[field],
                    new_voucher[field],
                    field_digest(field, parent_voucher[field]),
                    field_digest(field, new_voucher[field]),
                    reused,
                )
            )

        for field in ("net_g", "settled_g"):
            field_diff.append(
                _diff_entry(
                    field,
                    parent_account[field],
                    new_account[field],
                    sha256_hex(f"{field}|{parent_account[field]}".encode()),
                    sha256_hex(f"{field}|{new_account[field]}".encode()),
                    parent_account[field] == new_account[field],
                )
            )

        photo_reused = parent_meta["photo_digest"] == new_photo_digest
        field_diff.append(
            _diff_entry(
                "voucher_digest",
                parent_meta["voucher_digest"],
                archived["voucher_digest"],
                parent_meta["voucher_digest"],
                archived["voucher_digest"],
                parent_meta["voucher_digest"] == archived["voucher_digest"],
            )
        )

        reused_fields = [
            item["field"] for item in field_diff if item["reused_old_digest"]
        ]
        diffs.append(
            {
                "package_id": package_id,
                "baseline_version": parent_no,
                "new_version": version_no,
                "header_digest_reused": parent_meta["header_digest"]
                == archived["header_digest"],
                "photo_digest_reused": photo_reused,
                "reused_field_digests": reused_fields,
                "field_diffs": field_diff,
            }
        )
    conn.commit()
    return diffs


def slice_listing_all(conn):
    """输出每包每版凭证的切片清单（序号、类型、长度、摘要、复合键）。"""
    rows = conn.execute(
        """
        SELECT package_id, version_no, slice_no, kind, digest, length
        FROM slice_manifest
        ORDER BY package_id, version_no, slice_no
        """
    ).fetchall()
    grouped = {}
    for row in rows:
        key = f"{row['package_id']}#v{row['version_no']}"
        grouped.setdefault(key, []).append(
            {
                "slice_no": row["slice_no"],
                "kind": row["kind"],
                "slice_key": [row["package_id"], row["version_no"], row["slice_no"]],
                "length": row["length"],
                "digest": row["digest"],
            }
        )
    return grouped
