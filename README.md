# PromptDB

Self-hosted библиотека AI-промптов и медиа: Pinterest-подобная лента, полнотекстовый
поиск по промптам, группы и теги, избранное, миниатюры, видео с Range-стримингом.
Один процесс Python без внешних сервисов, одна база SQLite, один volume с файлами.

- Не нужен ни Node, ни Redis, ни облако: runtime-зависимость ровно одна — Pillow.
- Промпт, negative prompt, seed, sampler, steps, CFG и модель подтягиваются из
  самого файла автоматически: из текста A1111, из графа ComfyUI (и `prompt`, и
  граф редактора, даже когда сэмплер спрятан в подграфе) и из JSON-блока
  кастомной ноды сохранения; у видео — из тегов контейнера.
- ComfyUI пишет полный граф генерации внутрь файла (PNG — текстовые чанки, видео —
  метаданные контейнера), поэтому в карточке есть «Copy workflow» и «Download .json»:
  граф читается из оригинала и нигде не дублируется.
- Форма загрузки просит только промпт, negative prompt и группу; теги, описание,
  модель, seed, sampler, steps, CFG и extra parameters лежат в сворачиваемом блоке
  «More fields» и заполняются из метаданных сами. Параметры остаются своими для
  каждого файла: в очереди из нескольких файлов пустые поля берутся из метаданных
  каждого файла отдельно, а то, что ввели вручную, применяется ко всем сразу.
- Всё хранится локально: `library.db` + оригиналы, миниатюры и превью в одном каталоге.
- Копии библиотеки прямо из настроек: копия одним нажатием, хранение последних N
  (по умолчанию 2), автоматическая копия раз в сутки и откат на любую из копий.
- Там же и очистка: вся библиотека или только выбранные группы (плюс «No group»).
  Группы и теги остаются — уходит только содержимое. Перед удалением автоматически
  пишется страховая копия, поэтому очистку можно откатить той же страницей.
- Интерфейс: masonry-лента с бесконечной прокруткой, просмотр с копированием промпта,
  поиск и фильтры, панели групп/тегов, настройки, светлая и тёмная темы.
- На главной видны только те группы, которые отмечены в настройках. `Persons`,
  `Environment` и `Style` созданы сразу и включены, остальные группы — скрыты,
  пока не отметите их сами. Ничего не отмечено — главная пустая; при этом вся
  библиотека остаётся на странице групп, а избранное работает отдельно. Материалы
  без группы видны в плитке «No group» на странице групп — иначе их не найти нигде.

## Быстрый старт (Docker)

```bash
git clone https://github.com/stalkervr/PromptDB.git
cd PromptDB
make build    # образ (можно пропустить: make up соберёт его сам)
make up       # создаст каталоги и поднимет контейнер в фоне
```

Никакой настройки это не требует, `.env` создавать не нужно. Значения по умолчанию:
порт `8765` на `127.0.0.1`, данные в `./data`, копии в `./backups`, контейнер работает
под тем же uid/gid, из-под которого запущен `make`, часовой пояс — хоста.

Открыть <http://127.0.0.1:8765>. Логин — `PROMPTDB_USERNAME` (по умолчанию `admin`).
Пароль при первом старте генерируется, печатается в лог и хранится рядом с базой; он
переживает перезапуск и пересоздание контейнера, пока вы не зададите свой:

```bash
make logs                        # строка «no password configured — generated one …»
make password                    # он же лежит в data/admin-password.txt (права 600)
```

Свой пароль — одна строка в `.env`: `PROMPTDB_PASSWORD_HASH=<хэш>` (хэш печатает
`make hash-password`) или `PROMPTDB_PASSWORD=<пароль>`, который приложение хэширует
само при старте.

| что обычно меняют | переменная |
| --- | --- |
| библиотека на другом диске | `PROMPTDB_DATA_HOST`, `PROMPTDB_BACKUP_HOST` |
| другой порт, доступ из сети | `PROMPTDB_PORT`, `PROMPTDB_BIND` |
| свой пароль | `PROMPTDB_PASSWORD_HASH` или `PROMPTDB_PASSWORD` |
| часовой пояс | `TZ` |

