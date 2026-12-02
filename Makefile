# PromptDB — everyday commands. Run `make` to list them.

COMPOSE ?= docker compose
PY ?= python3

# There is no .env: docker-compose.yml states every value literally, and it is also the one
# place the two host folders are written down. scripts/compose-folders.py reads them back
# for the commands that work on the host — dirs, backup, restore, previews, perms — so those
# always deal with the library the container is actually serving. A stack that mounts a
# named volume instead has no host folder to print; pass DATA_DIR=... BACKUP_DIR=... by hand
# for that case. A fresh clone only needs `make build` and `make up`.
COMPOSE_FOLDERS = $(shell $(PY) scripts/compose-folders.py)
DATA_DIR ?= $(word 1,$(COMPOSE_FOLDERS))
BACKUP_DIR ?= $(word 2,$(COMPOSE_FOLDERS))

# The uid/gid the container runs as — the same pair docker-compose.yml pins in `user:`. A folder
# owned by somebody else is the usual reason a fresh start ends in "the data directory … is not
# writable": the stack no longer repairs that on its own, and `make perms` is the command that
# does it by hand.
PROMPTDB_UID ?= 1000
PROMPTDB_GID ?= 1000
CONTAINER_USER = $(PROMPTDB_UID):$(PROMPTDB_GID)

# What the final message points at once the container is running, and what `make seed` fills.
# Both mirror the published port of docker-compose.yml; change them together with its
# `ports:` line.
PORT ?= 8765
BIND ?= 127.0.0.1

.PHONY: help folders run dirs build up password down restart logs ps test check js-check seed previews backup restore restore-check perms clean

help:
	@echo "PromptDB"
	@echo ""
	@echo "  make run         start the app on this host (python start.py serve)"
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
	@echo "  make password    write a new login password into the library (forgotten one)"
	@echo "  make perms       chown $(DATA_DIR) and $(BACKUP_DIR) to $(CONTAINER_USER)"

# The folders come from the compose file, which may legitimately mount a named volume
# instead. An empty path would let mkdir succeed and back up nothing, so it is reported.
folders:
	@if [ -z "$(DATA_DIR)" ] || [ -z "$(BACKUP_DIR)" ]; then \
		echo "make: docker-compose.yml mounts no host folders - pass DATA_DIR=/path BACKUP_DIR=/path" >&2; \
		exit 2; \
	fi

# The same folders the container mounts, so a host run opens the same library. Never
# run both at once against one data directory.
run: folders
	PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) $(PY) start.py serve

# Compose creates a missing bind-mount source as root, which the container user then
# cannot write into; creating the folders first avoids that.
dirs: folders
	mkdir -p $(DATA_DIR) $(BACKUP_DIR)

build:
	$(COMPOSE) build

# Compose builds the image itself when it is missing, so `make up` alone is a complete
# first start. The folders are created first on purpose: Docker makes a missing
# bind-mount source as root, and the container could not write into it afterwards.
up: dirs
	$(COMPOSE) up -d
	@echo ""
	@echo "  open http://$(BIND):$(PORT)  — the first run asks for the account, the folders and the copy schedule"
	@echo "  stop:     make down"

# The browser window is the normal way in. This is the way back when its password is
# forgotten: it writes a new one straight into the library the container mounts.
password: folders
	PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) $(PY) start.py reset-password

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

# Seeds the instance behind PORT rather than a host checkout. The password is not stored
# anywhere here: pass it on the command line, and use the username the first-run window
# was answered with — `make seed PROMPTDB_PASSWORD='<пароль>'`.
seed:
	cd backend && PROMPTDB_BASE_URL='http://$(BIND):$(PORT)' PROMPTDB_USERNAME='$(or $(PROMPTDB_USERNAME),admin)' PROMPTDB_PASSWORD='$(PROMPTDB_PASSWORD)' $(PY) ../scripts/seed_demo.py $(SEED_ARGS)

previews: folders
	cd backend && PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) $(PY) -m app previews

backup: folders
	PROMPTDB_DATA_DIR=$(DATA_DIR) PROMPTDB_BACKUP_DIR=$(BACKUP_DIR) ./scripts/backup.sh

RESTORE_FROM ?= $(BACKUP_DIR)/latest.tar.gz
restore: folders
	PROMPTDB_DATA_DIR=$(DATA_DIR) ./scripts/restore.sh --from $(RESTORE_FROM)

# Restores into a throwaway directory and prints the counters, so a backup can be
# verified without touching the live library.
restore-check:
	@dir=$$(mktemp -d /tmp/promptdb-restore-check.XXXXXX); \
	./scripts/restore.sh --from $(RESTORE_FROM) --data $$dir && \
	cd backend && PROMPTDB_DATA_DIR=$$dir $(PY) -m app stats; \
	echo "checked into $$dir — delete it when done"

# The stack repairs the ownership on its own, so this is for the cases outside it: a
# folder that belongs to somebody else on purpose, or a data disk where walking the whole
# library from the container would be slower than doing it here once.
perms: folders
	mkdir -p $(DATA_DIR) $(BACKUP_DIR)
	chown -R $(CONTAINER_USER) $(DATA_DIR) $(BACKUP_DIR)

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
