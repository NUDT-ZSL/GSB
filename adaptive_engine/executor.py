"""分批执行、自适应切换、中间结果复用与持久化。

两个物理计划都按相同的 tile_id 批次推进，因此在批次边界切换计划时，
已产出的批次结果块可以原样接入新计划，新计划从下一批继续，
不重新扫描已经通过的切片区间。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from . import config
from .parser import QueryPredicates
from .planner import PhysicalPlan, other_plan

OUTPUT_COLUMNS = ("tile_id", "version_id", "version_no",
                  "x", "y", "geom_x", "geom_y")


@dataclass
class Block:
    job_id: str
    batch_no: int
    tile_lo: int
    tile_hi: int
    producing_plan: str
    rows: list

    def dedup_key_count(self):
        return len({(row[1], row[0]) for row in self.rows})


@dataclass
class SwitchDecision:
    job_id: str
    batch_no: int
    plan_at_point: str
    cum_scan_rows: int
    cum_candidate_rows: int
    cum_matched_rows: int
    actual_spatial_selectivity: float
    static_spatial_selectivity: float
    threshold: float
    relative_deviation: float
    decision: str
    reason: str


@dataclass
class RunResult:
    job_id: str
    mode: str
    threshold: float
    chosen_first_plan: str
    plan_path: list
    switched: bool
    switch_batch: int | None
    trace: list
    reuse: list
    output_rows: list
    total_scan_rows: int
    total_cost: float
    per_plan_scan_rows: dict
    blocks: list = field(repr=False, default_factory=list)


def _persist_ddl():
    return f"""
