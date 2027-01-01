FROM python:3.12-slim

WORKDIR /app

ENV PYTHONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV CROSSMAP_YOLO_MODEL=/app/models/yolo11n_openvino_model/yolo11n.xml
ENV CROSSMAP_YOLO_CONF=0.25
ENV OPENVINO_DEVICE=CPU

RUN pip install --no-cache-dir \
    "openvino>=2024.4.0" \
    "opencv-python-headless>=4.10.0" \
    "numpy>=1.26.0" \
    "pillow>=11.0.0" \
    "psycopg[binary]>=3.2.0" \
    "boto3>=1.35.0" \
    "confluent-kafka>=2.6.0"

COPY src/clients ./src/clients
RUN touch ./src/__init__.py
COPY infra/services/detector ./infra/services/detector
COPY infra/services/detector/models ./models
RUN touch ./infra/__init__.py ./infra/services/__init__.py

CMD ["python", "-m", "infra.services.detector.worker"]
