from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.engine import BusinessError, ExperimentService


app = FastAPI(
    title="Wastewater Process Experiment Service",
    version=__version__,
    description=(
        "Deterministic station/shift-stratified allocation, idempotent process "
        "event accumulation, and reproducible alpha-spending sequential tests."
    ),
)
service = ExperimentService()


@app.exception_handler(BusinessError)
async def business_error_handler(
    request: Request, error: BusinessError
) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content=error.as_dict(),
    )


@app.get("/")
def root() -> dict[str, Any]:
    return {
        "service": "wastewater-process-experiment",
        "version": __version__,
        "documentation": "/docs",
        "health": "/health",
        "endpoints": {
            "create_experiment": "POST /experiments",
            "report": "GET /experiments/{experiment_name}/report",
            "assign_strata": "POST /experiments/{experiment_name}/assign",
            "ingest_exposures": "POST /experiments/{experiment_name}/exposures",
            "ingest_events": "POST /experiments/{experiment_name}/events",
            "ingest_combined_batch": "POST /experiments/{experiment_name}/batches",
        },
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": __version__}


@app.post("/experiments")
@app.post("/api/v1/experiments")
def create_experiment(payload: dict[str, Any] = Body(...)) -> JSONResponse:
    result = service.create_experiment(payload)
    return JSONResponse(
        status_code=201 if result["created"] else 200,
        content=result,
    )


@app.get("/experiments")
@app.get("/api/v1/experiments")
def list_experiments() -> dict[str, Any]:
    return service.list_experiments()


@app.get("/experiments/{experiment_name}/report")
@app.get("/experiments/{experiment_name}/status")
@app.get("/api/v1/experiments/{experiment_name}/report")
def experiment_report(experiment_name: str) -> JSONResponse:
    return JSONResponse(content=service.report(experiment_name))


@app.get("/experiments/{experiment_name}")
@app.get("/api/v1/experiments/{experiment_name}")
def get_experiment(experiment_name: str) -> JSONResponse:
    return JSONResponse(content=service.report(experiment_name))


@app.get("/experiments/{experiment_name}/config")
@app.get("/api/v1/experiments/{experiment_name}/config")
def get_experiment_config(experiment_name: str) -> dict[str, Any]:
    return {"experiment": service.report(experiment_name)["experiment"]}


@app.delete("/experiments/{experiment_name}")
@app.delete("/api/v1/experiments/{experiment_name}")
def delete_experiment(experiment_name: str) -> dict[str, Any]:
    return service.delete_experiment(experiment_name)


@app.post("/experiments/{experiment_name}/assign")
@app.post("/experiments/{experiment_name}/assignments")
@app.post("/api/v1/experiments/{experiment_name}/assign")
def assign_strata(
    experiment_name: str,
    payload: Any = Body(...),
) -> JSONResponse:
    return JSONResponse(
        content=service.assign_preview(experiment_name, payload)
    )


@app.get("/experiments/{experiment_name}/assignment")
@app.get("/api/v1/experiments/{experiment_name}/assignment")
def assign_one(
    experiment_name: str,
    station_id: str = Query(...),
    shift_id: str = Query(...),
) -> JSONResponse:
    result = service.assign_preview(
        experiment_name,
        {"records": [{"station_id": station_id, "shift_id": shift_id}]},
    )
    if result["assigned"]:
        result["assignment"] = result["assignments"][0]
    return JSONResponse(content=result)


@app.post("/experiments/{experiment_name}/exposures")
@app.post("/experiments/{experiment_name}/exposure-batch")
@app.post("/api/v1/experiments/{experiment_name}/exposures")
def ingest_exposures(
    experiment_name: str,
    payload: Any = Body(...),
) -> JSONResponse:
    return JSONResponse(
        content=service.ingest_exposures(experiment_name, payload)
    )


@app.post("/experiments/{experiment_name}/events")
@app.post("/experiments/{experiment_name}/event-batch")
@app.post("/api/v1/experiments/{experiment_name}/events")
def ingest_events(
    experiment_name: str,
    payload: Any = Body(...),
) -> JSONResponse:
    return JSONResponse(
        content=service.ingest_events(experiment_name, payload)
    )


@app.post("/experiments/{experiment_name}/batches")
@app.post("/api/v1/experiments/{experiment_name}/batches")
def ingest_combined_batch(
    experiment_name: str,
    payload: dict[str, Any] = Body(...),
) -> JSONResponse:
    return JSONResponse(
        content=service.ingest_batch(experiment_name, payload)
    )
