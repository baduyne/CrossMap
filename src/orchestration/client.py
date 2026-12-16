from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from src.services.camera_ingestor.fetcher import (
    CameraRecord,
    capture_cameras_batch,
    fetch_camera_list,
)
from src.services.container_client import ContainerClient
from src.services.yolo_detector.detector import (
    detect_image,
    detect_images_batch,
    get_default_model_name,
)

ServiceMode = Literal["local", "container"]


def resolve_service_mode(mode: ServiceMode | None = None) -> ServiceMode:
    if mode is not None:
        if mode not in ("local", "container"):
            raise ValueError(f"Unsupported service mode: {mode}")
        return mode
    env_mode = os.getenv("CROSSMAP_SERVICE_MODE", "local").strip().lower()
    if env_mode == "container":
        return "container"
    return "local"


class CrossMapServiceClient:
    def __init__(
        self,
        mode: ServiceMode | None = None,
        raw_root: Path | None = None,
        container_client: ContainerClient | None = None,
    ) -> None:
        self.mode: ServiceMode = resolve_service_mode(mode)
        self.raw_root: Path = (
            raw_root or Path(os.getenv("CROSSMAP_RAW_DIR", "raw"))
        ).resolve()
        self.container_client = container_client or ContainerClient()

    def fetch_cameras(
        self,
        page: int = 1,
        limit: int = 50,
        search_key: str = "",
        district: str | None = None,
    ) -> list[CameraRecord]:
        if self.mode == "container":
            payload = self.container_client.fetch_cameras(
                page=page,
                limit=limit,
                search_key=search_key,
                district=district,
            )
            return [
                CameraRecord(**item)
                for item in payload.get("cameras", [])
                if isinstance(item, dict)
            ]

        return fetch_camera_list(
            page=page,
            limit=limit,
            search_key=search_key,
            district=district,
        )

    def capture_batch(
        self,
        limit: int | None = 8,
        page: int = 1,
        search_key: str = "",
        district: str | None = None,
        batch_id: str | None = None,
        camera_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        effective_limit = None if limit is None or limit <= 0 else limit
        if self.mode == "container":
            return self.container_client.capture_batch(
                limit=effective_limit or 1000,
                page=page,
                search_key=search_key,
                district=district,
                batch_id=batch_id,
                camera_ids=camera_ids,
            )

        fetch_limit = 1000 if effective_limit is None else max(effective_limit * 3, 50)
        cameras = fetch_camera_list(
            page=page,
            limit=fetch_limit,
            search_key=search_key,
            district=district,
        )
        if camera_ids:
            requested = set(camera_ids)
            cameras = [cam for cam in cameras if cam.cam_id in requested]

        resolved_batch_id, captures, failures = capture_cameras_batch(
            cameras=cameras,
            raw_root=self.raw_root,
            batch_id=batch_id,
            limit=effective_limit,
        )
        return {
            "batch_id": resolved_batch_id,
            "captured_count": len(captures),
            "failed_count": len(failures),
            "captures": [item.to_dict() for item in captures],
            "failures": failures,
        }

    def detect_image(
        self,
        image_path: str | Path,
        output_annotated_path: str | Path | None = None,
        model_name: str | None = None,
        conf: float | None = None,
    ) -> dict[str, Any]:
        if self.mode == "container":
            return self.container_client.detect_image(
                image_path=str(image_path),
                output_annotated_path=(
                    str(output_annotated_path) if output_annotated_path else None
                ),
                model_name=model_name,
                conf=conf,
            )

        result = detect_image(
            image_path=image_path,
            output_annotated_path=output_annotated_path,
            model_name=model_name,
            conf=conf,
        )
        return result.to_dict()

    def detect_images_batch(
        self,
        items: list[tuple[str | Path, str | Path | None]],
        model_name: str | None = None,
        conf: float | None = None,
        batch_size: int = 16,
    ) -> list[dict[str, Any] | Exception]:
        if self.mode == "container":
            results: list[dict[str, Any] | Exception] = []
            for img_path, out_path in items:
                try:
                    results.append(
                        self.detect_image(
                            image_path=img_path,
                            output_annotated_path=out_path,
                            model_name=model_name,
                            conf=conf,
                        )
                    )
                except Exception as exc:
                    results.append(exc)
            return results

        raw_results = detect_images_batch(
            items=items,
            model_name=model_name,
            conf=conf,
            batch_size=batch_size,
        )
        return [
            item if isinstance(item, Exception) else item.to_dict()
            for item in raw_results
        ]

    def health_status(self) -> dict[str, Any]:
        status = self.container_client.get_system_status(mode=self.mode)
        status["local_capabilities"] = {
            "camera_ingestor": "ready",
            "yolo_detector": get_default_model_name(),
            "raw_root": str(self.raw_root),
        }
        return status
