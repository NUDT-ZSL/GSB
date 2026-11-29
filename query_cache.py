"""本地读缓存：规范化查询键、依赖索引、精确失效与容量淘汰。"""

import json

from db import source_query


def make_cache_key(building, facility_type, time_start, time_end):
    return f"{building}|{facility_type}|{time_start:06d}|{time_end:06d}"


def parse_cache_key(cache_key):
    building, facility_type, start_text, end_text = cache_key.split("|")
    return building, facility_type, int(start_text), int(end_text)


def serialize_result(rows):
    return json.dumps(rows, ensure_ascii=False, sort_keys=True)


def deserialize_result(result_json):
    return json.loads(result_json)


class QueryCache:
    def __init__(self, conn, capacity):
        self.conn = conn
        self.capacity = capacity

    def size(self):
        row = self.conn.execute("SELECT COUNT(*) AS cnt FROM cache_entry").fetchone()
        return row["cnt"]

    def get_entry(self, cache_key):
        row = self.conn.execute(
            "SELECT * FROM cache_entry WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row is None:
            return None
        return {
            "cache_key": row["cache_key"],
            "building": row["building"],
            "facility_type": row["facility_type"],
            "time_start": row["time_start"],
            "time_end": row["time_end"],
            "rows": deserialize_result(row["result_json"]),
            "access_count": row["access_count"],
            "created_at": row["created_at"],
            "last_access_at": row["last_access_at"],
        }

    def list_keys(self):
        rows = self.conn.execute(
            "SELECT cache_key FROM cache_entry ORDER BY cache_key"
        ).fetchall()
        return [row["cache_key"] for row in rows]

    def get_or_load(self, building, facility_type, time_start, time_end, request_time):
        cache_key = make_cache_key(building, facility_type, time_start, time_end)
        existing = self.get_entry(cache_key)
        if existing is not None:
            self.conn.execute(
                """UPDATE cache_entry
                   SET access_count = access_count + 1, last_access_at = ?
                   WHERE cache_key = ?""",
                (request_time, cache_key),
            )
            self.conn.commit()
            return {
                "source": "hit",
                "cache_key": cache_key,
                "rows": existing["rows"],
            }

        rows = source_query(
            self.conn, building, facility_type, time_start, time_end
        )
        self._insert_entry(
            cache_key,
            building,
            facility_type,
            time_start,
            time_end,
            rows,
            request_time,
        )
        return {"source": "source", "cache_key": cache_key, "rows": rows}

    def _insert_entry(
        self,
        cache_key,
        building,
        facility_type,
        time_start,
        time_end,
        rows,
        request_time,
    ):
        self.conn.execute(
            """INSERT INTO cache_entry(cache_key, building, facility_type, time_start,
                                       time_end, result_json, access_count,
                                       created_at, last_access_at)
               VALUES(?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (
                cache_key,
                building,
                facility_type,
                time_start,
                time_end,
                serialize_result(rows),
                request_time,
                request_time,
            ),
        )
        ticket_ids = sorted({row["ticket_id"] for row in rows})
        self.conn.executemany(
            "INSERT OR IGNORE INTO cache_dep_ticket(cache_key, ticket_id) VALUES(?, ?)",
            [(cache_key, ticket_id) for ticket_id in ticket_ids],
        )
        facility_versions = sorted(
            {(row["facility_id"], row["ledger_version"]) for row in rows}
        )
        self.conn.executemany(
            """INSERT OR IGNORE INTO cache_dep_facility(cache_key, facility_id, ledger_version)
               VALUES(?, ?, ?)""",
            [
                (cache_key, facility_id, ledger_version)
                for facility_id, ledger_version in facility_versions
            ],
        )
        self.conn.commit()
        self._evict_if_needed(request_time)

    def _evict_if_needed(self, request_time):
        while self.size() > self.capacity:
            victim = self.conn.execute(
                """SELECT cache_key, access_count, last_access_at
                   FROM cache_entry
                   ORDER BY access_count ASC, last_access_at ASC, cache_key ASC
                   LIMIT 1"""
            ).fetchone()
            self._delete_entry(victim["cache_key"])
            self.conn.execute(
                """INSERT INTO eviction_log(cache_key, access_count,
                                            last_access_at, evicted_at)
                   VALUES(?, ?, ?, ?)""",
                (
                    victim["cache_key"],
                    victim["access_count"],
                    victim["last_access_at"],
                    request_time,
                ),
            )
            self.conn.commit()

    def _delete_entry(self, cache_key):
        self.conn.execute(
            "DELETE FROM cache_dep_ticket WHERE cache_key = ?", (cache_key,)
        )
        self.conn.execute(
            "DELETE FROM cache_dep_facility WHERE cache_key = ?", (cache_key,)
        )
        self.conn.execute(
            "DELETE FROM cache_entry WHERE cache_key = ?", (cache_key,)
        )

    def invalidate_by_ticket(self, event):
        affected = [
            row["cache_key"]
            for row in self.conn.execute(
                """SELECT DISTINCT cache_key FROM cache_dep_ticket
                   WHERE ticket_id = ? ORDER BY cache_key""",
                (event["ticket_id"],),
            ).fetchall()
        ]
        for cache_key in affected:
            self._delete_entry(cache_key)
            self.conn.execute(
                """INSERT INTO invalidation_log(event_id, reason, cache_key,
                                                ref_value, event_time)
                   VALUES(?, 'ticket_status', ?, ?, ?)""",
                (event["event_id"], cache_key, event["ticket_id"], event["event_time"]),
            )
        self.conn.commit()
        return affected

    def invalidate_by_facility(self, event):
        affected = [
            row["cache_key"]
            for row in self.conn.execute(
                """SELECT DISTINCT cache_key FROM cache_dep_facility
                   WHERE facility_id = ? AND ledger_version = ?
                   ORDER BY cache_key""",
                (event["facility_id"], event["old_version"]),
            ).fetchall()
        ]
        for cache_key in affected:
            self._delete_entry(cache_key)
            self.conn.execute(
                """INSERT INTO invalidation_log(event_id, reason, cache_key,
                                                ref_value, event_time)
                   VALUES(?, 'facility_ledger', ?, ?, ?)""",
                (
                    event["event_id"],
                    cache_key,
                    f"{event['facility_id']}@v{event['old_version']}",
                    event["event_time"],
                ),
            )
        self.conn.commit()
        return affected

    def ticket_index_keys(self, ticket_id):
        return [
            row["cache_key"]
            for row in self.conn.execute(
                "SELECT cache_key FROM cache_dep_ticket WHERE ticket_id = ? ORDER BY cache_key",
                (ticket_id,),
            ).fetchall()
        ]

    def facility_index_keys(self, facility_id, ledger_version):
        return [
            row["cache_key"]
            for row in self.conn.execute(
                """SELECT cache_key FROM cache_dep_facility
                   WHERE facility_id = ? AND ledger_version = ?
                   ORDER BY cache_key""",
                (facility_id, ledger_version),
            ).fetchall()
        ]

    def dependencies_for(self, cache_key):
        ticket_ids = [
            row["ticket_id"]
            for row in self.conn.execute(
                "SELECT ticket_id FROM cache_dep_ticket WHERE cache_key = ? ORDER BY ticket_id",
                (cache_key,),
            ).fetchall()
        ]
        facilities = [
            (row["facility_id"], row["ledger_version"])
            for row in self.conn.execute(
                """SELECT facility_id, ledger_version FROM cache_dep_facility
                   WHERE cache_key = ?
                   ORDER BY facility_id, ledger_version""",
                (cache_key,),
            ).fetchall()
        ]
        return ticket_ids, facilities


def brute_force_ticket_keys(active_rows_by_key, ticket_id):
    keys = set()
    for cache_key, rows in active_rows_by_key.items():
        if any(row["ticket_id"] == ticket_id for row in rows):
            keys.add(cache_key)
    return keys


def brute_force_facility_keys(active_rows_by_key, facility_id, old_version):
    keys = set()
    for cache_key, rows in active_rows_by_key.items():
        if any(
            row["facility_id"] == facility_id
            and row["ledger_version"] == old_version
            for row in rows
        ):
            keys.add(cache_key)
    return keys


def record_stat(conn, building, facility_type, source):
    conn.execute(
        """INSERT INTO query_stat(building, facility_type, source, request_count)
           VALUES(?, ?, ?, 1)
           ON CONFLICT(building, facility_type, source)
           DO UPDATE SET request_count = request_count + 1""",
        (building, facility_type, source),
    )
    conn.commit()


def stats_by_dimension(conn):
    rows = conn.execute(
        """SELECT building, facility_type, source, request_count
           FROM query_stat
           ORDER BY building, facility_type, source"""
    ).fetchall()
    return [dict(row) for row in rows]


def invalidation_summary(conn):
    rows = conn.execute(
        """SELECT reason, COUNT(*) AS cnt
           FROM invalidation_log GROUP BY reason ORDER BY reason"""
    ).fetchall()
    return {row["reason"]: row["cnt"] for row in rows}


def eviction_count(conn):
    row = conn.execute("SELECT COUNT(*) AS cnt FROM eviction_log").fetchone()
    return row["cnt"]


def snapshot_active_rows(cache):
    return {
        cache_key: cache.get_entry(cache_key)["rows"]
        for cache_key in cache.list_keys()
    }


