# PromptDB — everyday commands. Run `make` to list them.

COMPOSE ?= docker compose
PY ?= python3

# docker-compose.yml reads .env for the host side of its mounts, so make follows the
# same file: backup, restore and perms must never point at a different library than the
# one the container is actually serving. The file is optional — every value below has a
# default, so a fresh clone only needs `make build` and `make up`.
-include .env

ifeq ($(strip $(PROMPTDB_DATA_HOST)),)
	DATA_DIR ?= ./data
else
	DATA_DIR ?= $(PROMPTDB_DATA_HOST)
endif

ifeq ($(strip $(PROMPTDB_BACKUP_HOST)),)
	BACKUP_DIR ?= ./backups
else
	BACKUP_DIR ?= $(PROMPTDB_BACKUP_HOST)
endif

# The uid/gid the container runs as, the same pair docker-compose.yml publishes.
CONTAINER_USER = $(if $(strip $(PROMPTDB_UID)),$(PROMPTDB_UID),10001):$(if $(strip $(PROMPTDB_GID)),$(PROMPTDB_GID),10001)

# The container used to start as uid 10001, which cannot write a ./data owned by the
# person who ran make — every first start ended in editing .env or running make perms.
# Passing the caller's own uid/gid makes the bind mounts writable before Docker is even
# involved; docker-compose.yml falls back to 1000:1000 for a bare `docker compose up`.
PROMPTDB_UID := $(or $(PROMPTDB_UID),$(shell id -u))
PROMPTDB_GID := $(or $(PROMPTDB_GID),$(shell id -g))

# Dates in the interface and the hour of the daily copy are read in this zone, so take
# the host's own rather than UTC.
HOST_TZ = $(shell timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || true)
TZ := $(or $(TZ),$(strip $(HOST_TZ)))

# What the final message points at once the container is running.
PORT := $(or $(PROMPTDB_PORT),8765)
BIND := $(or $(PROMPTDB_BIND),127.0.0.1)
ACCOUNT := $(or $(PROMPTDB_USERNAME),admin)

export PROMPTDB_UID PROMPTDB_GID TZ

.PHONY: help run config dirs build up password down restart logs ps test check js-check seed previews backup restore restore-check perms clean

help:
	@echo "PromptDB"
	@echo ""
	@echo "  make run         start the app on this host (python start.py serve)"
	@echo "  make config      create .env from .env.example (optional; defaults are enough)"
	@echo "  make dirs        create $(DATA_DIR) and $(BACKUP_DIR) on the host"
	@echo "  make build       build the container image"
	@echo "  make up          create the folders, then start the stack in the background"
	@echo "  make down        stop the stack (data is kept)"
	@echo "  make restart     restart the container"
	@echo "  make logs        follow the application log"
	@echo "  make ps          show container state and health"
	@echo "  make test        run the backend test suite"
	@echo "  make check       tests + JavaScript syntax check"
	@echo "  make seed        fill an empty library with demo material (SEED_ARGS=\"--count 6\")"
	@echo "  make previews    rebuild missing thumbnails and video frames"
	@echo "  make backup      write a consistent snapshot into $(BACKUP_DIR)"
	@echo "  make restore     restore $(BACKUP_DIR)/latest.tar.gz (RESTORE_FROM=file.tar.gz to pick one)"
	@echo "  make restore-check verify an archive into a scratch dir without touching the library"
	@echo "  make password    show the login password of the running instance"
	@echo "  make perms       chown $(DATA_DIR) and $(BACKUP_DIR) to $(CONTAINER_USER)"
	@echo "  make hash-password  print a scrypt hash for PROMPTDB_PASSWORD_HASH"

# The same folders the container mounts, so a host run opens the same library. Never
# run both at once against one data directory.
run:
	PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) $(PY) start.py serve

config:
	@test -f .env && echo ".env already exists — not touching it" || cp .env.example .env

# Compose creates a missing bind-mount source as root, which the container user then
# cannot write into; creating the folders first avoids that.
dirs:
	mkdir -p $(DATA_DIR) $(BACKUP_DIR)

build:
	$(COMPOSE) build

# Compose builds the image itself when it is missing, so `make up` alone is a complete
# first start. The folders are created first on purpose: Docker makes a missing
# bind-mount source as root, and the container could not write into it afterwards.
up: dirs
	$(COMPOSE) up -d
	@echo ""
	@echo "  open http://$(BIND):$(PORT)  — login: $(ACCOUNT)"
	@echo "  password: $(DATA_DIR)/admin-password.txt (also printed by make logs)"
	@echo "  stop:     make down"

# The generated password lives in the data directory; reading it beats digging through
# the log, and it stays valid until PROMPTDB_PASSWORD_HASH says otherwise.
password:
	@test -f $(DATA_DIR)/admin-password.txt && cat $(DATA_DIR)/admin-password.txt || \
		echo "no generated password in $(DATA_DIR) — it is set by PROMPTDB_PASSWORD or PROMPTDB_PASSWORD_HASH"

down:
	$(COMPOSE) down

restart:
	$(COMPOSE) restart

logs:
	$(COMPOSE) logs -f --tail=100

ps:
	$(COMPOSE) ps

test:
	cd backend && $(PY) -m unittest discover -s tests -t .

js-check:
	@for file in web/js/*.js; do cp "$$file" /tmp/promptdb-check.mjs && node --check /tmp/promptdb-check.mjs && echo "ok  $$file"; done

check: test js-check

# Seeds the instance behind PROMPTDB_PORT, so it fills the container rather than a
# host checkout. make only reads PROMPTDB_PASSWORD from .env, so it is passed on here.
seed:
	cd backend && PROMPTDB_USERNAME='$(or $(PROMPTDB_USERNAME),admin)' PROMPTDB_PASSWORD='$(PROMPTDB_PASSWORD)' $(PY) ../scripts/seed_demo.py $(SEED_ARGS)

previews:
	cd backend && PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) $(PY) -m app previews

backup:
	PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) ./scripts/backup.sh

RESTORE_FROM ?= $(BACKUP_DIR)/latest.tar.gz
restore:
	PROMPTDB_DATA_DIR=$(DATA_DIR) ./scripts/restore.sh --from $(RESTORE_FROM)

# Restores into a throwaway directory and prints the counters, so a backup can be
# verified without touching the live library.
restore-check:
	@dir=$$(mktemp -d /tmp/promptdb-restore-check.XXXXXX); \
	./scripts/restore.sh --from $(RESTORE_FROM) --data $$dir && \
	cd backend && PROMPTDB_DATA_DIR=$$dir $(PY) -m app stats; \
	echo "checked into $$dir — delete it when done"

perms:
	mkdir -p $(DATA_DIR) $(BACKUP_DIR)
	chown -R $(CONTAINER_USER) $(DATA_DIR) $(BACKUP_DIR)

hash-password:
	cd backend && $(PY) -m app hash-password

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