Все переменные с комментариями — в `.env.example`; файл опциональный, каждая строка в
нём закомментирована. `make config` создаёт из него `.env`, `make up` создаёт папки сам.
Копии библиотеки (Настройки → Backups) пишутся в контейнере в `/backups`, который
смонтирован из `./backups` на хосте (`PROMPTDB_BACKUP_HOST`) — иначе архивы исчезнут
при пересоздании контейнера.

Хотите наполнить библиотеку демо-материалом:

```bash
make seed PROMPTDB_PASSWORD='<пароль>'   # демо-материал в instance (порт из .env)
make seed SEED_ARGS="--count 6"          # сколько файлов сгенерировать
```

Данные лежат в `./data` (настраивается через `PROMPTDB_DATA_HOST`): `library.db`,
`originals/`, `thumbs/`, `previews/`, `uploads/`. Это единственный каталог, который
нужно резервировать — см. [docs/BACKUP.md](docs/BACKUP.md). Оба хост-каталога
объявляются в `.env`, и `make backup`, `make restore`, `make perms`, `make dirs`
читают пути оттуда же, так что библиотека на отдельном диске (`/mnt/...`) не
заставляет переписывать команды — см. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Установка без Docker

Нужен Python 3.12+ и Pillow; `ffmpeg`/`ffprobe` опциональны (нужны только для
превью-кадров видео). Без них лента показывает первый кадр видео средствами
браузера; настоящие превью-кадры появятся после установки `ffmpeg` и команды
`python3 -m app previews`.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt

