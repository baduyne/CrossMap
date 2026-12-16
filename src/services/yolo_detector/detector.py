from __future__ import annotations

import os
import threading
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO

TRAFFIC_CLASSES: dict[int, str] = {
    0: "person",
    1: "bicycle",
    2: "car",
    3: "motorcycle",
    5: "bus",
    7: "truck",
}

VEHICLE_CLASS_NAMES: tuple[str, ...] = (
    "bicycle",
    "car",
    "motorcycle",
    "bus",
    "truck",
)

CLASS_COLORS: dict[str, tuple[int, int, int]] = {
    "person": (239, 68, 68),
    "bicycle": (34, 197, 94),
    "car": (59, 130, 246),
    "motorcycle": (245, 158, 11),
    "bus": (168, 85, 247),
    "truck": (6, 182, 212),
}

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, YOLO] = {}


@dataclass(slots=True)
class DetectionItem:
    class_id: int
    class_name: str
    confidence: float
    bbox_xyxy: list[float]
    center_xy: list[float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DetectionResult:
    model_name: str
    image_width: int
    image_height: int
    person_count: int
    vehicle_counts: dict[str, int]
    traffic_participant_count: int
    detections: list[DetectionItem]
    annotated_image_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "person_count": self.person_count,
            "vehicle_counts": self.vehicle_counts,
            "traffic_participant_count": self.traffic_participant_count,
            "detections": [item.to_dict() for item in self.detections],
            "annotated_image_path": self.annotated_image_path,
        }


def get_default_model_name() -> str:
    return os.getenv("CROSSMAP_YOLO_MODEL", "yolo11n.pt")


def get_default_confidence() -> float:
    return float(os.getenv("CROSSMAP_YOLO_CONF", "0.25"))


def is_model_loaded(model_name: str | None = None) -> bool:
    target = model_name or get_default_model_name()
    return target in _MODEL_CACHE


def load_yolo_model(model_name: str | None = None) -> YOLO:
    target = model_name or get_default_model_name()
    with _MODEL_LOCK:
        model = _MODEL_CACHE.get(target)
        if model is None:
            model = YOLO(target)
            _MODEL_CACHE[target] = model
        return model


def _render_annotations(
    image: Image.Image,
    detections: list[DetectionItem],
    person_count: int,
    vehicle_counts: dict[str, int],
) -> Image.Image:
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    width, height = canvas.size
    stroke = max(2, int(min(width, height) / 240))

    for det in detections:
        x1, y1, x2, y2 = det.bbox_xyxy
        color = CLASS_COLORS.get(det.class_name, (255, 255, 255))
        draw.rectangle([x1, y1, x2, y2], outline=color, width=stroke)

        label = f"{det.class_name} {det.confidence:.2f}"
        text_box = draw.textbbox((0, 0), label, font=font)
        text_w = text_box[2] - text_box[0]
        text_h = text_box[3] - text_box[1]
        pad_x = 4
        pad_y = 2
        tag_y1 = max(0.0, y1 - text_h - pad_y * 2)
        tag_y2 = tag_y1 + text_h + pad_y * 2
        tag_x1 = max(0.0, x1)
        tag_x2 = min(float(width), tag_x1 + text_w + pad_x * 2)

        draw.rectangle([tag_x1, tag_y1, tag_x2, tag_y2], fill=color)
        draw.text((tag_x1 + pad_x, tag_y1 + pad_y), label, fill=(255, 255, 255), font=font)

    total_vehicles = sum(vehicle_counts.values())
    banner_text = f"Persons: {person_count} | Vehicles: {total_vehicles}"
    banner_box = draw.textbbox((0, 0), banner_text, font=font)
    banner_w = banner_box[2] - banner_box[0]
    banner_h = banner_box[3] - banner_box[1]
    draw.rectangle(
        [8, 8, 8 + banner_w + 16, 8 + banner_h + 10],
        fill=(15, 23, 42),
        outline=(56, 189, 248),
        width=1,
    )
    draw.text((16, 13), banner_text, fill=(248, 250, 252), font=font)
    return canvas


