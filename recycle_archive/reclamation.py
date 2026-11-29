"""旧版本回收：保留期 + 同包件保留版本数双判定，引用计数归零即释放。"""

from datetime import datetime


def _parse_ts(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")


def classify_versions(conn, now_ts, retention_days, keep_last):
    """标记每个版本的保护状态与可回收判定依据。

    保护集合：同包件最新 keep_last 个版本（追溯链保护）以及任何 active 版本。
    可回收：不在保护集合，且形成时刻早于 now-retention_days，数据尚未回收。
    """
    now = _parse_ts(now_ts)
    packages = conn.execute(
        "SELECT DISTINCT package_id FROM voucher_versions ORDER BY package_id"
    ).fetchall()
    classified = []
    for package in packages:
        package_id = package["package_id"]
        versions = conn.execute(
            """
            SELECT package_id, version_no, parent_version, created_ts,
                   inspector, status, data_reclaimed
            FROM voucher_versions WHERE package_id=?
            ORDER BY version_no
            """,
            (package_id,),
        ).fetchall()
        protected_nos = {row["version_no"] for row in versions[-keep_last:]}
        for row in versions:
            age_days = (now - _parse_ts(row["created_ts"])).total_seconds() / 86400.0
            protected = (
                row["version_no"] in protected_nos
                or row["status"] == "active"
            )
            eligible = (
                not protected
                and age_days >= retention_days
                and row["data_reclaimed"] == 0
            )
            classified.append(
                {
                    "package_id": package_id,
                    "version_no": row["version_no"],
                    "status": row["status"],
                    "age_days": round(age_days, 3),
                    "protected_by_chain": row["version_no"] in protected_nos,
                    "protected": protected,
                    "eligible_for_reclaim": eligible,
                    "decision_basis": (
                        "受追溯链/active 保护，禁止回收"
                        if protected
                        else (
                            f"年龄 {round(age_days, 3)} 天 >= 保留期 {retention_days} 天，可回收"
                            if age_days >= retention_days
                            else f"年龄 {round(age_days, 3)} 天 < 保留期 {retention_days} 天，继续保留"
                        )
                    ),
                }
            )
    return classified


def run_gc(conn, now_ts, retention_days, keep_last, run_ts):
    """执行回收：递减数据切片引用计数，归零切片删除并累计释放字节。

    头部索引切片始终保留，保证历史重量/质检字段仍可按复合键调阅。
    """
    classified = classify_versions(conn, now_ts, retention_days, keep_last)
    targets = [
        item
        for item in classified
        if item["eligible_for_reclaim"]
    ]

    released_bytes = 0
    released_slices = 0
    reclaimed = []

    for target in targets:
        package_id = target["package_id"]
        version_no = target["version_no"]

        data_rows = conn.execute(
            """
            SELECT digest, length FROM slice_manifest
            WHERE package_id=? AND version_no=? AND kind='data'
            """,
            (package_id, version_no),
        ).fetchall()

        version_freed = 0
        for row in data_rows:
            slice_row = conn.execute(
                "SELECT refcount, length FROM data_slices WHERE digest=?",
                (row["digest"],),
            ).fetchone()
            if slice_row is None:
                continue
            new_refcount = slice_row["refcount"] - 1
            if new_refcount < 0:
                raise RuntimeError(
                    f"引用计数出现负值: digest={row['digest']}"
                )
            if new_refcount == 0:
                conn.execute(
                    "DELETE FROM data_slices WHERE digest=?", (row["digest"],)
                )
                released_bytes += slice_row["length"]
                version_freed += slice_row["length"]
                released_slices += 1
            else:
                conn.execute(
                    "UPDATE data_slices SET refcount=? WHERE digest=?",
                    (new_refcount, row["digest"]),
                )

        conn.execute(
            """
            UPDATE voucher_versions
            SET data_reclaimed=1, status='reclaimed'
            WHERE package_id=? AND version_no=?
            """,
            (package_id, version_no),
        )
        reclaimed.append(
            {
                "package_id": package_id,
                "version_no": version_no,
                "released_bytes": version_freed,
            }
        )

    conn.execute(
        """
        INSERT INTO gc_runs(run_ts, retention_days, keep_last,
                            released_bytes, released_slices, reclaimed_versions)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            run_ts,
            retention_days,
            keep_last,
            released_bytes,
            released_slices,
            str(reclaimed),
        ),
    )
    conn.commit()

    return {
        "now_ts": now_ts,
        "retention_days": retention_days,
        "keep_last": keep_last,
        "classification": classified,
        "reclaimed_versions": reclaimed,
        "released_slices": released_slices,
        "released_bytes": released_bytes,
    }
