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
#
# The account is 1000 rather than a private uid on purpose: that is the owner of the
# ./data folder a person created next to docker-compose.yml, so the uid the stack runs as
# and the uid those folders already belong to are the same number, and a fresh clone needs
# no permission work. A base image that has other plans for 1000 is respected rather than
# fought over — the number is what matters, not the name.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg; \
    rm -rf /var/lib/apt/lists/*; \
    getent group 1000 >/dev/null || groupadd --gid 1000 promptdb; \
    getent passwd 1000 >/dev/null || useradd --uid 1000 --gid 1000 --home-dir /data --shell /usr/sbin/nologin promptdb; \
    mkdir -p /data /backups; \
    chown -R promptdb:promptdb /data /backups

COPY backend/ /app/backend/
COPY web/ /app/web/
# A bind mount brings the owner it has on the host, and the application container is not
# root, so a folder that belongs to somebody else is not writable. Nothing repairs that
# automatically; this is the by-hand version, kept in the image so it can be run against
# the very folders the stack mounts:
#   docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb
# The chmod is a separate step so the build does not depend on a BuildKit-only COPY flag.
COPY docker/perms.sh /app/docker/perms.sh
RUN chmod 0755 /app/docker/perms.sh

# Paths are resolved relative to the package, so no variable is required here.
WORKDIR /app/backend

# PROMPTDB_FIXED_FOLDERS=1: the library and the copies are the two folders the stack mounts,
# so the first-run window shows them instead of asking for a path this container cannot
# create. Set it to 0 to be asked again — useful when a whole disk is mounted and the app
# may choose a subfolder inside it.
ENV PROMPTDB_HOST=0.0.0.0 \
    PROMPTDB_PORT=8765 \
    PROMPTDB_DATA_DIR=/data \
    PROMPTDB_BACKUP_DIR=/backups \
    PROMPTDB_UID=1000 \
    PROMPTDB_GID=1000 \
    PROMPTDB_FIXED_FOLDERS=1 \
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
