from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.schemas import (
    BatchListResponse,
    CameraListResponse,
    HealthResponse,
    MapDataResponse,
    PipelineRunRequest,
    PipelineRunResponse,
)
from orchestration.orchestration.client import CrossMapServiceClient
from orchestration.orchestration.pipeline import (
    get_map_payload_for_batch,
    list_batches,
    run_poc_pipeline,
)

RAW_ROOT = Path(os.getenv("CROSSMAP_RAW_DIR", "raw")).resolve()
RAW_ROOT.mkdir(parents=True, exist_ok=True)
STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="CrossMap POC API", version="0.1.0")

app.mount("/raw", StaticFiles(directory=str(RAW_ROOT)), name="raw")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health", response_model=HealthResponse)
def api_health() -> HealthResponse:
    client = CrossMapServiceClient(raw_root=RAW_ROOT)
    status_data = client.health_status()
    batches = list_batches(RAW_ROOT)
    return HealthResponse(
        status="ok",
        mode=status_data["mode"],
        docker_available=status_data["docker_available"],
        docker_error=status_data["docker_error"],
        containers=status_data["containers"],
        services=status_data["services"],
        local_capabilities=status_data["local_capabilities"],
        available_batches=len(batches),
    )


@app.get("/api/cameras", response_model=CameraListResponse)
def api_cameras(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=1000),
    search_key: str = Query(default=""),
    district: str | None = Query(default=None),
) -> CameraListResponse:
    client = CrossMapServiceClient(raw_root=RAW_ROOT)
    try:
        cameras = client.fetch_cameras(
            page=page,
            limit=limit,
            search_key=search_key,
            district=district,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return CameraListResponse(
        count=len(cameras),
        cameras=[cam.to_dict() for cam in cameras],
    )


@app.get("/api/batches", response_model=BatchListResponse)
def api_batches() -> BatchListResponse:
    batches = list_batches(RAW_ROOT)
    return BatchListResponse(count=len(batches), batches=batches)


@app.get("/api/map-data", response_model=MapDataResponse)
def api_map_data(batch_id: str | None = Query(default=None)) -> MapDataResponse:
    payload = get_map_payload_for_batch(raw_root=RAW_ROOT, batch_id=batch_id)
    return MapDataResponse(**payload)


@app.post("/api/pipeline/run", response_model=PipelineRunResponse)
def api_pipeline_run(request: PipelineRunRequest) -> PipelineRunResponse:
    try:
        result = run_poc_pipeline(
            limit=request.limit,
            page=request.page,
            search_key=request.search_key,
            district=request.district,
            raw_root=RAW_ROOT,
            mode=request.mode,
            conf=request.conf,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return PipelineRunResponse(**result)
