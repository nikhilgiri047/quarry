# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    QUARRY_DATA_DIR=/data

WORKDIR /app

# Build the wheel in a throwaway stage so the runtime image carries no toolchain.
FROM base AS build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-compile --prefix=/install ".[dev]" \
    && rm -rf /install/lib/python3.12/site-packages/pytest* \
              /install/lib/python3.12/site-packages/_pytest \
              /install/lib/python3.12/site-packages/ruff*

FROM base AS runtime
COPY --from=build /install /usr/local

RUN useradd --create-home --uid 10001 quarry \
    && mkdir -p /data \
    && chown -R quarry:quarry /data
USER quarry

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "quarry.api.app:app", \
     "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
