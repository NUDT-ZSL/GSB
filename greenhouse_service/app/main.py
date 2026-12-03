"""FastAPI 入口：提交查询、取消语句、查询轨迹/裁决/账目/一致性。"""

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import dataset, executor, reference, samples

WORKSPACE = Path(__file__).resolve().parent.parent
DATA_DIR = WORKSPACE / "data"
SAMPLES_DIR = WORKSPACE / "samples"
DB_PATH = DATA_DIR / "greenhouse.db"

app = FastAPI(title="温室试验站可中断汇总查询服务")
engine: executor.Engine | None = None


class SubmitRequest(BaseModel):
    sql: str
    statement_id: str | None = None


class CancelRequest(BaseModel):
    logical_time: int


@app.on_event("startup")
def startup():
    global engine
    rows = dataset.generate_rows()
    dataset.write_csv(rows, SAMPLES_DIR / "dataset_seed42.csv")
    dataset.init_db(rows, DB_PATH)
    engine = executor.Engine(DB_PATH)
    samples.generate_events(DB_PATH, SAMPLES_DIR)


@app.post("/queries")
def submit_query(req: SubmitRequest):
    try:
        rec = engine.submit(req.sql, req.statement_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"statement_id": rec["statement_id"], "status": rec["status"], "plan": rec["plan"]}


@app.post("/queries/{statement_id}/cancel")
def cancel_query(statement_id: str, req: CancelRequest):
    try:
        rec = engine.cancel(statement_id, req.logical_time)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"statement {statement_id} not found")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {
        "statement_id": statement_id,
        "status": rec["status"],
        "verdict": rec["verdict"],
    }


@app.get("/queries/{statement_id}")
def query_detail(statement_id: str):
    try:
        return engine.detail(statement_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"statement {statement_id} not found")


@app.get("/verify")
def verify():
    deviations = []
    for rec in engine.statements.values():
        if rec["verdict"] is None:
            continue
        deviations.extend(reference.compare(engine.detail(rec["statement_id"])))
    checked = sum(1 for r in engine.statements.values() if r["verdict"] is not None)
    return {
        "status": "PASS" if not deviations else "FAIL",
        "statements_checked": checked,
        "deviations": deviations,
    }


@app.post("/scenario/run")
def run_scenario():
    events_path = SAMPLES_DIR / "query_events.json"
    events = json.loads(events_path.read_text(encoding="utf-8"))["events"]
    log = []
    submitted = []
    for ev in events:
        if ev["type"] == "submit":
            rec = engine.submit(ev["sql"], ev["statement_id"])
            submitted.append(rec["statement_id"])
            log.append({"seq": ev["seq"], "submit": rec["statement_id"]})
        else:
            rec = engine.cancel(ev["statement_id"], ev["logical_time"])
            log.append(
                {
                    "seq": ev["seq"],
                    "cancel": rec["statement_id"],
                    "status": rec["status"],
                    "branch": rec["verdict"]["branch"],
                }
            )
    report = {
        "event_log": log,
        "statements": {sid: engine.detail(sid) for sid in submitted},
        "verification": verify(),
    }
    (SAMPLES_DIR / "scenario_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report
