"""可复原存储账目：现存版本、零引用切片、释放字节、引用计数非负校验。"""


def storage_account(conn):
    data_stats = conn.execute(
        """
        SELECT
            COUNT(*) AS live_slices,
            COALESCE(SUM(length), 0) AS live_bytes,
            SUM(CASE WHEN refcount<0 THEN 1 ELSE 0 END) AS negative_refs,
            MIN(refcount) AS min_refcount
        FROM data_slices
        """
    ).fetchone()

    zero_ref_live = conn.execute(
        "SELECT COUNT(*) AS c FROM data_slices WHERE refcount=0"
    ).fetchone()["c"]

    gc_total = conn.execute(
        "SELECT COALESCE(SUM(released_bytes),0) AS bytes, COALESCE(SUM(released_slices),0) AS slices FROM gc_runs"
    ).fetchone()

    package_versions = []
    packages = conn.execute(
        "SELECT DISTINCT package_id FROM voucher_versions ORDER BY package_id"
    ).fetchall()
    for package in packages:
        rows = conn.execute(
            """
            SELECT version_no, status, data_reclaimed, created_ts
            FROM voucher_versions WHERE package_id=? ORDER BY version_no
            """,
            (package["package_id"],),
        ).fetchall()
        package_versions.append(
            {
                "package_id": package["package_id"],
                "versions": [
                    {
                        "version_no": row["version_no"],
                        "status": row["status"],
                        "data_reclaimed": bool(row["data_reclaimed"]),
                        "created_ts": row["created_ts"],
                    }
                    for row in rows
                ],
            }
        )

    # 清单中仍指向已删除切片的数量，只允许出现在 data_reclaimed=1 的版本上
    dangling = conn.execute(
        """
        SELECT COUNT(*) AS c
        FROM slice_manifest m
        JOIN voucher_versions v
          ON m.package_id=v.package_id AND m.version_no=v.version_no
        LEFT JOIN data_slices d ON m.digest=d.digest
        WHERE m.kind='data' AND d.digest IS NULL AND v.data_reclaimed=0
        """
    ).fetchone()["c"]

    refcount_non_negative = (
        data_stats["negative_refs"] in (None, 0)
        and (data_stats["min_refcount"] is None or data_stats["min_refcount"] >= 0)
    )

    return {
        "packages": package_versions,
        "live_data_slices": data_stats["live_slices"],
        "live_data_bytes": data_stats["live_bytes"],
        "zero_reference_live_slices": zero_ref_live,
        "released_slices_total": gc_total["slices"],
        "released_bytes_total": gc_total["bytes"],
        "refcount_non_negative": refcount_non_negative,
        "dangling_manifest_on_unreclaimed": dangling,
        "persistence_note": (
            "全部状态已持久化于 SQLite；重新打开数据库即可继续核对，"
            "未回收版本无需重新切分"
        ),
    }
