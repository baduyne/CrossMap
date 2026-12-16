from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from src.orchestration.client import CrossMapServiceClient, ServiceMode
from src.orchestration.transformation import CameraPerspectiveTransform, build_map_payload

DEFAULT_RAW_ROOT = Path(os.getenv("CROSSMAP_RAW_DIR", "raw")).resolve()


def list_batches(raw_root: Path = DEFAULT_RAW_ROOT) -> list[dict[str, Any]]:
    if not raw_root.exists():
        return []
    batches: list[dict[str, Any]] = []
    for entry in sorted(raw_root.iterdir(), key=lambda p: p.name, reverse=True):
        if not entry.is_dir():
            continue
        camera_dirs = [
            child
            for child in entry.iterdir()
            if child.is_dir() and (child / "metadata.json").is_file()
        ]
        if not camera_dirs:
            continue
        total_persons = 0
        total_participants = 0
        for cam_dir in camera_dirs:
            try:
                meta = json.loads((cam_dir / "metadata.json").read_text(encoding="utf-8"))
                total_persons += int(meta.get("person_count", 0))
                total_participants += int(meta.get("traffic_participant_count", 0))
            except (OSError, ValueError, TypeError):
                continue
        batches.append(
            {
                "batch_id": entry.name,
                "camera_count": len(camera_dirs),
                "total_persons": total_persons,
                "total_traffic_participants": total_participants,
            }
        )
    return batches


def load_batch_metadata(
    raw_root: Path = DEFAULT_RAW_ROOT,
    batch_id: str | None = None,
) -> tuple[str | None, list[tuple[str, dict[str, Any]]]]:
    if not raw_root.exists():
        return None, []

    target_batch_id = batch_id
    if target_batch_id is None:
        batches = list_batches(raw_root)
        if not batches:
            return None, []
        target_batch_id = str(batches[0]["batch_id"])

    batch_dir = raw_root / target_batch_id
    if not batch_dir.is_dir():
        return None, []

    records: list[tuple[str, dict[str, Any]]] = []
    for cam_dir in sorted(batch_dir.iterdir(), key=lambda p: p.name):
        if not cam_dir.is_dir():
            continue
        metadata_file = cam_dir / "metadata.json"
        if not metadata_file.is_file():
            continue
        try:
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
            if isinstance(metadata, dict):
                records.append((cam_dir.name, metadata))
        except (OSError, json.JSONDecodeError):
            continue

    return target_batch_id, records


def get_map_payload_for_batch(
    raw_root: Path = DEFAULT_RAW_ROOT,
    batch_id: str | None = None,
    transform: CameraPerspectiveTransform | None = None,
) -> dict[str, Any]:
    resolved_batch_id, records = load_batch_metadata(raw_root=raw_root, batch_id=batch_id)
    return build_map_payload(
        batch_id=resolved_batch_id,
        records=records,
        transform=transform,
    )


def run_poc_pipeline(
    limit: int | None = 8,
    page: int = 1,
    search_key: str = "",
    district: str | None = None,
    batch_id: str | None = None,
    camera_ids: list[str] | None = None,
    raw_root: Path = DEFAULT_RAW_ROOT,
    mode: ServiceMode | None = None,
    model_name: str | None = None,
    conf: float | None = None,
) -> dict[str, Any]:
    raw_root.mkdir(parents=True, exist_ok=True)
    client = CrossMapServiceClient(mode=mode, raw_root=raw_root)
    effective_limit = None if limit is None or limit <= 0 else limit

    capture_summary = client.capture_batch(
        limit=effective_limit,
        page=page,
        search_key=search_key,
        district=district,
        batch_id=batch_id,
        camera_ids=camera_ids,
    )

    resolved_batch_id = str(capture_summary["batch_id"])
    captures = list(capture_summary.get("captures") or [])
    failures = list(capture_summary.get("failures") or [])
    records: list[tuple[str, dict[str, Any]]] = []

    detect_inputs: list[tuple[Path, Path]] = []
    for capture in captures:
        raw_image_path = Path(capture["image_path"])
        annotated_path = raw_image_path.parent / "annotated.jpg"
        detect_inputs.append((raw_image_path, annotated_path))

    detect_outputs = client.detect_images_batch(
        items=detect_inputs,
        model_name=model_name,
        conf=conf,
        batch_size=16,
    )

    for capture, (raw_image_path, annotated_path), det_result in zip(
        captures, detect_inputs, detect_outputs
    ):
        cam_info = capture["camera"]
        cam_dir = raw_image_path.parent
        folder_name = str(capture.get("folder_name") or cam_dir.name)

        if isinstance(det_result, Exception):
            failures.append(
                {
                    "cam_id": str(cam_info.get("cam_id") or ""),
                    "display_name": str(cam_info.get("display_name") or ""),
                    "error": f"yolo_detection_failed: {det_result}",
                }
            )
            continue

        metadata: dict[str, Any] = {
            "batch_id": resolved_batch_id,
            "folder_name": folder_name,
            "camera_id": cam_info["cam_id"],
            "camera_name": cam_info["display_name"],
            "title": cam_info["title"],
            "code": cam_info["code"],
            "district": cam_info["district"],
            "cam_type": cam_info["cam_type"],
            "cam_status": cam_info["cam_status"],
            "management_unit": cam_info["management_unit"],
            "lat": cam_info["lat"],
            "lng": cam_info["lng"],
            "ptz": cam_info["ptz"],
            "angle": cam_info["angle"],
            "source_url": capture["source_url"],
            "video_url": cam_info["video_url"],
            "captured_at": capture["captured_at"],
            "byte_size": capture["byte_size"],
            "image_width": det_result["image_width"],
            "image_height": det_result["image_height"],
            "model_name": det_result["model_name"],
            "person_count": det_result["person_count"],
            "vehicle_counts": det_result["vehicle_counts"],
            "traffic_participant_count": det_result["traffic_participant_count"],
            "detections": det_result["detections"],
            "raw_image": raw_image_path.name,
            "annotated_image": annotated_path.name,
        }
        metadata_path = cam_dir / "metadata.json"
        metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        records.append((folder_name, metadata))

    map_payload = build_map_payload(batch_id=resolved_batch_id, records=records)
    return {
        "batch_id": resolved_batch_id,
        "mode": client.mode,
        "requested_limit": effective_limit or 0,
        "processed_count": len(records),
        "failed_count": len(failures),
        "failures": failures,
        "map_data": map_payload,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run CrossMap POC pipeline")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--all", action="store_true", dest="run_all")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--search-key", type=str, default="")
    parser.add_argument("--district", type=str, default=None)
    parser.add_argument("--mode", type=str, choices=["local", "container"], default=None)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--conf", type=float, default=None)
    parser.add_argument("--raw-dir", type=str, default=None)
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    raw_dir = Path(args.raw_dir).resolve() if args.raw_dir else DEFAULT_RAW_ROOT
    resolved_limit = 0 if args.run_all else args.limit
    output = run_poc_pipeline(
        limit=resolved_limit,
        page=args.page,
        search_key=args.search_key,
        district=args.district,
        raw_root=raw_dir,
        mode=args.mode,
        model_name=args.model,
        conf=args.conf,
    )
    print(
        json.dumps(
            {
                "batch_id": output["batch_id"],
                "mode": output["mode"],
                "processed_count": output["processed_count"],
                "failed_count": output["failed_count"],
                "total_persons": output["map_data"]["total_persons"],
                "total_traffic_participants": output["map_data"][
                    "total_traffic_participants"
                ],
                "class_totals": output["map_data"]["class_totals"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
