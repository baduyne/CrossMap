from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from src.services.camera_ingestor.fetcher import (
    capture_cameras_batch,
    fetch_camera_list,
)

RAW_ROOT = Path(os.getenv("CROSSMAP_RAW_DIR", "raw")).resolve()

app = FastAPI(title="CrossMap Camera Ingestor", version="0.1.0")


class CaptureRequest(BaseModel):
    limit: int = Field(default=8, ge=1, le=100)
    page: int = Field(default=1, ge=1)
    search_key: str = Field(default="")
    district: str | None = Field(default=None)
    batch_id: str | None = Field(default=None)
    camera_ids: list[str] | None = Field(default=None)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "camera-ingestor",
        "raw_root": str(RAW_ROOT),
    }


@app.get("/cameras")
def list_cameras(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=500),
    search_key: str = Query(default=""),
    district: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        cameras = fetch_camera_list(
            page=page,
            limit=limit,
            search_key=search_key,
            district=district,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "count": len(cameras),
        "cameras": [camera.to_dict() for camera in cameras],
    }


@app.post("/capture")
def capture_batch(request: CaptureRequest) -> dict[str, Any]:
    fetch_limit = max(request.limit * 3, 50)
    try:
        cameras = fetch_camera_list(
            page=request.page,
            limit=fetch_limit,
            search_key=request.search_key,
            district=request.district,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if request.camera_ids:
        requested = set(request.camera_ids)
        cameras = [camera for camera in cameras if camera.cam_id in requested]

    batch_id, captures, failures = capture_cameras_batch(
        cameras=cameras,
        raw_root=RAW_ROOT,
        batch_id=request.batch_id,
        limit=request.limit,
    )
    return {
        "batch_id": batch_id,
        "captured_count": len(captures),
        "failed_count": len(failures),
        "captures": [item.to_dict() for item in captures],
        "failures": failures,
    }
