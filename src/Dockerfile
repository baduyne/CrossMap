FROM python:3.12-slim

WORKDIR /app

ENV PYTHONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

RUN pip install --no-cache-dir \
    "httpx>=0.28.0" \
    "pillow>=11.0.0" \
    "psycopg[binary]>=3.2.0" \
    "boto3>=1.35.0"

COPY src ./src

CMD ["python", "-m", "src.ingestion"]
