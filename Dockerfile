# syntax=docker/dockerfile:1
# PromptDB — one process, one SQLite file, one volume (spec §14).

FROM python:3.12-slim AS wheels

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
COPY backend/requirements.txt ./
RUN pip install --prefix=/opt/venv -r requirements.txt


FROM python:3.12-slim

LABEL org.opencontainers.image.title="PromptDB" \
      org.opencontainers.image.description="Self-hosted AI prompt and media library" \
      org.opencontainers.image.source="https://github.com/yourname/promptdb"

# ffmpeg/ffprobe are optional at runtime: without them videos simply have no
# preview frame, but metadata is still read from the container itself.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --system --gid 10001 promptdb; \
    useradd --system --uid 10001 --gid promptdb --home-dir /data --shell /usr/sbin/nologin promptdb; \
    mkdir -p /data; \
    chown -R promptdb:promptdb /data

COPY --from=wheels /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY backend/ /app/backend/
COPY web/ /app/web/

# Paths are resolved relative to the package, so no variable is required here.
WORKDIR /app/backend

ENV PROMPTDB_HOST=0.0.0.0 \
    PROMPTDB_PORT=8765 \
    PROMPTDB_DATA_DIR=/data \
    PROMPTDB_LOG_LEVEL=info

USER promptdb
EXPOSE 8765
VOLUME ["/data"]

# /api/health is public on purpose so the check needs no credentials.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PROMPTDB_PORT','8765')+'/api/health', timeout=4)"

ENTRYPOINT ["python3", "-m", "app"]
CMD ["serve"]
