from __future__ import annotations

import os
import threading
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import openvino as ov
from PIL import Image, ImageDraw, ImageFont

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
_CORE: ov.Core | None = None
_MODEL_CACHE: dict[str, tuple[ov.CompiledModel, int, int]] = {}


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
    return os.getenv(
        "CROSSMAP_YOLO_MODEL",
        "/app/models/yolo11n_openvino_model/yolo11n.xml",
    )


def get_default_confidence() -> float:
    return float(os.getenv("CROSSMAP_YOLO_CONF", "0.25"))


def _resolve_xml_path(model_name: str) -> Path:
    path = Path(model_name)
    if path.is_dir():
        xml_files = sorted(path.glob("*.xml"))
        if not xml_files:
            raise FileNotFoundError(f"No OpenVINO .xml model found in {path}")
        return xml_files[0]
    if not path.is_file():
        raise FileNotFoundError(f"OpenVINO model file not found: {path}")
    return path


def load_yolo_model(
    model_name: str | None = None,
) -> tuple[ov.CompiledModel, int, int]:
    global _CORE
    resolved_name = model_name or get_default_model_name()
    with _MODEL_LOCK:
        cached = _MODEL_CACHE.get(resolved_name)
        if cached is not None:
            return cached
        if _CORE is None:
            _CORE = ov.Core()
        xml_path = _resolve_xml_path(resolved_name)
        model = _CORE.read_model(str(xml_path))
        input_shape = model.input(0).partial_shape
        input_h = int(input_shape[2].get_length()) if input_shape[2].is_static else 640
        input_w = int(input_shape[3].get_length()) if input_shape[3].is_static else 640
        device = os.getenv("OPENVINO_DEVICE", "CPU")
        compiled = _CORE.compile_model(model, device_name=device)
        entry = (compiled, input_h, input_w)
        _MODEL_CACHE[resolved_name] = entry
        return entry


def _letterbox(
    image_rgb: np.ndarray,
    new_shape: tuple[int, int],
) -> tuple[np.ndarray, float, float, float]:
    orig_h, orig_w = image_rgb.shape[:2]
    target_h, target_w = new_shape
    ratio = min(target_w / orig_w, target_h / orig_h)
    resized_w = int(round(orig_w * ratio))
    resized_h = int(round(orig_h * ratio))
    pad_w = (target_w - resized_w) / 2.0
    pad_h = (target_h - resized_h) / 2.0

    if (orig_w, orig_h) != (resized_w, resized_h):
        resized = cv2.resize(
            image_rgb,
            (resized_w, resized_h),
            interpolation=cv2.INTER_LINEAR,
        )
    else:
        resized = image_rgb

    top = int(round(pad_h - 0.1))
    bottom = int(round(pad_h + 0.1))
    left = int(round(pad_w - 0.1))
    right = int(round(pad_w + 0.1))
    padded = cv2.copyMakeBorder(
        resized,
        top,
        bottom,
        left,
        right,
        cv2.BORDER_CONSTANT,
        value=(114, 114, 114),
    )
    return padded, ratio, float(left), float(top)


def _render_annotations(
    image: Image.Image,
    detections: list[DetectionItem],
    person_count: int,
    vehicle_counts: dict[str, int],
) -> Image.Image:
    canvas = image.copy()
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    for det in detections:
        x1, y1, x2, y2 = det.bbox_xyxy
        color = CLASS_COLORS.get(det.class_name, (255, 255, 255))
        draw.rectangle([x1, y1, x2, y2], outline=color, width=2)
        label = f"{det.class_name} {det.confidence:.2f}"
        text_bbox = draw.textbbox((x1, max(0.0, y1 - 12.0)), label, font=font)
        draw.rectangle(text_bbox, fill=color)
        draw.text((x1, max(0.0, y1 - 12.0)), label, fill=(255, 255, 255), font=font)

    summary = (
        f"person={person_count} | "
        + " ".join(f"{name}={vehicle_counts.get(name, 0)}" for name in VEHICLE_CLASS_NAMES)
    )
    summary_bbox = draw.textbbox((6, 6), summary, font=font)
    draw.rectangle(
        [summary_bbox[0] - 4, summary_bbox[1] - 2, summary_bbox[2] + 4, summary_bbox[3] + 2],
        fill=(15, 23, 42),
    )
    draw.text((6, 6), summary, fill=(248, 250, 252), font=font)
    return canvas


