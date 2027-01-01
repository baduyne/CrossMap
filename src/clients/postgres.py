from __future__ import annotations

from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

UPSERT_CAMERA_SQL = """
INSERT INTO cameras (
    cam_id,
    title,
    display_name,
    code,
    district,
    cam_type,
    cam_status,
    management_unit,
    lat,
    lng,
    snapshot_url,
    video_url,
    ptz,
    angle,
    updated_at
)
VALUES (
    %(cam_id)s,
    %(title)s,
    %(display_name)s,
    %(code)s,
    %(district)s,
    %(cam_type)s,
    %(cam_status)s,
    %(management_unit)s,
    %(lat)s,
    %(lng)s,
    %(snapshot_url)s,
    %(video_url)s,
    %(ptz)s,
    %(angle)s,
    NOW()
)
ON CONFLICT (cam_id) DO UPDATE SET
    title = EXCLUDED.title,
    display_name = EXCLUDED.display_name,
    code = EXCLUDED.code,
    district = EXCLUDED.district,
    cam_type = EXCLUDED.cam_type,
    cam_status = EXCLUDED.cam_status,
    management_unit = EXCLUDED.management_unit,
    lat = EXCLUDED.lat,
    lng = EXCLUDED.lng,
    snapshot_url = EXCLUDED.snapshot_url,
    video_url = EXCLUDED.video_url,
    ptz = EXCLUDED.ptz,
    angle = EXCLUDED.angle,
    updated_at = NOW();
"""

INSERT_CAPTURE_SQL = """
INSERT INTO camera_captures (
    batch_id,
    cam_id,
    folder_name,
    captured_at,
    source_url,
    raw_image_path,
    image_width,
    image_height,
    byte_size
)
VALUES (
    %(batch_id)s,
    %(cam_id)s,
    %(folder_name)s,
    %(captured_at)s,
    %(source_url)s,
    %(raw_image_path)s,
    %(image_width)s,
    %(image_height)s,
    %(byte_size)s
)
ON CONFLICT (batch_id, cam_id) DO NOTHING
RETURNING capture_id, cam_id;
"""

UPSERT_DETECTION_SQL = """
INSERT INTO camera_detections (
    capture_id,
    batch_id,
    cam_id,
    model_name,
    person_count,
    traffic_participant_count,
    vehicle_counts,
    detections,
    annotated_image_path,
    density_level,
    density_score,
    processed_at
)
VALUES (
    %(capture_id)s,
    %(batch_id)s,
    %(cam_id)s,
    %(model_name)s,
    %(person_count)s,
    %(traffic_participant_count)s,
    %(vehicle_counts)s,
    %(detections)s,
    %(annotated_image_path)s,
    %(density_level)s,
    %(density_score)s,
    NOW()
)
ON CONFLICT (capture_id) DO UPDATE SET
    model_name = EXCLUDED.model_name,
    person_count = EXCLUDED.person_count,
    traffic_participant_count = EXCLUDED.traffic_participant_count,
    vehicle_counts = EXCLUDED.vehicle_counts,
    detections = EXCLUDED.detections,
    annotated_image_path = EXCLUDED.annotated_image_path,
    density_level = EXCLUDED.density_level,
    density_score = EXCLUDED.density_score,
    processed_at = NOW()
RETURNING detection_id;
"""


class PostgresClient:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def connect(self) -> psycopg.Connection[Any]:
        return psycopg.connect(self.database_url)

    def upsert_cameras(self, camera_rows: Iterable[dict[str, Any]]) -> int:
        rows = list(camera_rows)
        if not rows:
            return 0
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(UPSERT_CAMERA_SQL, rows)
            conn.commit()
        return len(rows)

    def insert_captures(self, capture_rows: Iterable[dict[str, Any]]) -> list[tuple[int, str]]:
        rows = list(capture_rows)
        if not rows:
            return []
        inserted: list[tuple[int, str]] = []
        with self.connect() as conn:
            with conn.cursor() as cur:
                for params in rows:
                    cur.execute(INSERT_CAPTURE_SQL, params)
                    row = cur.fetchone()
                    if row is not None:
                        inserted.append((int(row[0]), str(row[1])))
            conn.commit()
        return inserted

    def upsert_detection(self, detection_row: dict[str, Any]) -> int:
        params = {
            **detection_row,
            "vehicle_counts": Jsonb(detection_row["vehicle_counts"]),
            "detections": Jsonb(detection_row["detections"]),
        }
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(UPSERT_DETECTION_SQL, params)
                row = cur.fetchone()
            conn.commit()
        if row is None:
            raise RuntimeError("Failed to upsert camera detection row")
        return int(row[0])
