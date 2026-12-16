FROM python:3.12-slim

WORKDIR /app

ENV PYTHONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV CROSSMAP_YOLO_MODEL=yolo11n.pt

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

ENV PATH="/app/.venv/bin:$PATH"

COPY src/__init__.py ./src/__init__.py
COPY src/services/__init__.py ./src/services/__init__.py
COPY src/services/yolo_detector ./src/services/yolo_detector

EXPOSE 8002

CMD ["uvicorn", "src.services.yolo_detector.server:app", "--host", "0.0.0.0", "--port", "8002"]
