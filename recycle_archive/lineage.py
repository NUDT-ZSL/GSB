"""重包链追溯：版本关系、摘要缺失与基线错误回收检测。"""


def trace_lineage(conn):
    chains = []
    package_rows = conn.execute(
        "SELECT DISTINCT package_id FROM voucher_versions ORDER BY package_id"
    ).fetchall()

    for package in package_rows:
        package_id = package["package_id"]
        versions = conn.execute(
            """
            SELECT package_id, version_no, parent_version, voucher_digest,
                   header_digest, photo_digest, created_ts, inspector,
                   status, data_reclaimed
            FROM voucher_versions WHERE package_id=?
            ORDER BY version_no
            """,
            (package_id,),
        ).fetchall()

        nodes = []
        anomalies = []
        version_nos = {row["version_no"] for row in versions}

        for index, row in enumerate(versions):
            header_row = conn.execute(
                "SELECT digest FROM header_slices WHERE package_id=? AND version_no=? AND slice_no=0",
                (package_id, row["version_no"]),
            ).fetchone()
            data_rows = conn.execute(
                """
                SELECT m.digest, d.digest AS live_digest
                FROM slice_manifest m
                LEFT JOIN data_slices d ON m.digest=d.digest
                WHERE m.package_id=? AND m.version_no=? AND m.kind='data'
                """,
                (package_id, row["version_no"]),
            ).fetchall()

            expected_parent = row["version_no"] - 1 if row["version_no"] > 1 else None
            relation = "起点版本" if row["parent_version"] is None else f"父版本 v{row['parent_version']}"

            if row["parent_version"] != expected_parent:
                anomalies.append(
                    {
                        "type": "chain_break",
                        "version_no": row["version_no"],
                        "basis": f"parent_version={row['parent_version']} 与期望 {expected_parent} 不一致",
                    }
                )
            if row["parent_version"] is not None and row["parent_version"] not in version_nos:
                anomalies.append(
                    {
                        "type": "chain_break",
                        "version_no": row["version_no"],
                        "basis": f"父版本 v{row['parent_version']} 在 voucher_versions 中缺失",
                    }
                )

            if header_row is None:
                anomalies.append(
                    {
                        "type": "digest_missing",
                        "version_no": row["version_no"],
                        "basis": "header_slices 复合键 (package_id, version_no, 0) 无记录",
                    }
                )
            elif header_row["digest"] != row["header_digest"]:
                anomalies.append(
                    {
                        "type": "digest_missing",
                        "version_no": row["version_no"],
                        "basis": "头部切片实际摘要与 voucher_versions.header_digest 不一致",
                    }
                )

            missing_live = [item["digest"] for item in data_rows if item["live_digest"] is None]
            if missing_live and row["data_reclaimed"] == 0:
                anomalies.append(
                    {
                        "type": "baseline_wrongly_reclaimed",
                        "version_no": row["version_no"],
                        "basis": (
                            "版本标记为未回收，但数据切片已从 data_slices 缺失: "
                            + ",".join(missing_live)
                        ),
                    }
                )

            if row["status"] == "reclaimed" and row["data_reclaimed"] != 1:
                anomalies.append(
                    {
                        "type": "baseline_wrongly_reclaimed",
                        "version_no": row["version_no"],
                        "basis": "status=reclaimed 但 data_reclaimed 标记不为 1",
                    }
                )

            nodes.append(
                {
                    "version_no": row["version_no"],
                    "parent_version": row["parent_version"],
                    "relation": relation,
                    "created_ts": row["created_ts"],
                    "inspector": row["inspector"],
                    "status": row["status"],
                    "voucher_digest": row["voucher_digest"],
                    "header_digest": row["header_digest"],
                    "data_reclaimed": bool(row["data_reclaimed"]),
                    "data_slice_live": len(missing_live) == 0,
                    "data_reconstruction_available": len(missing_live) == 0,
                    "header_available": header_row is not None,
                }
            )

        # 起点必须是 v1，且后续版本号连续，否则标记链路断裂
        expected_sequence = list(range(1, len(versions) + 1))
        actual_sequence = [row["version_no"] for row in versions]
        if expected_sequence != actual_sequence:
            anomalies.append(
                {
                    "type": "chain_break",
                    "version_no": None,
                    "basis": f"版本序列不连续: 实际 {actual_sequence}，期望 {expected_sequence}",
                }
            )

        chains.append(
            {
                "package_id": package_id,
                "node_count": len(nodes),
                "nodes": nodes,
                "anomalies": anomalies,
                "chain_integrity": "ok" if not anomalies else "broken",
            }
        )

    return chains
