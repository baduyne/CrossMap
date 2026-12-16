from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Literal

HCMC_CENTER_LAT = 10.7769
HCMC_CENTER_LNG = 106.7009
HCMC_LAT_MIN = 10.30
HCMC_LAT_MAX = 11.20
HCMC_LNG_MIN = 106.30
HCMC_LNG_MAX = 107.10

METERS_PER_LAT_DEGREE = 110574.0
METERS_PER_LNG_DEGREE_HCMC = 108650.0

OBJECT_CLASS_COLORS: dict[str, str] = {
    "person": "#ef4444",
    "motorcycle": "#f59e0b",
    "car": "#3b82f6",
    "truck": "#06b6d4",
    "bus": "#a855f7",
    "bicycle": "#22c55e",
}

ALL_TRACKED_CLASSES: tuple[str, ...] = (
    "person",
    "motorcycle",
    "car",
    "truck",
    "bus",
    "bicycle",
)

DensityLevel = Literal["low", "medium", "high"]
HomographyMatrix = list[list[float]] | None


@dataclass(slots=True)
class GeoPoint:
    lat: float
    lng: float
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_hcmc_coordinates(lat: float, lng: float) -> bool:
    return (
        HCMC_LAT_MIN <= lat <= HCMC_LAT_MAX
        and HCMC_LNG_MIN <= lng <= HCMC_LNG_MAX
    )


def calculate_density_level(
    person_count: int,
    traffic_participant_count: int,
) -> DensityLevel:
    if person_count >= 10 or traffic_participant_count >= 25:
        return "high"
    if person_count >= 3 or traffic_participant_count >= 10:
        return "medium"
    return "low"


def calculate_density_score(
    person_count: int,
    traffic_participant_count: int,
) -> float:
    weighted = person_count * 1.5 + max(0, traffic_participant_count - person_count) * 0.5
    return round(min(100.0, weighted * 3.0), 2)


def _parse_camera_angle_radians(angle: str | float | int | None) -> float:
    if angle in (None, ""):
        return 0.0
    try:
        degrees = float(angle)
    except (TypeError, ValueError):
        return 0.0
    return math.radians(degrees)


class CameraPerspectiveTransform:
    def __init__(
        self,
        homography_registry: dict[str, HomographyMatrix] | None = None,
    ) -> None:
        self.homography_registry: dict[str, HomographyMatrix] = (
            homography_registry or {}
        )

    def transform_pixel_to_geo(
        self,
        pixel_xy: tuple[float, float],
        camera_lat: float,
        camera_lng: float,
        camera_id: str | None = None,
        homography: HomographyMatrix = None,
        image_width: int = 0,
        image_height: int = 0,
        camera_angle: str | float | int | None = None,
    ) -> GeoPoint:
        matrix = homography or (
            self.homography_registry.get(camera_id) if camera_id else None
        )
        if matrix is not None and len(matrix) == 3 and all(len(r) == 3 for r in matrix):
            px, py = pixel_xy
            x = matrix[0][0] * px + matrix[0][1] * py + matrix[0][2]
            y = matrix[1][0] * px + matrix[1][1] * py + matrix[1][2]
            w = matrix[2][0] * px + matrix[2][1] * py + matrix[2][2]
            if abs(w) > 1e-9:
                return GeoPoint(
                    lat=round(y / w, 7),
                    lng=round(x / w, 7),
                    source="homography",
                )

        if image_width > 0 and image_height > 0:
            px, py = pixel_xy
            norm_x = max(0.0, min(1.0, px / float(image_width))) - 0.5
            norm_y = 1.0 - max(0.0, min(1.0, py / float(image_height)))

            lateral_m = norm_x * 26.0
            forward_m = 6.0 + norm_y * 34.0

            heading = _parse_camera_angle_radians(camera_angle)
            east_m = lateral_m * math.cos(heading) + forward_m * math.sin(heading)
            north_m = -lateral_m * math.sin(heading) + forward_m * math.cos(heading)

            offset_lat = north_m / METERS_PER_LAT_DEGREE
            offset_lng = east_m / METERS_PER_LNG_DEGREE_HCMC
            return GeoPoint(
                lat=round(camera_lat + offset_lat, 7),
                lng=round(camera_lng + offset_lng, 7),
                source="camera_fov_projection",
            )

        return GeoPoint(
            lat=round(camera_lat, 7),
            lng=round(camera_lng, 7),
            source="camera_centroid",
        )


