FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_DEFAULT_INDEX=https://pypi.org/simple \
    DROP_ROUTE_DB=/app/data/drop-route.db

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY drop_route ./drop_route
COPY templates ./templates
COPY static ./static
COPY prompts ./prompts
COPY migrations ./migrations
COPY alembic.ini ./
COPY data/seed.json data/travel_matrix.csv ./data/

RUN pip install --no-cache-dir uv==0.13.10 \
    && uv sync --locked --no-dev \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"]

CMD ["uv", "run", "--no-dev", "python", "-m", "drop_route", "web", "--host", "0.0.0.0", "--port", "8000"]