def _run_inference_on_pil(
    image: Image.Image,
    model_name: str | None = None,
    conf: float | None = None,
    output_annotated_path: str | Path | None = None,
) -> DetectionResult:
    resolved_model_name = model_name or get_default_model_name()
    resolved_conf = conf if conf is not None else get_default_confidence()
    model = load_yolo_model(resolved_model_name)

    rgb_image = image.convert("RGB")
    img_width, img_height = rgb_image.size
    results = model.predict(
        source=rgb_image,
        conf=resolved_conf,
        classes=list(TRAFFIC_CLASSES.keys()),
        verbose=False,
    )

    detections: list[DetectionItem] = []
    vehicle_counts: dict[str, int] = {name: 0 for name in VEHICLE_CLASS_NAMES}
    person_count = 0

    if results:
        boxes = results[0].boxes
        if boxes is not None:
            for box in boxes:
                cls_id = int(box.cls[0].item())
                class_name = TRAFFIC_CLASSES.get(cls_id)
                if class_name is None:
                    continue
                confidence = float(box.conf[0].item())
                x1, y1, x2, y2 = [round(float(v), 2) for v in box.xyxy[0].tolist()]
                cx = round((x1 + x2) / 2.0, 2)
                cy = round((y1 + y2) / 2.0, 2)
                detections.append(
                    DetectionItem(
                        class_id=cls_id,
                        class_name=class_name,
                        confidence=round(confidence, 4),
                        bbox_xyxy=[x1, y1, x2, y2],
                        center_xy=[cx, cy],
                    )
                )
                if class_name == "person":
                    person_count += 1
                elif class_name in vehicle_counts:
                    vehicle_counts[class_name] += 1

    annotated_path_str: str | None = None
    if output_annotated_path is not None:
        target_path = Path(output_annotated_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        annotated = _render_annotations(
            image=rgb_image,
            detections=detections,
            person_count=person_count,
            vehicle_counts=vehicle_counts,
        )
        annotated.save(target_path, format="JPEG", quality=92)
        annotated_path_str = str(target_path)

    traffic_participant_count = person_count + sum(vehicle_counts.values())
    return DetectionResult(
        model_name=resolved_model_name,
        image_width=img_width,
        image_height=img_height,
        person_count=person_count,
        vehicle_counts=vehicle_counts,
        traffic_participant_count=traffic_participant_count,
        detections=detections,
        annotated_image_path=annotated_path_str,
    )


def detect_image(
    image_path: str | Path,
    output_annotated_path: str | Path | None = None,
    model_name: str | None = None,
    conf: float | None = None,
) -> DetectionResult:
    source_path = Path(image_path)
    if not source_path.is_file():
        raise FileNotFoundError(f"Image file not found: {source_path}")
    with Image.open(source_path) as img:
        return _run_inference_on_pil(
            image=img,
            model_name=model_name,
            conf=conf,
            output_annotated_path=output_annotated_path,
        )


def detect_images_batch(
    items: list[tuple[str | Path, str | Path | None]],
    model_name: str | None = None,
    conf: float | None = None,
    batch_size: int = 16,
) -> list[DetectionResult | Exception]:
    resolved_model_name = model_name or get_default_model_name()
    resolved_conf = conf if conf is not None else get_default_confidence()
    model = load_yolo_model(resolved_model_name)
    outputs: list[DetectionResult | Exception] = [
        RuntimeError("not_processed") for _ in items
    ]

    for start in range(0, len(items), max(1, batch_size)):
        chunk = items[start : start + max(1, batch_size)]
        loaded_images: list[tuple[int, Image.Image, str | Path | None]] = []
        for offset, (img_path, out_path) in enumerate(chunk):
            global_idx = start + offset
            source_path = Path(img_path)
            if not source_path.is_file():
                outputs[global_idx] = FileNotFoundError(
                    f"Image file not found: {source_path}"
                )
                continue
            try:
                with Image.open(source_path) as img:
                    loaded_images.append((global_idx, img.convert("RGB"), out_path))
            except Exception as exc:
                outputs[global_idx] = exc

        if not loaded_images:
            continue

        pil_sources = [entry[1] for entry in loaded_images]
        results = model.predict(
            source=pil_sources,
            conf=resolved_conf,
            classes=list(TRAFFIC_CLASSES.keys()),
            verbose=False,
        )

        for entry_idx, (global_idx, rgb_image, out_path) in enumerate(loaded_images):
            img_width, img_height = rgb_image.size
            detections: list[DetectionItem] = []
            vehicle_counts: dict[str, int] = {name: 0 for name in VEHICLE_CLASS_NAMES}
            person_count = 0

            res = results[entry_idx] if entry_idx < len(results) else None
            boxes = res.boxes if res is not None else None
            if boxes is not None:
                for box in boxes:
                    cls_id = int(box.cls[0].item())
                    class_name = TRAFFIC_CLASSES.get(cls_id)
                    if class_name is None:
                        continue
                    confidence = float(box.conf[0].item())
                    x1, y1, x2, y2 = [round(float(v), 2) for v in box.xyxy[0].tolist()]
                    cx = round((x1 + x2) / 2.0, 2)
                    cy = round((y1 + y2) / 2.0, 2)
                    detections.append(
                        DetectionItem(
                            class_id=cls_id,
                            class_name=class_name,
                            confidence=round(confidence, 4),
                            bbox_xyxy=[x1, y1, x2, y2],
                            center_xy=[cx, cy],
                        )
                    )
                    if class_name == "person":
                        person_count += 1
                    elif class_name in vehicle_counts:
                        vehicle_counts[class_name] += 1

            annotated_path_str: str | None = None
            if out_path is not None:
                target_path = Path(out_path)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                annotated = _render_annotations(
                    image=rgb_image,
                    detections=detections,
                    person_count=person_count,
                    vehicle_counts=vehicle_counts,
                )
                annotated.save(target_path, format="JPEG", quality=92)
                annotated_path_str = str(target_path)

            traffic_participant_count = person_count + sum(vehicle_counts.values())
            outputs[global_idx] = DetectionResult(
                model_name=resolved_model_name,
                image_width=img_width,
                image_height=img_height,
                person_count=person_count,
                vehicle_counts=vehicle_counts,
                traffic_participant_count=traffic_participant_count,
                detections=detections,
                annotated_image_path=annotated_path_str,
            )

    return outputs


def detect_image_bytes(
    image_bytes: bytes,
    output_annotated_path: str | Path | None = None,
    model_name: str | None = None,
    conf: float | None = None,
) -> DetectionResult:
    with Image.open(BytesIO(image_bytes)) as img:
        return _run_inference_on_pil(
            image=img,
            model_name=model_name,
            conf=conf,
            output_annotated_path=output_annotated_path,
        )
