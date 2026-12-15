FROM python:3.11-slim-bookworm AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HF_HOME=/models HOME=/tmp OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 libportaudio2 libsndfile1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir uv==0.13.10 && \
    uv pip install --system --no-cache --torch-backend cpu -r requirements.lock && \
    uv pip check --system

FROM dependencies
ENV NUMBA_CACHE_DIR=/tmp/numba XDG_CACHE_HOME=/tmp/cache \
    HF_HUB_DISABLE_TELEMETRY=1 ORT_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1
# .dockerignore allowlists only Python sources, dependency files and demo audio.
COPY . .
USER 65532:65532
CMD ["python", "-m", "lingala", "demo", "--out", "/out"]
