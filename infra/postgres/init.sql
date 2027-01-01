DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'debezium') THEN
        CREATE ROLE debezium WITH LOGIN REPLICATION PASSWORD 'debezium_pass';
    END IF;
END
$$;

GRANT CONNECT ON DATABASE crossmap TO debezium;
GRANT USAGE ON SCHEMA public TO debezium;

CREATE TABLE IF NOT EXISTS cameras (
    cam_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    display_name TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    district TEXT NOT NULL DEFAULT '',
    cam_type TEXT NOT NULL DEFAULT '',
    cam_status TEXT NOT NULL DEFAULT '',
    management_unit TEXT NOT NULL DEFAULT '',
    lat DOUBLE PRECISION NOT NULL,
    lng DOUBLE PRECISION NOT NULL,
    snapshot_url TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL DEFAULT '',
    ptz BOOLEAN NOT NULL DEFAULT FALSE,
    angle TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS camera_captures (
    capture_id BIGSERIAL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    cam_id TEXT NOT NULL REFERENCES cameras(cam_id),
    folder_name TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    source_url TEXT NOT NULL,
    raw_image_path TEXT NOT NULL,
    image_width INTEGER NOT NULL,
    image_height INTEGER NOT NULL,
    byte_size INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (batch_id, cam_id)
);

CREATE TABLE IF NOT EXISTS camera_detections (
    detection_id BIGSERIAL PRIMARY KEY,
    capture_id BIGINT NOT NULL UNIQUE REFERENCES camera_captures(capture_id),
    batch_id TEXT NOT NULL,
    cam_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    person_count INTEGER NOT NULL DEFAULT 0,
    traffic_participant_count INTEGER NOT NULL DEFAULT 0,
    vehicle_counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    detections JSONB NOT NULL DEFAULT '[]'::jsonb,
    annotated_image_path TEXT NOT NULL,
    density_level TEXT NOT NULL,
    density_score DOUBLE PRECISION NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_camera_captures_batch_id
    ON camera_captures (batch_id);

CREATE INDEX IF NOT EXISTS idx_camera_detections_cam_time
    ON camera_detections (cam_id, processed_at DESC);

GRANT SELECT ON ALL TABLES IN SCHEMA public TO debezium;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO debezium;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'crossmap_pub') THEN
        CREATE PUBLICATION crossmap_pub
            FOR TABLE cameras, camera_captures, camera_detections;
    END IF;
END
$$;