def _run_inference_on_pil(
    image: Image.Image,
    model_name: str | None = None,
    conf: float | None = None,
    iou_threshold: float = 0.45,
    output_annotated_path: str | Path | None = None,
) -> DetectionResult:
    resolved_model_name = model_name or get_default_model_name()
    resolved_conf = conf if conf is not None else get_default_confidence()
    compiled, input_h, input_w = load_yolo_model(resolved_model_name)

    rgb_image = image.convert("RGB")
    img_width, img_height = rgb_image.size
    rgb_np = np.asarray(rgb_image)

    padded, ratio, pad_x, pad_y = _letterbox(rgb_np, (input_h, input_w))
    blob = padded.astype(np.float32) / 255.0
    blob = np.transpose(blob, (2, 0, 1))[np.newaxis, ...]

    output_tensor = compiled([blob])[compiled.output(0)]
    preds = np.squeeze(output_tensor, axis=0)
    if preds.shape[0] < preds.shape[1]:
        preds = preds.T

    target_class_ids = list(TRAFFIC_CLASSES.keys())
    scores_matrix = preds[:, 4:]
    selected_scores = scores_matrix[:, target_class_ids]
    best_idx = np.argmax(selected_scores, axis=1)
    best_conf = selected_scores[np.arange(selected_scores.shape[0]), best_idx]
    mask = best_conf >= resolved_conf

    detections: list[DetectionItem] = []
    vehicle_counts: dict[str, int] = {name: 0 for name in VEHICLE_CLASS_NAMES}
    person_count = 0

    if np.any(mask):
        filtered_boxes = preds[mask, :4]
        filtered_conf = best_conf[mask]
        filtered_cls = np.array(target_class_ids)[best_idx[mask]]

        cx = filtered_boxes[:, 0]
        cy = filtered_boxes[:, 1]
        bw = filtered_boxes[:, 2]
        bh = filtered_boxes[:, 3]

        x1 = np.clip((cx - bw / 2.0 - pad_x) / ratio, 0.0, float(img_width))
        y1 = np.clip((cy - bh / 2.0 - pad_y) / ratio, 0.0, float(img_height))
        x2 = np.clip((cx + bw / 2.0 - pad_x) / ratio, 0.0, float(img_width))
        y2 = np.clip((cy + bh / 2.0 - pad_y) / ratio, 0.0, float(img_height))

        nms_boxes = np.stack([x1, y1, x2 - x1, y2 - y1], axis=1).tolist()
        indices = cv2.dnn.NMSBoxes(
            bboxes=nms_boxes,
            scores=filtered_conf.tolist(),
            score_threshold=resolved_conf,
            nms_threshold=iou_threshold,
        )

        if len(indices) > 0:
            for idx in np.array(indices).flatten().tolist():
                cls_id = int(filtered_cls[idx])
                class_name = TRAFFIC_CLASSES[cls_id]
                confidence = float(filtered_conf[idx])
                bx1 = round(float(x1[idx]), 2)
                by1 = round(float(y1[idx]), 2)
                bx2 = round(float(x2[idx]), 2)
                by2 = round(float(y2[idx]), 2)
                center_x = round((bx1 + bx2) / 2.0, 2)
                center_y = round((by1 + by2) / 2.0, 2)
                detections.append(
                    DetectionItem(
                        class_id=cls_id,
                        class_name=class_name,
                        confidence=round(confidence, 4),
                        bbox_xyxy=[bx1, by1, bx2, by2],
                        center_xy=[center_x, center_y],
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
        model_name=Path(resolved_model_name).name,
        image_width=img_width,
        image_height=img_height,
        person_count=person_count,
        vehicle_counts=vehicle_counts,
        traffic_participant_count=traffic_participant_count,
        detections=detections,
        annotated_image_path=annotated_path_str,
    )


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
