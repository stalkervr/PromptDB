# syntax=docker/dockerfile:1
# PromptDB — one process, one SQLite file, one volume (spec §14).

FROM python:3.12-slim

LABEL org.opencontainers.image.title="PromptDB" \
      org.opencontainers.image.description="Self-hosted AI prompt and media library" \
      org.opencontainers.image.source="https://github.com/yourname/promptdb"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Pillow is the only third-party runtime dependency, and it is installed into the
# interpreter's own site-packages on purpose. Installing into a custom prefix that
# is not a real venv writes to a directory the interpreter never searches, so the
# app would start happily and lose image support in silence. The import below
# makes that regression fail the build instead of the library.
COPY backend/requirements.txt /build/requirements.txt
RUN set -eux; \
    python -m pip install --no-cache-dir --disable-pip-version-check -r /build/requirements.txt; \
    rm -rf /build; \
    python -c "import PIL.Image, sys; print('Pillow', __import__('PIL').__version__, '->', sys.executable)"

# ffmpeg/ffprobe are optional at runtime: without them videos simply have no
# preview frame, but metadata is still read from the container itself.
# /backups holds the copies the app writes from Settings → Backups; it must be a
# separate directory because the app refuses to keep archives inside /data.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --system --gid 10001 promptdb; \
    useradd --system --uid 10001 --gid promptdb --home-dir /data --shell /usr/sbin/nologin promptdb; \
    mkdir -p /data /backups; \
    chown -R promptdb:promptdb /data /backups

COPY backend/ /app/backend/
COPY web/ /app/web/

# Paths are resolved relative to the package, so no variable is required here.
WORKDIR /app/backend

ENV PROMPTDB_HOST=0.0.0.0 \
    PROMPTDB_PORT=8765 \
    PROMPTDB_DATA_DIR=/data \
    PROMPTDB_BACKUP_DIR=/backups \
    PROMPTDB_LOG_LEVEL=info

# The entry point has to be importable from the working directory; catching that
# here is cheaper than catching it in the container log.
RUN python -m app --help > /dev/null

USER promptdb
EXPOSE 8765
VOLUME ["/data"]

# /api/health is public on purpose so the check needs no credentials.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PROMPTDB_PORT','8765')+'/api/health', timeout=4)"

ENTRYPOINT ["python3", "-m", "app"]
CMD ["serve"]
