from __future__ import annotations

import argparse
import logging
import os
import time
from datetime import datetime
from typing import Any

from src.clients.postgres import PostgresClient
from src.clients.rustfs import RustFSClient
from src.fetcher import (
    HCMC_TZ,
    CameraRecord,
    capture_cameras_bytes_batch,
    fetch_camera_list,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("crossmap.ingestion")


def _build_batch_id() -> str:
    return datetime.now(tz=HCMC_TZ).strftime("%Y-%m-%d_%H-%M-%S")


def _load_env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _load_env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def build_clients() -> tuple[PostgresClient, RustFSClient]:
    database_url = os.getenv(
        "CROSSMAP_DATABASE_URL",
        "postgresql://crossmap:crossmap_pass@localhost:5432/crossmap",
    )
    rustfs_client = RustFSClient(
        endpoint_url=os.getenv("RUSTFS_ENDPOINT_URL", "http://localhost:9000"),
        access_key=os.getenv("RUSTFS_ACCESS_KEY", "rustfsadmin"),
        secret_key=os.getenv("RUSTFS_SECRET_KEY", "rustfsadmin"),
        bucket=os.getenv("RUSTFS_BUCKET", "crossmap-raw"),
    )
    postgres_client = PostgresClient(database_url=database_url)
    return postgres_client, rustfs_client


def refresh_cameras(
    postgres_client: PostgresClient,
    rustfs_client: RustFSClient,
    batch_id: str,
    limit: int,
    page: int,
    search_key: str,
    district: str | None,
) -> list[CameraRecord]:
    fetch_limit = max(limit * 3, 50)
    cameras = fetch_camera_list(
        page=page,
        limit=fetch_limit,
        search_key=search_key,
        district=district or None,
    )
    camera_rows = [cam.to_dict() for cam in cameras]
    rustfs_client.ensure_bucket()
    cameras_uri = rustfs_client.put_json(
        key=f"{batch_id}/cameras.json",
        payload=camera_rows,
    )
    upserted = postgres_client.upsert_cameras(camera_rows)
    logger.info(
        "refreshed cameras count=%d upserted=%d uri=%s",
        len(camera_rows),
        upserted,
        cameras_uri,
    )
    return cameras


def ingest_captures_batch(
    cameras: list[CameraRecord],
    postgres_client: PostgresClient,
    rustfs_client: RustFSClient,
    batch_id: str,
    limit: int,
    timeout: float,
    max_workers: int,
) -> dict[str, Any]:
    snapshots, failures = capture_cameras_bytes_batch(
        cameras=cameras,
        limit=limit,
        timeout=timeout,
        max_workers=max_workers,
    )
    rustfs_client.ensure_bucket()

    capture_rows: list[dict[str, Any]] = []
    for item in snapshots:
        camera: CameraRecord = item["camera"]
        folder_name: str = item["folder_name"]
        image_uri = rustfs_client.put_bytes(
            key=f"{batch_id}/{folder_name}/raw.jpg",
            body=item["image_bytes"],
            content_type="image/jpeg",
        )
        metadata_payload = {
            "batch_id": batch_id,
            "folder_name": folder_name,
            "captured_at": item["captured_at"],
            "source_url": item["source_url"],
            "raw_image_uri": image_uri,
            "image_width": item["image_width"],
            "image_height": item["image_height"],
            "byte_size": item["byte_size"],
            "camera": camera.to_dict(),
        }
        rustfs_client.put_json(
            key=f"{batch_id}/{folder_name}/metadata.json",
            payload=metadata_payload,
        )
        capture_rows.append(
            {
                "batch_id": batch_id,
                "cam_id": camera.cam_id,
                "folder_name": folder_name,
                "captured_at": item["captured_at"],
                "source_url": item["source_url"],
                "raw_image_path": image_uri,
                "image_width": item["image_width"],
                "image_height": item["image_height"],
                "byte_size": item["byte_size"],
            }
        )

    inserted = postgres_client.insert_captures(capture_rows)
    logger.info(
        "batch_id=%s captured=%d inserted=%d failed=%d",
        batch_id,
        len(snapshots),
        len(inserted),
        len(failures),
    )
    if failures:
        logger.warning("capture failures sample=%s", failures[:3])
    return {
        "batch_id": batch_id,
        "captured_count": len(snapshots),
        "inserted_count": len(inserted),
        "failed_count": len(failures),
    }


def run_loop(once: bool = False) -> None:
    interval_seconds = _load_env_float("INGEST_INTERVAL_SECONDS", 30.0)
    camera_refresh_seconds = _load_env_float("CAMERA_REFRESH_SECONDS", 1800.0)
    limit = _load_env_int("CAMERA_LIMIT", 8)
    page = _load_env_int("CAMERA_PAGE", 1)
    search_key = os.getenv("CAMERA_SEARCH_KEY", "")
    district = os.getenv("CAMERA_DISTRICT", "") or None
    timeout = _load_env_float("CAPTURE_TIMEOUT_SECONDS", 15.0)
    max_workers = _load_env_int("CAPTURE_MAX_WORKERS", 16)

    postgres_client, rustfs_client = build_clients()
    cached_cameras: list[CameraRecord] = []
    last_refresh_at = 0.0

    logger.info(
        "starting ingestion loop interval=%.1fs refresh=%.1fs limit=%d",
        interval_seconds,
        camera_refresh_seconds,
        limit,
    )

    while True:
        cycle_started = time.monotonic()
        batch_id = _build_batch_id()
        try:
            if not cached_cameras or (cycle_started - last_refresh_at) >= camera_refresh_seconds:
                cached_cameras = refresh_cameras(
                    postgres_client=postgres_client,
                    rustfs_client=rustfs_client,
                    batch_id=batch_id,
                    limit=limit,
                    page=page,
                    search_key=search_key,
                    district=district,
                )
                last_refresh_at = time.monotonic()

            if cached_cameras:
                ingest_captures_batch(
                    cameras=cached_cameras,
                    postgres_client=postgres_client,
                    rustfs_client=rustfs_client,
                    batch_id=batch_id,
                    limit=limit,
                    timeout=timeout,
                    max_workers=max_workers,
                )
            else:
                logger.warning("no cameras available for batch_id=%s", batch_id)
        except Exception as exc:
            logger.exception("ingestion cycle failed batch_id=%s error=%s", batch_id, exc)

        if once:
            break

        elapsed = time.monotonic() - cycle_started
        sleep_seconds = max(0.0, interval_seconds - elapsed)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)
        else:
            logger.warning(
                "ingestion cycle took %.2fs exceeding interval %.2fs",
                elapsed,
                interval_seconds,
            )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Continuous camera ingestion worker")
    parser.add_argument("--once", action="store_true")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    run_loop(once=args.once)
