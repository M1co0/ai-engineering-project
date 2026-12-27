# API image for the Palengke service: GET /, /health, /version, /metrics.
# The metrics endpoint reads the committed digest and forecast backtest files.
# The DuckDB warehouse is not in the image, so the data-quality gauge is left out.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PALENGKE_ENVIRONMENT=production

WORKDIR /app

# LightGBM (imported with the forecast module) needs the OpenMP runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

COPY data/digest ./data/digest
COPY data/forecast ./data/forecast

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080
CMD ["uvicorn", "palengke.main:app", "--host", "0.0.0.0", "--port", "8080"]
