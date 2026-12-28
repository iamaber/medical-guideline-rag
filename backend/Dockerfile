# ------------------------------- Builder Stage -------------------------------
FROM python:3.12-bookworm AS builder

# Install build dependencies
RUN apt-get update && apt-get install --no-install-recommends -y \
    build-essential && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Pin uv so dependency resolution is reproducible
ARG UV_VERSION=0.13.8
RUN pip install --no-cache-dir "uv==${UV_VERSION}"

WORKDIR /app

# Copy the lockfile so the build resolves exactly the committed versions
COPY pyproject.toml uv.lock ./

# Create the virtual environment from the lockfile (no dev tooling in the image)
RUN uv sync --frozen --no-dev

# ------------------------------ Production Stage -----------------------------
FROM python:3.12-slim-bookworm AS final

# Install FAISS runtime libraries and create a non-root user for security
RUN apt-get update \
    && apt-get install --no-install-recommends -y libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home appuser \
    && mkdir -p /app \
    && chown appuser:appuser /app

WORKDIR /app

# Copy virtual environment and source code from builder
COPY --from=builder --chown=appuser:appuser /app/.venv .venv
COPY --chown=appuser:appuser app/ app/
COPY --chown=appuser:appuser config/ config/
COPY --chown=appuser:appuser data/ data/
COPY --chown=appuser:appuser src/ src/
COPY --chown=appuser:appuser templates/ templates/
COPY --chown=appuser:appuser pyproject.toml uv.lock ./

# Set environment variables (aligned with root Dockerfile; TRUSTED_PROXIES stays
# empty by default for standalone deployments so LAN/gateway clients cannot forge
# X-Forwarded-For — set TRUSTED_PROXIES="127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fc00::/7"
# only when running behind a trusted reverse proxy).
ENV PATH="/app/.venv/bin:$PATH" \
    HOME=/home/appuser \
    HF_HOME=/home/appuser/.cache/huggingface \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 \
    TOKENIZERS_PARALLELISM=false \
    TRUSTED_PROXIES=""

USER appuser

# The FastAPI backend is the only process served here; the Streamlit UI was
# removed in 67914f0 and replaced by the Next.js frontend.
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import json, sys, urllib.request; body = json.load(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)); sys.exit(0 if body.get('status') != 'unhealthy' else 1)"]

# Default command: run the FastAPI application
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
