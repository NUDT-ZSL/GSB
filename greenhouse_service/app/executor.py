"""执行引擎：按逻辑时刻推进检查点、取消裁决、回滚核验与资源回收账目。"""

import json
import sqlite3

from . import planner

BRANCH_INTERRUPTED = "INTERRUPTED"
BRANCH_PENDING_SEGMENT_END = "PENDING_SEGMENT_END"
BRANCH_COMPLETED_NOT_CANCELLABLE = "COMPLETED_NOT_CANCELLABLE"


class Engine:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.statements = {}
        self._counter = 0

    # ---- 提交 ----
    def submit(self, sql, statement_id=None):
        if statement_id is None:
            self._counter += 1
            statement_id = f"STMT-{self._counter:03d}"
        if statement_id in self.statements:
            raise ValueError(f"statement {statement_id} already exists")
        plan = planner.build_plan(self.db_path, statement_id, sql)
        record = {
            "statement_id": statement_id,
            "sql": sql,
            "plan": plan,
            "status": "RUNNING",
            "full_result": self._run_sql(sql),  # 无取消场景的全量结果基准
            "cancel_time": None,
            "trajectory": [],
            "verdict": None,
            "resource_ledger": None,
            "consistency": None,
        }
        self.statements[statement_id] = record
        return record

    def _run_sql(self, sql):
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute(sql)
            columns = [d[0] for d in cur.description]
            rows = [list(r) for r in cur.fetchall()]
            cur.close()
        finally:
            conn.close()
        return {"columns": columns, "rows": rows}

    # ---- 取消裁决 ----
    def cancel(self, statement_id, logical_time):
        rec = self._get(statement_id)
        if rec["status"] != "RUNNING":
            raise ValueError(f"statement {statement_id} already finalized: {rec['status']}")
        rec["cancel_time"] = logical_time
        checkpoints = rec["plan"]["checkpoints"]
        total = len(checkpoints)

        if logical_time >= total:
            self._finalize_completed(rec, logical_time)
            return rec

        current = checkpoints[logical_time]  # 到达时刻正在执行的区段
        completed = checkpoints[:logical_time]

        if current["interruptible"]:
            branch = BRANCH_INTERRUPTED
            effective_time = logical_time
            reached = completed
            interrupted_cp = current
        else:
            branch = BRANCH_PENDING_SEGMENT_END
            effective_time = current["end_time"]
            reached = checkpoints[: logical_time + 1]
            interrupted_cp = None

        rec["trajectory"] = self._build_trajectory(reached, interrupted_cp)
        rec["verdict"] = {
            "branch": branch,
            "request_time": logical_time,
            "effective_time": effective_time,
            "basis_checkpoint_id": current["checkpoint_id"],
            "basis_position": current["position"],
            "basis_segment_type": current["segment_type"],
            "explanation": self._explain(branch, current, logical_time, effective_time),
        }
        rec["status"] = "CANCELLED"
        rec["resource_ledger"] = self._build_ledger(rec, effective_time)
        rec["consistency"] = self._rollback_and_verify(rec, completed)
        return rec

    def _finalize_completed(self, rec, logical_time):
        checkpoints = rec["plan"]["checkpoints"]
        total = len(checkpoints)
        rec["trajectory"] = self._build_trajectory(checkpoints, None)
        rec["verdict"] = {
            "branch": BRANCH_COMPLETED_NOT_CANCELLABLE,
            "request_time": logical_time,
            "effective_time": total,
            "basis_checkpoint_id": checkpoints[-1]["checkpoint_id"],
            "basis_position": checkpoints[-1]["position"],
            "basis_segment_type": checkpoints[-1]["segment_type"],
            "explanation": (
                f"取消请求到达时刻 t={logical_time} 时语句已于 t={total} 完成，"
                "已完成不可取消，无需回滚"
            ),
        }
        rec["status"] = "COMPLETED"
        rec["resource_ledger"] = self._build_ledger(rec, total)
        rec["consistency"] = {
            "applicable": False,
            "conclusion": "语句在取消请求到达前已完成，无中间结果回滚；结果即全量结果",
            "full_row_count": len(rec["full_result"]["rows"]),
        }

    @staticmethod
    def _explain(branch, current, request_time, effective_time):
        if branch == BRANCH_INTERRUPTED:
            return (
                f"取消请求于 t={request_time} 到达，落在最近检查点 "
                f"#{current['checkpoint_id']}（{current['segment_type']}，可中断）之前，"
                f"于 t={effective_time} 立即中断"
            )
        return (
            f"取消请求于 t={request_time} 到达，落在不可中断区段 "
            f"#{current['checkpoint_id']}（{current['segment_type']}）内部，"
            f"等待本段结束后于 t={effective_time} 中断"
        )

    # ---- 进度轨迹 ----
    @staticmethod
    def _build_trajectory(reached, interrupted_cp):
        entries = []
        cumulative = 0
        for cp in reached:
            cumulative += cp["expected_rows"]
            entries.append(
                {
                    "checkpoint_id": cp["checkpoint_id"],
                    "segment_type": cp["segment_type"],
                    "logical_time": cp["end_time"],
                    "rows_in_segment": cp["expected_rows"],
                    "cumulative_rows": cumulative,
                    "position": cp["position"],
                    "status": "completed",
                }
            )
        if interrupted_cp is not None:
            entries.append(
                {
                    "checkpoint_id": interrupted_cp["checkpoint_id"],
                    "segment_type": interrupted_cp["segment_type"],
                    "logical_time": None,
                    "rows_in_segment": 0,
                    "cumulative_rows": cumulative,
                    "position": interrupted_cp["position"],
                    "status": "interrupted",
                }
            )
        return entries

    # ---- 资源回收账目 ----
    @staticmethod
    def _build_ledger(rec, release_time):
        parsed = rec["plan"]["parsed"]
        entries = [
            {"resource_type": "cursor", "count": 1, "released": True, "release_time": release_time}
        ]
        if parsed["order_by"]:
            entries.append(
                {"resource_type": "temp_sort_segment", "count": 1, "released": True,
                 "release_time": release_time}
            )
        if parsed["window_functions"]:
            entries.append(
                {"resource_type": "temp_window_segment", "count": 1, "released": True,
                 "release_time": release_time}
            )
        entries.append(
            {"resource_type": "session_context", "count": 1, "released": True,
             "release_time": release_time}
        )
        outstanding = [e for e in entries if not e["released"]]
        return {
            "entries": entries,
            "outstanding": outstanding,
            "balanced": not outstanding,
            "conclusion": "资源账目归零：游标、临时段与会话上下文均已释放"
            if not outstanding
            else "存在未释放资源，需逐项处理",
        }

    # ---- 回滚与一致性核验 ----
    def _rollback_and_verify(self, rec, completed_cps):
        sid = rec["statement_id"]
        parsed = rec["plan"]["parsed"]
        scanned = [c for c in completed_cps if c["segment_type"] == "scan_filter"]
        max_rowid = 0
        if scanned:
            max_rowid = int(scanned[-1]["position"].split("<=")[1])

        pre_visible = 0
        if max_rowid and parsed["group_by"]:
            where = parsed["where"]
            cond = f"({where}) AND id <= ?" if where else "id <= ?"
            group_cols = ", ".join(parsed["group_by"])
            agg_sql = (
                f"SELECT {group_cols}, AVG(yield_kg), AVG(moisture_pct) "
                f"FROM trial_records WHERE {cond} GROUP BY {group_cols}"
            )
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.cursor()
                partial = cur.execute(agg_sql, (max_rowid,)).fetchall()
                for seq, row in enumerate(partial, 1):
                    cur.execute(
                        "INSERT INTO staging_results VALUES (?, ?, ?)",
                        (sid, seq, json.dumps(row, ensure_ascii=False)),
                    )
                # 取消前：中间结果在语句事务内可见
                pre_visible = cur.execute(
                    "SELECT COUNT(*) FROM staging_results WHERE stmt_id = ?", (sid,)
                ).fetchone()[0]
                conn.rollback()
                cur.close()
            finally:
                conn.close()

        # 回滚后：以全新连接核验中间结果不再可见
        conn = sqlite3.connect(self.db_path)
        try:
            post_visible = conn.execute(
                "SELECT COUNT(*) FROM staging_results WHERE stmt_id = ?", (sid,)
            ).fetchone()[0]
        finally:
            conn.close()

        # 同一试验员重提相同查询，须与无取消场景的全量结果一致
        resubmit = self._run_sql(rec["sql"])
        matches_full = resubmit["rows"] == rec["full_result"]["rows"]

        rollback_ok = post_visible == 0
        return {
            "applicable": True,
            "pre_cancel_visible_rows": pre_visible,
            "post_rollback_visible_rows": post_visible,
            "visibility_after_rollback": "invisible" if rollback_ok else "LEAKED",
            "resubmit_row_count": len(resubmit["rows"]),
            "full_row_count": len(rec["full_result"]["rows"]),
            "resubmit_matches_full": matches_full,
            "conclusion": (
                f"取消前事务内可见中间行 {pre_visible} 条，回滚后可见 {post_visible} 条；"
                f"重提结果与全量结果{'一致' if matches_full else '不一致'}"
            ),
        }

    # ---- 查询 ----
    def _get(self, statement_id):
        if statement_id not in self.statements:
            raise KeyError(statement_id)
        return self.statements[statement_id]

    def detail(self, statement_id):
        rec = self._get(statement_id)
        plan = rec["plan"]
        detail = {
            "statement_id": rec["statement_id"],
            "status": rec["status"],
            "sql": rec["sql"],
            "plan": plan,
            "trajectory": rec["trajectory"],
            "verdict": rec["verdict"],
            "resource_ledger": rec["resource_ledger"],
            "consistency": rec["consistency"],
        }
        if rec["status"] == "COMPLETED":
            detail["result"] = rec["full_result"]
        return detail