def build_map_feature(
    metadata: dict[str, Any],
    batch_id: str,
    folder_name: str,
    transform: CameraPerspectiveTransform | None = None,
) -> dict[str, Any] | None:
    try:
        lat = float(metadata["lat"])
        lng = float(metadata["lng"])
    except (KeyError, TypeError, ValueError):
        return None

    if not validate_hcmc_coordinates(lat, lng):
        return None

    camera_id = str(metadata.get("camera_id") or "")
    person_count = int(metadata.get("person_count", 0))
    vehicle_counts = dict(metadata.get("vehicle_counts") or {})
    traffic_participant_count = int(
        metadata.get(
            "traffic_participant_count",
            person_count + sum(int(v) for v in vehicle_counts.values()),
        )
    )
    density_level = calculate_density_level(person_count, traffic_participant_count)
    density_score = calculate_density_score(person_count, traffic_participant_count)

    image_width = int(metadata.get("image_width", 0))
    image_height = int(metadata.get("image_height", 0))
    camera_angle = metadata.get("angle")

    transformer = transform or CameraPerspectiveTransform()
    detections = metadata.get("detections") or []
    projected_persons: list[dict[str, Any]] = []
    projected_objects: list[dict[str, Any]] = []

    for idx, det in enumerate(detections):
        if not isinstance(det, dict):
            continue
        class_name = str(det.get("class_name") or "")
        if class_name not in OBJECT_CLASS_COLORS:
            continue
        center_xy = det.get("center_xy")
        if not isinstance(center_xy, list) or len(center_xy) != 2:
            continue

        geo = transformer.transform_pixel_to_geo(
            pixel_xy=(float(center_xy[0]), float(center_xy[1])),
            camera_lat=lat,
            camera_lng=lng,
            camera_id=camera_id,
            image_width=image_width,
            image_height=image_height,
            camera_angle=camera_angle,
        )
        confidence = float(det.get("confidence", 0.0))
        obj_payload = {
            "object_id": f"{camera_id}_{idx}",
            "class_name": class_name,
            "color": OBJECT_CLASS_COLORS[class_name],
            "lat": geo.lat,
            "lng": geo.lng,
            "source": geo.source,
            "confidence": confidence,
        }
        projected_objects.append(obj_payload)
        if class_name == "person":
            projected_persons.append(
                {
                    "lat": geo.lat,
                    "lng": geo.lng,
                    "source": geo.source,
                    "confidence": confidence,
                }
            )

    raw_image_url = f"/raw/{batch_id}/{folder_name}/raw.jpg"
    annotated_image_url = f"/raw/{batch_id}/{folder_name}/annotated.jpg"

    return {
        "camera_id": camera_id,
        "camera_name": str(metadata.get("camera_name") or camera_id),
        "title": str(metadata.get("title") or metadata.get("camera_name") or camera_id),
        "district": str(metadata.get("district") or ""),
        "lat": lat,
        "lng": lng,
        "angle": str(camera_angle) if camera_angle not in (None, "") else None,
        "captured_at": str(metadata.get("captured_at") or ""),
        "batch_id": batch_id,
        "folder_name": folder_name,
        "person_count": person_count,
        "vehicle_counts": vehicle_counts,
        "traffic_participant_count": traffic_participant_count,
        "density_level": density_level,
        "density_score": density_score,
        "image_width": image_width,
        "image_height": image_height,
        "model_name": str(metadata.get("model_name") or ""),
        "raw_image_url": raw_image_url,
        "annotated_image_url": annotated_image_url,
        "video_url": str(metadata.get("video_url") or ""),
        "detections": detections,
        "projected_persons": projected_persons,
        "projected_objects": projected_objects,
    }


def build_map_payload(
    batch_id: str | None,
    records: list[tuple[str, dict[str, Any]]],
    transform: CameraPerspectiveTransform | None = None,
) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    if batch_id:
        for folder_name, metadata in records:
            feature = build_map_feature(
                metadata=metadata,
                batch_id=batch_id,
                folder_name=folder_name,
                transform=transform,
            )
            if feature is not None:
                features.append(feature)

    features.sort(
        key=lambda item: (item["person_count"], item["traffic_participant_count"]),
        reverse=True,
    )

    total_persons = sum(item["person_count"] for item in features)
    total_participants = sum(item["traffic_participant_count"] for item in features)
    class_totals: dict[str, int] = {name: 0 for name in ALL_TRACKED_CLASSES}
    class_totals["person"] = total_persons
    for item in features:
        vcounts = item.get("vehicle_counts") or {}
        for cls_name in ALL_TRACKED_CLASSES:
            if cls_name != "person":
                class_totals[cls_name] += int(vcounts.get(cls_name, 0))

    density_summary = {
        "low": sum(1 for item in features if item["density_level"] == "low"),
        "medium": sum(1 for item in features if item["density_level"] == "medium"),
        "high": sum(1 for item in features if item["density_level"] == "high"),
    }

    return {
        "batch_id": batch_id,
        "center": {"lat": HCMC_CENTER_LAT, "lng": HCMC_CENTER_LNG},
        "camera_count": len(features),
        "total_persons": total_persons,
        "total_traffic_participants": total_participants,
        "class_totals": class_totals,
        "class_colors": OBJECT_CLASS_COLORS,
        "density_summary": density_summary,
        "features": features,
    }