./start.py hash-password              # → PROMPTDB_PASSWORD_HASH
export PROMPTDB_USERNAME=admin PROMPTDB_PASSWORD_HASH='<хэш>'
./start.py migrate                    # схема + FTS5
./start.py                            # сервер: http://0.0.0.0:8765, остановка — Ctrl+C
./start.py stats                      # счётчики библиотеки
./start.py previews                   # пересобрать недостающие миниатюры и кадры видео
```

`start.py` лежит в корне и кладёт `backend/` в `sys.path`, поэтому никакой
`PYTHONPATH` не нужен; он же переходит в корень репозитория, так что относительные
пути (`./data`, `./backups`, `./web`) работают из любого каталога. Тот же результат
дает `make run`. Внутри `backend/` по-прежнему работает старая форма:
`python3 -m app serve` (нужен `PYTHONPATH=..`).

Останавливается приложение обычным `Ctrl+C` (или `SIGTERM`): приложение пишет
`signal 2 received, shutting down`, закрывает сокет, поток планировщика копий и
базу. Повторный `Ctrl+C` во время остановки завершает процесс сразу.

По умолчанию база и файлы создаются в `./data` относительно каталога запуска;
`PROMPTDB_HOME` меняет этот корень, каждый путь — отдельно
(`PROMPTDB_DATA_DIR`, `PROMPTDB_DB_PATH`, `PROMPTDB_ORIGINALS_DIR`, …).

## Конфигурация

Все переменные окружения читаются в `backend/app/config.py`; полный список с
комментариями — [.env.example](.env.example).

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `PROMPTDB_HOST` / `PROMPTDB_PORT` | `0.0.0.0` / `8765` | адрес и порт сервера |
| `PROMPTDB_DATA_DIR` | `./data` | каталог библиотеки (БД + медиа) |
| `PROMPTDB_DB_PATH`, `PROMPTDB_{ORIGINALS,THUMBS,PREVIEWS,UPLOADS}_DIR` | внутри `DATA_DIR` | разнести хранилища по дискам |
| `PROMPTDB_STATIC_DIR` | `./web` | каталог фронтенда |
| `PROMPTDB_BASE_URL` | пусто | внешний URL за reverse-proxy с префиксом |
| `PROMPTDB_MAX_UPLOAD_MB` | `100` | потолок размера одного файла |
| `PROMPTDB_ITEMS_PER_PAGE` | `60` | размер страницы ленты |
| `PROMPTDB_THUMBNAIL_MAX_EDGE` | `480` | длинная сторона миниатюры, px |
| `AUTH_ENABLED` | `true` | `false` — отключить аутентификацию (только LAN) |
| `PROMPTDB_USERNAME`, `PROMPTDB_PASSWORD_HASH`, `PROMPTDB_AUTH_REALM` | `admin`, пусто, `PromptDB` | HTTP Basic + вход в интерфейс |
| `PROMPTDB_COOKIE_SECURE` | `false` | `true` за HTTPS — cookie только по TLS |
| `PROMPTDB_FFMPEG_PATH`, `PROMPTDB_FFPROBE_PATH` | `ffmpeg`, `ffprobe` | пути к бинарникам |
| `PROMPTDB_BACKUP_DIR` | `./backups` | каталог копий по умолчанию; переопределяется в Настройки → Backups |
| `PROMPTDB_LOG_LEVEL` | `info` | `debug` / `info` / `warning` / `error` |

`PROMPTDB_BIND`, `PROMPTDB_DATA_HOST`, `PROMPTDB_BACKUP_HOST`, `PROMPTDB_UID`,
`PROMPTDB_GID` относятся к compose, а `PROMPTDB_BACKUP_KEEP` — к
`scripts/backup.sh`. `PROMPTDB_BACKUP_DIR`
читает и приложение: это каталог по умолчанию, сохранённая в Настройках папка важнее.

Размеры миниатюр и страницы ленты можно менять в интерфейсе (Настройки) — сохранённое
значение в базе важнее переменной окружения.

Там же делаются и восстанавливаются копии библиотеки — см. [docs/BACKUP.md](docs/BACKUP.md).

## Команды

```bash
make            # список целей
make up down restart logs ps      # жизненный цикл контейнера
make run        # запуск на хосте без Docker (python start.py serve)
make test       # 342 тестов backend (unittest)
make js-check   # синтаксическая проверка ES-модулей фронта (нужен Node.js)
make check      # test + js-check
make backup     # снимок библиотеки в ./backups
make restore    # восстановление из ./backups/latest.tar.gz
make restore-check # проверить архив во временном каталоге, не трогая библиотеку
make perms      # chown ./data под пользователя контейнера
```

## Безопасность

- По умолчанию порт публикуется только на `127.0.0.1`; TLS терминирует reverse proxy.
- Пароль хранится как scrypt-хэш, сравнение constant-time; сессия — HttpOnly,
  SameSite=Strict cookie на 30 дней (`PROMPTDB_COOKIE_SECURE` добавляет `Secure`).
- Все мутации API требуют заголовок `X-Requested-With` (защита от CSRF для формы,
  которая живёт на том же origin).
- Ответы отдают CSP без `'unsafe-inline'`, `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: SAMEORIGIN`; файл всегда берётся из базы, а не из пути в запросе.
- `AUTH_ENABLED=false` — только для полностью доверенной сети.

## Документация

- [docs/PLAN.md](docs/PLAN.md) — план разработки и его выполнение.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — модули, модель данных, потоки.
- [docs/API.md](docs/API.md) — JSON API: параметры, фильтры, коды ошибок.
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) — reverse proxy, HTTPS, обновления, uid/gid.
- [docs/BACKUP.md](docs/BACKUP.md) — резервные копии и восстановление.
- [PROMPT_LIBRARY_SPEC.md](PROMPT_LIBRARY_SPEC.md) — исходная спецификация.

## Тесты

```bash
cd backend && python3 -m unittest discover -s tests -t .
```

Тесты гоняют настоящие HTTP-запросы через боевой `PromptDBHandler` (разбор запроса,
роутер, auth, CSRF, framing ответа) с временным каталогом данных, исполняют
`scripts/backup.sh` и `scripts/restore.sh` против реальной библиотеки, проверяют
контракты фронтенда (импорты модулей, id из `index.html`, спрайт иконок) и саму
dокументацию (ссылки, упоминаемые `make`-цели, переменные и пути из интерфейса).

## Лицензия

MIT — полный текст в [LICENSE](LICENSE). Свободно использовать, изменять и
распространять, в том числе коммерчески, при условии сохранения уведомления об
авторстве.
