# PromptDB — everyday commands. Run `make` to list them.

COMPOSE ?= docker compose
DATA_DIR ?= ./data
BACKUP_DIR ?= ./backups
PY ?= python3

.PHONY: help run config build up down restart logs ps test check js-check seed previews backup restore restore-check perms clean

help:
	@echo "PromptDB"
	@echo ""
	@echo "  make run         start the app on this host (python start.py serve)"
	@echo "  make config      create .env from .env.example"
	@echo "  make build       build the container image"
	@echo "  make up          start (or update) the stack in the background"
	@echo "  make down        stop the stack (data is kept)"
	@echo "  make restart     restart the container"
	@echo "  make logs        follow the application log"
	@echo "  make ps          show container state and health"
	@echo "  make test        run the backend test suite"
	@echo "  make check       tests + JavaScript syntax check"
	@echo "  make seed        fill an empty library with demo material"
	@echo "  make previews    rebuild missing thumbnails and video frames"
	@echo "  make backup      write a consistent snapshot into $(BACKUP_DIR)"
	@echo "  make restore     restore $(BACKUP_DIR)/latest.tar.gz (RESTORE_FROM=file.tar.gz to pick one)"
	@echo "  make restore-check verify an archive into a scratch dir without touching the library"
	@echo "  make perms       chown the data directory to the container user"
	@echo "  make hash-password  print a scrypt hash for PROMPTDB_PASSWORD_HASH"

run:
	$(PY) start.py serve

config:
	@test -f .env && echo ".env already exists — not touching it" || cp .env.example .env

build:
	$(COMPOSE) build

up:
	$(COMPOSE) up -d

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

seed:
	cd backend && $(PY) ../scripts/seed_demo.py

previews:
	cd backend && $(PY) -m app previews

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
	chown -R 10001:10001 $(DATA_DIR) $(BACKUP_DIR)

hash-password:
	cd backend && $(PY) -m app hash-password

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
