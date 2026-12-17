# game-master image. Build context: repository root.
#   docker compose build game-master
# IMAGE_REGISTRY / PIP_INDEX_URL / PIP_TRUSTED_HOST allow building behind
# Harbor / Nexus mirrors.
ARG IMAGE_REGISTRY=
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${IMAGE_REGISTRY}${PYTHON_IMAGE}

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1. Third-party dependencies, pinned from uv.lock (regenerate with `make lock-export`).
COPY services/game-master/requirements.lock /tmp/requirements.lock
RUN pip install -r /tmp/requirements.lock

# 2. Workspace packages without re-resolving dependencies.
COPY libs/mvrca_common /build/libs/mvrca_common
COPY services/game-master /build/services/game-master
RUN pip install --no-deps /build/libs/mvrca_common /build/services/game-master \
    && rm -rf /build

# 3. Configuration (configs/ can also be mounted read-only by compose).
COPY services/game-master/config /app/config
COPY configs /app/configs
ENV GM_CONFIG_DIR=/app/config \
    MVRCA_CONFIGS_DIR=/app/configs

RUN useradd --system --uid 10001 app && mkdir -p /app/recordings && chown app /app/recordings
USER app
VOLUME ["/app/recordings"]
ENV GM_RECORDINGS_DIR=/app/recordings

EXPOSE 8200
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8200/health', timeout=2).status == 200 else 1)"

CMD ["game-master"]
