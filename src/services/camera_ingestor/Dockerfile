FROM python:3.12-slim

WORKDIR /app

ENV PYTHONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV CROSSMAP_RAW_DIR=/app/raw

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

ENV PATH="/app/.venv/bin:$PATH"

COPY src/__init__.py ./src/__init__.py
COPY src/services/__init__.py ./src/services/__init__.py
COPY src/services/camera_ingestor ./src/services/camera_ingestor

EXPOSE 8001

CMD ["uvicorn", "src.services.camera_ingestor.server:app", "--host", "0.0.0.0", "--port", "8001"]
