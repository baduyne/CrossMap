from __future__ import annotations

import base64
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from src.services.yolo_detector.detector import (
    detect_image,
    detect_image_bytes,
    get_default_model_name,
    is_model_loaded,
)

app = FastAPI(title="CrossMap YOLO Detector", version="0.1.0")


class DetectRequest(BaseModel):
    image_path: str | None = None
    image_base64: str | None = None
    output_annotated_path: str | None = None
    model_name: str | None = None
    conf: float | None = Field(default=None, ge=0.01, le=0.99)


@app.get("/health")
def health() -> dict[str, Any]:
    model_name = get_default_model_name()
    return {
        "status": "ok",
        "service": "yolo-detector",
        "model_name": model_name,
        "model_loaded": is_model_loaded(model_name),
    }


@app.post("/detect")
def detect(request: DetectRequest) -> dict[str, Any]:
    try:
        if request.image_path:
            result = detect_image(
                image_path=request.image_path,
                output_annotated_path=request.output_annotated_path,
                model_name=request.model_name,
                conf=request.conf,
            )
            return result.to_dict()

        if request.image_base64:
            raw_bytes = base64.b64decode(request.image_base64)
            result = detect_image_bytes(
                image_bytes=raw_bytes,
                output_annotated_path=request.output_annotated_path,
                model_name=request.model_name,
                conf=request.conf,
            )
            return result.to_dict()

        raise HTTPException(
            status_code=422,
            detail="Either image_path or image_base64 must be provided",
        )
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
