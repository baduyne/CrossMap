from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    mode: str
    docker_available: bool
    docker_error: str | None = None
    containers: list[dict[str, Any]] = Field(default_factory=list)
    services: dict[str, Any] = Field(default_factory=dict)
    local_capabilities: dict[str, Any] = Field(default_factory=dict)
    available_batches: int = 0


class CameraItemSchema(BaseModel):
    cam_id: str
    title: str
    display_name: str
    code: str
    district: str
    cam_type: str
    cam_status: str
    management_unit: str
    lat: float
    lng: float
    snapshot_url: str
    video_url: str
    ptz: bool
    angle: str | None = None


class CameraListResponse(BaseModel):
    count: int
    cameras: list[CameraItemSchema]


class BatchSummarySchema(BaseModel):
    batch_id: str
    camera_count: int
    total_persons: int
    total_traffic_participants: int


class BatchListResponse(BaseModel):
    count: int
    batches: list[BatchSummarySchema]


class DetectionSchema(BaseModel):
    class_id: int
    class_name: str
    confidence: float
    bbox_xyxy: list[float]
    center_xy: list[float]


class ProjectedPersonSchema(BaseModel):
    lat: float
    lng: float
    source: str
    confidence: float


class ProjectedObjectSchema(BaseModel):
    object_id: str
    class_name: str
    color: str
    lat: float
    lng: float
    source: str
    confidence: float


class MapFeatureSchema(BaseModel):
    camera_id: str
    camera_name: str
    title: str
    district: str
    lat: float
    lng: float
    angle: str | None = None
    captured_at: str
    batch_id: str
    folder_name: str
    person_count: int
    vehicle_counts: dict[str, int]
    traffic_participant_count: int
    density_level: Literal["low", "medium", "high"]
    density_score: float
    image_width: int
    image_height: int
    model_name: str
    raw_image_url: str
    annotated_image_url: str
    video_url: str
    detections: list[DetectionSchema] = Field(default_factory=list)
    projected_persons: list[ProjectedPersonSchema] = Field(default_factory=list)
    projected_objects: list[ProjectedObjectSchema] = Field(default_factory=list)


class DensitySummarySchema(BaseModel):
    low: int
    medium: int
    high: int


class CenterPointSchema(BaseModel):
    lat: float
    lng: float


class MapDataResponse(BaseModel):
    batch_id: str | None = None
    center: CenterPointSchema
    camera_count: int
    total_persons: int
    total_traffic_participants: int
    class_totals: dict[str, int] = Field(default_factory=dict)
    class_colors: dict[str, str] = Field(default_factory=dict)
    density_summary: DensitySummarySchema
    features: list[MapFeatureSchema]


class PipelineRunRequest(BaseModel):
    limit: int = Field(default=8, ge=0, le=1000)
    page: int = Field(default=1, ge=1)
    search_key: str = Field(default="")
    district: str | None = Field(default=None)
    mode: Literal["local", "container"] | None = Field(default=None)
    conf: float | None = Field(default=None, ge=0.05, le=0.95)


class PipelineFailureSchema(BaseModel):
    cam_id: str
    display_name: str
    error: str


class PipelineRunResponse(BaseModel):
    batch_id: str
    mode: str
    requested_limit: int
    processed_count: int
    failed_count: int
    failures: list[PipelineFailureSchema] = Field(default_factory=list)
    map_data: MapDataResponse
