from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Iterable

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .errors import (
    CAPACITY_VIOLATION,
    LEDGER_READ_ERROR,
    LEDGER_VERSION_CONFLICT,
    REFERENCE_MISMATCH,
    BusinessError,
    ValidationError,
)
from .service import LabService


class ValidationRequest(BaseModel):
    replicas: list[dict[str, Any]] = Field(default_factory=list)
    devices: list[dict[str, Any]] = Field(default_factory=list)


def _business_response(error: BusinessError) -> JSONResponse:
    status = 400
    if error.code == LEDGER_VERSION_CONFLICT:
        status = 409
    elif error.code == CAPACITY_VIOLATION:
        status = 409
    elif error.code == REFERENCE_MISMATCH:
        status = 409
    elif error.code == LEDGER_READ_ERROR:
        status = 500
    return JSONResponse(status_code=status, content=error.as_dict())


def create_app(
    config_path: str | Path | None = None,
    *,
    database_path: str | Path | None = None,
) -> FastAPI:
    selected_config = Path(
        config_path
        or os.environ.get("LEASE_CONFIG_PATH", "data/config.json")
    )
    selected_db = database_path or os.environ.get("LEASE_DB_PATH")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        service = LabService(
            selected_config,
            database_path=selected_db,
        )
        service.initialize()
        application.state.service = service
        yield

    application = FastAPI(
        title="Microscopy Inference Lease Lab",
        version="1.0.0",
        description=(
            "Deterministic logical-time time-slice lease scheduler, independent "
            "reference comparison, SQLite ledger and query API."
        ),
        lifespan=lifespan,
    )

    @application.exception_handler(BusinessError)
    async def handle_business_error(
        request: Request, error: BusinessError
    ) -> JSONResponse:
        return _business_response(error)

    @application.exception_handler(ValidationError)
    async def handle_validation_error(
        request: Request, error: ValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "code": error.primary_code,
                "errors": [item.as_dict() for item in error.errors],
            },
        )

    def service_of(request: Request) -> LabService:
        return request.app.state.service

    @application.get("/health")
    def health(request: Request) -> dict[str, Any]:
        service = service_of(request)
        startup = service.startup
        assert startup is not None
        audit = service.capacity_audit()
        comparison = service.comparison()
        healthy = (
            audit["ok"]
            and comparison["consistent"]
            and startup.status != "version_conflict"
        )
        return {
            "ok": healthy,
            "version": service.current_version(),
            "ledger_status": startup.status,
            "version_changed": startup.version_changed,
            "capacity_audit_code": audit["code"],
            "reference_comparison_code": comparison["code"],
        }

    @application.post("/api/v1/validate")
    def validate(
        request: Request, payload: ValidationRequest
    ) -> dict[str, Any]:
        result = service_of(request).validate_payload(
            payload.replicas, payload.devices
        )
        if not result["valid"]:
            return JSONResponse(status_code=400, content=result)  # type: ignore[return-value]
        return result

    @application.get("/api/v1/replicas")
    def replicas(
        request: Request,
        version: str | None = None,
    ) -> dict[str, Any]:
        service = service_of(request)
        selected = version or service.current_version()
        return {
            "version": selected,
            "initial_lease_state_table": service.initial_states(selected),
        }

    @application.get("/api/v1/leases")
    @application.get("/api/v1/leases/events")
    @application.get("/api/v1/events")
    @application.get("/api/v1/ledger/events")
    def leases(
        request: Request,
        replica_id: str | None = None,
        from_tick: int | None = Query(default=None, ge=0),
        to_tick: int | None = Query(default=None, ge=0),
        event_type: list[str] | None = Query(default=None),
        version: str | None = None,
        limit: int | None = Query(default=None, ge=1, le=5000),
    ) -> dict[str, Any]:
        event_types: Iterable[str] | None = event_type
        return service_of(request).query_leases(
            version=version,
            replica_id=replica_id,
            from_tick=from_tick,
            to_tick=to_tick,
            event_types=event_types,
            limit=limit,
        )

    @application.get("/api/v1/ledger/versions")
    def ledger_versions(request: Request) -> dict[str, Any]:
        service = service_of(request)
        return {
            "current_version": service.current_version(),
            "versions": service.versions(),
        }

    @application.get("/api/v1/ledger/current")
    def ledger_current(request: Request) -> Any:
        service = service_of(request)
        info = service.ledger_info()
        if info["ledger_status"] == "version_conflict":
            return JSONResponse(
                status_code=409,
                content={
                    "code": LEDGER_VERSION_CONFLICT,
                    **info,
                },
            )
        return info

    @application.get("/api/v1/ledger/{version}")
    def ledger_version(request: Request, version: str) -> dict[str, Any]:
        return service_of(request).ledger_info(version)

    @application.get("/api/v1/ledger/{version}/bundle")
    def ledger_bundle(request: Request, version: str) -> dict[str, Any]:
        return service_of(request).ledger_bundle(version)

    @application.get("/api/v1/devices/{device_id}/utilization")
    @application.get("/api/v1/utilization/{device_id}")
    def device_utilization(
        request: Request,
        device_id: str,
        from_tick: int | None = Query(default=None, ge=0),
        to_tick: int | None = Query(default=None, ge=0),
        version: str | None = None,
    ) -> dict[str, Any]:
        return service_of(request).utilization(
            device_id,
            version=version,
            from_tick=from_tick,
            to_tick=to_tick,
        )

    @application.get("/api/v1/reports/idle-backlog")
    def idle_backlog(
        request: Request, version: str | None = None
    ) -> dict[str, Any]:
        return service_of(request).metrics_report(version)

    @application.get("/api/v1/reports/summary")
    def summary(request: Request, version: str | None = None) -> dict[str, Any]:
        return service_of(request).ledger_info(version)

    @application.get("/api/v1/comparison")
    def comparison(
        request: Request, version: str | None = None
    ) -> dict[str, Any]:
        return service_of(request).comparison(version)

    @application.get("/api/v1/audit/capacity")
    def capacity_audit(
        request: Request, version: str | None = None
    ) -> dict[str, Any]:
        return service_of(request).capacity_audit(version)

    return application


app = create_app()

