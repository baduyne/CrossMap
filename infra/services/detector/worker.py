from __future__ import annotations

import logging
import os
import signal
import tempfile
from pathlib import Path
from typing import Any

from infra.services.detector.detector import detect_image_bytes, load_yolo_model
from src.clients.kafka import KafkaConsumerClient, KafkaProducerClient
from src.clients.postgres import PostgresClient
from src.clients.rustfs import RustFSClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("crossmap.yolo_worker")

_STOP_REQUESTED = False


def _handle_signal(signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    logger.info("received signal=%d stopping after current batch", signum)
    _STOP_REQUESTED = True


def _calculate_density_level(person_count: int, traffic_participant_count: int) -> str:
    if person_count >= 10 or traffic_participant_count >= 25:
        return "high"
    if person_count >= 3 or traffic_participant_count >= 10:
        return "medium"
    return "low"


def _calculate_density_score(person_count: int, traffic_participant_count: int) -> float:
    weighted = person_count * 1.5 + max(0, traffic_participant_count - person_count) * 0.5
    return round(min(100.0, weighted * 3.0), 2)


def _process_one_capture(
    payload: dict[str, Any],
    rustfs_client: RustFSClient,
    postgres_client: PostgresClient,
    model_name: str,
    conf: float,
) -> dict[str, Any]:
    capture_id = int(payload["capture_id"])
    batch_id = str(payload["batch_id"])
    cam_id = str(payload["cam_id"])
    folder_name = str(payload["folder_name"])
    raw_image_uri = str(payload["raw_image_path"])

    image_bytes = rustfs_client.get_bytes_by_uri(raw_image_uri)

    with tempfile.TemporaryDirectory() as tmp_dir:
        annotated_tmp_path = Path(tmp_dir) / "annotated.jpg"
        det = detect_image_bytes(
            image_bytes=image_bytes,
            output_annotated_path=annotated_tmp_path,
            model_name=model_name,
            conf=conf,
        )
        annotated_bytes = annotated_tmp_path.read_bytes()

    rustfs_client.ensure_bucket()
    annotated_key = f"{batch_id}/{folder_name}/annotated.jpg"
    annotated_uri = rustfs_client.put_bytes(
        key=annotated_key,
        body=annotated_bytes,
        content_type="image/jpeg",
    )

    density_level = _calculate_density_level(
        det.person_count,
        det.traffic_participant_count,
    )
    density_score = _calculate_density_score(
        det.person_count,
        det.traffic_participant_count,
    )

    detection_row = {
        "capture_id": capture_id,
        "batch_id": batch_id,
        "cam_id": cam_id,
        "model_name": det.model_name,
        "person_count": det.person_count,
        "traffic_participant_count": det.traffic_participant_count,
        "vehicle_counts": det.vehicle_counts,
        "detections": [item.to_dict() for item in det.detections],
        "annotated_image_path": annotated_uri,
        "density_level": density_level,
        "density_score": density_score,
    }
    detection_id = postgres_client.upsert_detection(detection_row)
    return {
        "detection_id": detection_id,
        "capture_id": capture_id,
        "cam_id": cam_id,
        "person_count": det.person_count,
        "traffic_participant_count": det.traffic_participant_count,
        "annotated_image_path": annotated_uri,
    }


def run_worker(once: bool = False) -> None:
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    bootstrap_servers = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092")
    input_topic = os.getenv("KAFKA_CAPTURE_TOPIC", "crossmap.public.camera_captures")
    dlq_topic = os.getenv("KAFKA_DLQ_TOPIC", "crossmap.detections.dlq")
    group_id = os.getenv("KAFKA_GROUP_ID", "crossmap-yolo-workers")
    batch_size = int(os.getenv("YOLO_WORKER_BATCH_SIZE", "8"))
    poll_timeout = float(os.getenv("YOLO_WORKER_POLL_TIMEOUT", "1.0"))
    model_name = os.getenv("CROSSMAP_YOLO_MODEL", "yolo11n.pt")
    conf = float(os.getenv("CROSSMAP_YOLO_CONF", "0.25"))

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
    consumer = KafkaConsumerClient(
        bootstrap_servers=bootstrap_servers,
        group_id=group_id,
        topics=[input_topic],
    )
    producer = KafkaProducerClient(bootstrap_servers=bootstrap_servers)

    load_yolo_model(model_name)
    logger.info(
        "yolo worker ready topic=%s group=%s model=%s batch_size=%d",
        input_topic,
        group_id,
        model_name,
        batch_size,
    )

    try:
        while not _STOP_REQUESTED:
            batch = consumer.poll_batch(max_messages=batch_size, timeout=poll_timeout)
            if not batch:
                if once:
                    break
                continue

            processed = 0
            failed = 0
            for record in batch:
                payload = record["value"]
                op = str(payload.get("__op", "c"))
                if op not in ("c", "r", "u"):
                    continue
                try:
                    result = _process_one_capture(
                        payload=payload,
                        rustfs_client=rustfs_client,
                        postgres_client=postgres_client,
                        model_name=model_name,
                        conf=conf,
                    )
                    processed += 1
                    logger.info(
                        "detected capture_id=%d cam_id=%s persons=%d participants=%d",
                        result["capture_id"],
                        result["cam_id"],
                        result["person_count"],
                        result["traffic_participant_count"],
                    )
                except Exception as exc:
                    failed += 1
                    logger.exception(
                        "failed capture offset=%d error=%s",
                        record["offset"],
                        exc,
                    )
                    producer.publish_json(
                        topic=dlq_topic,
                        key=str(payload.get("cam_id") or ""),
                        payload={
                            "source_topic": record["topic"],
                            "partition": record["partition"],
                            "offset": record["offset"],
                            "error": str(exc),
                            "payload": payload,
                        },
                    )

            producer.flush()
            consumer.commit()
            logger.info(
                "committed kafka batch size=%d processed=%d failed=%d",
                len(batch),
                processed,
                failed,
            )
            if once:
                break
    finally:
        producer.flush()
        consumer.close()
        logger.info("yolo worker stopped")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="CrossMap YOLO Kafka consumer worker")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    run_worker(once=args.once)
