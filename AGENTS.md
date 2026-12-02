# AGENTS.md — how to work in this repository

PromptDB: a self-hosted library of AI prompts and media. Python 3.12+ stdlib + Pillow,
SQLite (WAL + FTS5), vanilla JS with no bundler, one process, one data folder.

Reply to the owner in Russian: they write in Russian and read the answers in Russian.

## Read first

- `README.md` (Russian, primary) and `README.en.md` — quick start, configuration, commands.
- `docs/` — `PLAN.md` (the stage table with a commit per stage), `ARCHITECTURE.md`,
  `API.md`, `DEPLOYMENT.md`, `BACKUP.md`, each with an `.en.md` twin.
- `HANDOFF.md` in the root, if it is there: local working notes on how this project is
  run and what is open. It is gitignored, so its absence is normal.
- `PROMPT_LIBRARY_SPEC.md` is the original specification the project was built from.
  Do not edit it.

## Commands

```bash
./start.py                 # the app on the host: http://0.0.0.0:8765, stops on Ctrl+C
make test                  # the backend suite (unittest), ~2 minutes
make check                 # tests + the frontend syntax check (needs Node.js)
make js-check              # ES module syntax check only
docker compose build && docker compose up -d    # the container; no .env, everything is
                                               # written literally in docker-compose.yml
```

The test suite never opens a socket: it feeds request bytes straight into the production
`PromptDBHandler`. Docker is not available in the development sandbox, so the image build
is verified by the owner, not by the agent.

## Rules

- Dependencies: runtime stays Pillow only. Adding a library needs an explicit request.
- The frontend has no build step: no `style=""` attributes (CSP is `style-src 'self'`, no
  `'unsafe-inline'`), dynamic sizes through the CSSOM, user text only via `textContent`,
  icons only from the sprite in `web/index.html`.
- Host folders are declared once, in the `x-folders:` block of `docker-compose.yml`.
  `Makefile` and `scripts/compose-folders.py` read them from there; do not reintroduce a
  second place, a `.env`, or `${VAR:-default}` interpolation.
- Never run the host application and the container against one `data_dir` at the same time.
- One stage of work = one commit. Message: `type(scope): short lowercase imperative`, then
  body paragraphs explaining why, not what. The owner commits and pushes themselves: hand
  over the exact `git add` / `git commit -F - <<'EOF' … EOF` / `git push` commands instead
  of committing, unless they ask.
- Documentation is bilingual. Russian files are the source of truth; the `.en.md` files are
  mirrors. Edit the Russian one, then repeat the change in the English one, and keep the
  language switch line at the top of every page.

## Checks that fail on purpose

`backend/tests/test_docs.py` — links resolve, every `make` target and `PROMPTDB_*` variable
mentioned in the docs exists, the UI links real files, every Russian page has an English
twin and both link each other.

`backend/tests/test_deployment.py` — the compose/image/Makefile contract: one service, no
mount declared twice, nothing in the stack runs as root, and the backup/restore scripts are
actually executed against a real library.

`backend/tests/test_frontend_assets.py` — the frontend contracts: ES imports resolve, every
`getElementById` and sprite icon is declared in `index.html`, every `api.*` call exists, the
file picker's `accept` matches the server's format list, no module writes `style=""`.