CREATE TABLE IF NOT EXISTS {config.PERSIST_TABLE} (
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    batch_no INTEGER NOT NULL,
    tile_lo INTEGER NOT NULL,
    tile_hi INTEGER NOT NULL,
    producing_plan TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    dedup_key_count INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (run_id, job_id, batch_no)
);"""


class Engine:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.conn.execute(_persist_ddl())

    # ---- 单批次扫描 -------------------------------------------------------
    def _scan_version_first(self, pred: QueryPredicates, lo: int, hi: int):
        rows = self.conn.execute(
            """
            SELECT vc.tile_id, vc.version_id, vc.version_no,
                   t.x, t.y, t.geom_x, t.geom_y
            FROM version_cache AS vc
            JOIN tiles AS t ON t.tile_id = vc.tile_id
            WHERE vc.version_id = ?
              AND vc.tile_id BETWEEN ? AND ?
              AND t.x BETWEEN ? AND ?
              AND t.y BETWEEN ? AND ?
            ORDER BY vc.tile_id, vc.version_id
            """,
            (pred.version_id, lo, hi, pred.x0, pred.x1, pred.y0, pred.y1),
        ).fetchall()
        cache_scanned = self.conn.execute(
            "SELECT COUNT(*) FROM version_cache "
            "WHERE version_id = ? AND tile_id BETWEEN ? AND ?",
            (pred.version_id, lo, hi),
        ).fetchone()[0]
        candidate_scanned = cache_scanned
        matched = len(rows)
        return rows, cache_scanned, 0, candidate_scanned, matched

    def _scan_spatial_first(self, pred: QueryPredicates, lo: int, hi: int):
        tile_scanned = self.conn.execute(
            "SELECT COUNT(*) FROM tiles "
            "WHERE tile_id BETWEEN ? AND ? AND x BETWEEN ? AND ? "
            "AND y BETWEEN ? AND ?",
            (lo, hi, pred.x0, pred.x1, pred.y0, pred.y1),
        ).fetchone()[0]
        rows = self.conn.execute(
            """
            SELECT t.tile_id, vc.version_id, vc.version_no,
                   t.x, t.y, t.geom_x, t.geom_y
            FROM tiles AS t
            JOIN version_cache AS vc
              ON vc.tile_id = t.tile_id AND vc.version_id = ?
            WHERE t.tile_id BETWEEN ? AND ?
              AND t.x BETWEEN ? AND ?
              AND t.y BETWEEN ? AND ?
            ORDER BY t.tile_id, vc.version_id
            """,
            (pred.version_id, lo, hi, pred.x0, pred.x1, pred.y0, pred.y1),
        ).fetchall()
        # 空间优先计划只真正扫描 tiles；version_cache 走索引探测，
        # 探测次数等于扫描到的切片行数，但不重复计入“扫描行数”。
        candidate_scanned = tile_scanned
        matched = len(rows)
        return rows, tile_scanned, 0, candidate_scanned, matched

    def _scan_batch(self, plan_name, pred, lo, hi):
        if plan_name == "version_first":
            return self._scan_version_first(pred, lo, hi)
        return self._scan_spatial_first(pred, lo, hi)

    @staticmethod
    def _batch_cost(plan_name, tile_scanned, cache_scanned, matched):
        cost = tile_scanned * config.COST_TILE_ROW
        cost += cache_scanned * config.COST_CACHE_ROW
        if plan_name == "version_first":
            cost += cache_scanned * config.COST_FILTER
            cost += matched * config.COST_PROBE
        else:
            cost += tile_scanned * config.COST_FILTER
            cost += tile_scanned * config.COST_PROBE
        return cost

    @staticmethod
    def _dynamic_plan_cost(plan_name, remaining_box_tiles,
                           remaining_version_cache, observed_sel):
        """基于已观测选择率估算剩余批次在指定计划下的代价。"""
        if plan_name == "spatial_first":
            # 空间计划：扫描 box 内每个切片，逐行版本探测（与命中无关）。
            inter = remaining_box_tiles
            return inter * (config.COST_TILE_ROW + config.COST_FILTER
                            + config.COST_PROBE)
        # 版本计划：扫描版本聚簇缓存行，按观测空间选择率估算命中探测量。
        inter = remaining_version_cache
        return (inter * (config.COST_CACHE_ROW + config.COST_FILTER)
                + int(inter * observed_sel) * config.COST_PROBE)

    # ---- 持久化 -----------------------------------------------------------
    def persist_block(self, run_id, block: Block):
        self.conn.execute(
            f"INSERT OR REPLACE INTO {config.PERSIST_TABLE}"
            "(run_id,job_id,batch_no,tile_lo,tile_hi,producing_plan,"
            "row_count,dedup_key_count,payload) VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, block.job_id, block.batch_no, block.tile_lo, block.tile_hi,
             block.producing_plan, len(block.rows), block.dedup_key_count(),
             json.dumps(block.rows, ensure_ascii=False)),
        )

    def restore_blocks(self, run_id, job_id):
        cur = self.conn.execute(
            f"SELECT batch_no,tile_lo,tile_hi,producing_plan,payload,row_count "
            f"FROM {config.PERSIST_TABLE} WHERE run_id=? AND job_id=? "
            "ORDER BY batch_no",
            (run_id, job_id),
        )
        restored = []
        for batch_no, lo, hi, plan_name, payload, row_count in cur.fetchall():
            rows = [tuple(r) for r in json.loads(payload)]
            assert len(rows) == row_count
            restored.append(Block(job_id, batch_no, lo, hi, plan_name, rows))
        return restored

    def clear_run(self, run_id):
        self.conn.execute(
            f"DELETE FROM {config.PERSIST_TABLE} WHERE run_id=?", (run_id,))

    # ---- 主执行入口 -------------------------------------------------------
    def run_job(self, pred: QueryPredicates, ranked_plans: list[PhysicalPlan],
                static_assumptions: dict, catalog, *, mode: str,
                threshold: float, run_id: str, persist: bool = True):
        static_sel = float(static_assumptions["static_spatial_selectivity"])
        first_plan = ranked_plans[0].name
        current_plan = first_plan
        plan_path = [current_plan]
        ranges = config.batches_for_range(pred.tile_lo, pred.tile_hi)

        trace: list[SwitchDecision] = []
        reuse_records: list[dict] = []
        blocks: list[Block] = []
        output_rows: list = []
        total_scan = 0
        total_cost = 0.0
        per_plan_scan = {"spatial_first": 0, "version_first": 0}
        # 观测口径随当前计划走：切换后用新计划自身累计的候选/命中计算
        # 空间选择率，避免两个驱动表的候选口径混加。
        obs = {
            "spatial_first": {"candidate": 0, "matched": 0},
            "version_first": {"candidate": 0, "matched": 0},
        }
        switched = False
        switch_batch = None

        n_version = catalog.version_cache_rows.get(pred.version_id, 0)
        total_box = (pred.x1 - pred.x0 + 1) * (pred.y1 - pred.y0 + 1)

        for batch_no, lo, hi in ranges:
            rows, tile_scanned, cache_scanned, candidate, matched = \
                self._scan_batch(current_plan, pred, lo, hi)
            block = Block(pred.job_id, batch_no, lo, hi, current_plan,
                          [tuple(r) for r in rows])
            blocks.append(block)
            if persist:
                self.persist_block(run_id, block)

            total_scan += tile_scanned + cache_scanned
            per_plan_scan[current_plan] += tile_scanned + cache_scanned
            total_cost += self._batch_cost(current_plan, tile_scanned,
                                           cache_scanned, matched)
            obs[current_plan]["candidate"] += candidate
            obs[current_plan]["matched"] += matched
            cur_obs = obs[current_plan]
            cum_candidate = cur_obs["candidate"]
            cum_matched = cur_obs["matched"]
            actual_sel = (cum_matched / cum_candidate) if cum_candidate else 0.0
            deviation = ((actual_sel - static_sel) / static_sel
                         if static_sel > 0 else float("inf"))

            plan_at_point = current_plan
            decision = "continue"
            reason = "偏离未超过阈值"
            is_last_batch = batch_no == len(ranges) - 1
            if mode == "adaptive" and not switched and not is_last_batch:
                if abs(deviation) > threshold:
                    candidate_plan = other_plan(ranked_plans, current_plan)
                    # 两计划按相同 tile_id 批次推进：用已完成批次比例推算
                    # 各自驱动表在剩余区间的候选量。
                    done_fraction = (batch_no + 1) / len(ranges)
                    remaining_box = int(round(
                        total_box * max(1.0 - done_fraction, 0.0)))
                    remaining_cache = int(round(
                        n_version * max(1.0 - done_fraction, 0.0)))
                    alt_cost = self._dynamic_plan_cost(
                        candidate_plan.name, remaining_box, remaining_cache,
                        actual_sel)
                    cur_cost = self._dynamic_plan_cost(
                        current_plan, remaining_box, remaining_cache, actual_sel)
                    if alt_cost < cur_cost:
                        decision = "switch"
                        reason = (f"实际空间选择率相对静态假定偏离 "
                                  f"{deviation:.2%}，超过阈值 {threshold:.0%}，"
                                  f"且候选计划动态代价更低")
                        switched = True
                        switch_batch = batch_no
                        reused_keys = block.dedup_key_count()
                        reuse_records.append({
                            "job_id": pred.job_id,
                            "batch_no": batch_no,
                            "block_range": [lo, hi],
                            "producing_plan": current_plan,
                            "carried_rows": len(block.rows),
                            "dedup_keys": reused_keys,
                            "target_plan": candidate_plan.name,
                            "action": "dedup_by_(version_id,tile_id)_then_resume",
                        })
                        current_plan = candidate_plan.name
                        plan_path.append(current_plan)
                    else:
                        decision = "continue"
                        reason = "偏离超阈值但候选计划动态代价不占优，保持当前计划"

            trace.append(SwitchDecision(
                job_id=pred.job_id,
                batch_no=batch_no,
                plan_at_point=plan_at_point,
                cum_scan_rows=total_scan,
                cum_candidate_rows=cum_candidate,
                cum_matched_rows=cum_matched,
                actual_spatial_selectivity=round(actual_sel, 6),
                static_spatial_selectivity=round(static_sel, 6),
                threshold=threshold,
                relative_deviation=round(deviation, 6),
                decision=decision,
                reason=reason,
            ))
            output_rows.extend(block.rows)

        return RunResult(
            job_id=pred.job_id,
            mode=mode,
            threshold=threshold,
            chosen_first_plan=first_plan,
            plan_path=plan_path,
            switched=switched,
            switch_batch=switch_batch,
            trace=[t.__dict__ for t in trace],
            reuse=reuse_records,
            output_rows=output_rows,
            total_scan_rows=total_scan,
            total_cost=round(total_cost, 4),
            per_plan_scan_rows=per_plan_scan,
            blocks=blocks,
        )

    def direct_sql_result(self, pred: QueryPredicates):
        """独立基准：直接执行完整 join SQL，不参与扫描代价统计。"""
        return self.conn.execute(pred.sql).fetchall()

    def verify_persistence_roundtrip(self, run_id: str, result: RunResult):
        """依据持久化内容恢复，逐块核对复用行数与直接计算行数一致。"""
        restored = self.restore_blocks(run_id, result.job_id)
        checks = []
        direct_by_batch = {b.batch_no: b for b in result.blocks}
        for block in restored:
            direct = direct_by_batch[block.batch_no]
            same_rows = block.rows == direct.rows
            checks.append({
                "job_id": result.job_id,
                "batch_no": block.batch_no,
                "restored_rows": len(block.rows),
                "direct_rows": len(direct.rows),
                "dedup_keys": block.dedup_key_count(),
                "row_identical": same_rows,
            })
        return checks
