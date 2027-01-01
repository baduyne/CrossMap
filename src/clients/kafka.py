from __future__ import annotations

import json
import logging
from typing import Any

from confluent_kafka import Consumer, KafkaError, Producer

logger = logging.getLogger("crossmap.kafka")


class KafkaConsumerClient:
    def __init__(
        self,
        bootstrap_servers: str,
        group_id: str,
        topics: list[str],
        auto_offset_reset: str = "earliest",
        max_poll_interval_ms: int = 300000,
    ) -> None:
        self.bootstrap_servers = bootstrap_servers
        self.group_id = group_id
        self.topics = topics
        self._consumer = Consumer(
            {
                "bootstrap.servers": bootstrap_servers,
                "group.id": group_id,
                "auto.offset.reset": auto_offset_reset,
                "enable.auto.commit": False,
                "max.poll.interval.ms": max_poll_interval_ms,
            }
        )
        self._consumer.subscribe(topics)

    def poll_batch(
        self,
        max_messages: int = 8,
        timeout: float = 1.0,
    ) -> list[dict[str, Any]]:
        raw_messages = self._consumer.consume(num_messages=max_messages, timeout=timeout)
        records: list[dict[str, Any]] = []
        for msg in raw_messages:
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    continue
                logger.warning("kafka consumer error=%s", msg.error())
                continue
            raw_value = msg.value()
            if raw_value is None:
                continue
            try:
                payload = json.loads(raw_value.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.warning(
                    "invalid json topic=%s partition=%d offset=%d error=%s",
                    msg.topic(),
                    msg.partition(),
                    msg.offset(),
                    exc,
                )
                continue
            if isinstance(payload, dict):
                records.append(
                    {
                        "topic": msg.topic(),
                        "partition": msg.partition(),
                        "offset": msg.offset(),
                        "value": payload,
                    }
                )
        return records

    def commit(self) -> None:
        self._consumer.commit(asynchronous=False)

    def close(self) -> None:
        self._consumer.close()


class KafkaProducerClient:
    def __init__(self, bootstrap_servers: str) -> None:
        self.bootstrap_servers = bootstrap_servers
        self._producer = Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "acks": "all",
            }
        )

    def publish_json(
        self,
        topic: str,
        payload: dict[str, Any],
        key: str | None = None,
    ) -> None:
        encoded_value = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        encoded_key = key.encode("utf-8") if key is not None else None
        self._producer.produce(topic=topic, key=encoded_key, value=encoded_value)
        self._producer.poll(0)

    def flush(self, timeout: float = 10.0) -> None:
        self._producer.flush(timeout)
