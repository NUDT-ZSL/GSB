"""解析作业 SQL，提取空间范围谓词与版本谓词。

本引擎面向生成器产出的确定性 SQL 方言，用正则提取结构化谓词，
并保留原始 SQL 以便复核。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class QueryPredicates:
    job_id: str
    sql: str
    version_id: int
    x0: int
    x1: int
    y0: int
    y1: int

    @property
    def tile_lo(self) -> int:
        from . import config
        return self.y0 * config.GRID_W + self.x0

    @property
    def tile_hi(self) -> int:
        from . import config
        return self.y1 * config.GRID_W + self.x1


_PATTERNS = {
    "version_id": re.compile(r"vc\.version_id\s*=\s*(\d+)"),
    "x_between": re.compile(r"t\.x\s+BETWEEN\s+(\d+)\s+AND\s+(\d+)", re.IGNORECASE),
    "y_between": re.compile(r"t\.y\s+BETWEEN\s+(\d+)\s+AND\s+(\d+)", re.IGNORECASE),
}


def parse_sql(job_id: str, sql: str) -> QueryPredicates:
    ver = _PATTERNS["version_id"].search(sql)
    xm = _PATTERNS["x_between"].search(sql)
    ym = _PATTERNS["y_between"].search(sql)
    if not (ver and xm and ym):
        raise ValueError(f"{job_id}: 作业 SQL 缺少版本或空间范围谓词")
    return QueryPredicates(
        job_id=job_id,
        sql=sql,
        version_id=int(ver.group(1)),
        x0=int(xm.group(1)), x1=int(xm.group(2)),
        y0=int(ym.group(1)), y1=int(ym.group(2)),
    )


def parse_job(job: dict) -> QueryPredicates:
    return parse_sql(job["job_id"], job["sql"])
