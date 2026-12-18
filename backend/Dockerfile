FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

COPY backend/requirements-lock.txt ./requirements-lock.txt
RUN pip install --no-cache-dir --requirement requirements-lock.txt

COPY backend/app ./app
COPY backend/simulator ./simulator
COPY lab /app/lab
COPY policy /app/policy
COPY prompts /app/prompts
COPY config /app/config

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data /app/data \
    && chown -R appuser:appuser /data /app/data \
    && chown appuser:appuser /data

USER appuser
EXPOSE 8000 9900
