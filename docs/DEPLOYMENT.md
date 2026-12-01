# Развёртывание

## 1. Docker Compose (рекомендуется)

Требования: Docker Engine 20.10+ и Compose v2. Сборка не требует Node — фронтенд
отдаётся как есть.

```bash
make build                # образ (make up соберёт его и сам, если образа ещё нет)
make up                   # каталоги данных + старт в фоне
make ps                   # STATUS должен стать "healthy"
make logs                 # журнал приложения
```

Настраивать ничего не нужно: `.env` опционален, приложение само применяет миграции и
создаёт каталог данных, `make up` создаёт хост-каталоги до старта Docker, а контейнер
запускается под uid/gid того, кто вызвал `make` (без `make` compose использует
`1000:1000`) — права на `./data` больше не нужно подгонять вручную.

Если пароль не задан, он генерируется при первом старте: попадает в
`<data>/admin-password.txt` (права `600`) и в лог, и остаётся тем же после перезапуска
и пересоздания контейнера. Можно войти им, а можно задать свой —
`PROMPTDB_PASSWORD_HASH` (хэш печатает `make hash-password`) или `PROMPTDB_PASSWORD`
(приложение хэширует его само при старте). Приоритет у хэша.

Образ: базовый `python:3.12-slim`, Pillow ставится в `site-packages` того же
интерпретатора и проверяется импортом прямо на сборке (молча пропавший Pillow —
это потерянные миниатюры, а не ошибка запуска), `ffmpeg`/`ffprobe` — из apt.
Процесс работает без root (uid/gid из `.env`, в образе — пользователь `promptdb`
10001), с `init: true` и `no-new-privileges`. Порт по умолчанию публикуется только на
`127.0.0.1:8765`.
Миниатюры и кадры видео включены: в образе есть и Pillow, и ffmpeg.

### После запуска

```bash
docker compose ps                        # STATUS должен стать "healthy"
docker compose exec promptdb stats        # счётчики библиотеки
docker compose exec promptdb python -c "import PIL; print('Pillow', PIL.__version__)"
docker compose exec promptdb python -c "import os; p=os.environ['PROMPTDB_BACKUP_DIR']; print(p, os.access(p, os.W_OK))"
curl -s localhost:8765/api/health
make seed PROMPTDB_PASSWORD='<пароль>'   # демо-материал в свежую библиотеку контейнера
```

Второй вызов печатает версию Pillow, третий — каталог копий и флаг «можно писать».
`make seed` обращается к порту из `.env`, то есть наполняет именно контейнер, а не
локальную копию исходников.
`PROMPTDB_BACKUP_DIR` в контейнере равен `/backups` и смонтирован из
`PROMPTDB_BACKUP_HOST` (по умолчанию `./backups`).

### Каталог данных и права

Всё содержимое живёт в одном каталоге — `PROMPTDB_DATA_HOST` (по умолчанию `./data`):

```
data/
├── library.db            SQLite (+ -wal/-shm пока сервер работает)
├── originals/<xx>/…      исходники
├── thumbs/<xx>/…         миниатюры
├── previews/<xx>/…       превью видео
└── uploads/              временные загрузки
```

Копии из интерфейса лежат в `PROMPTDB_BACKUP_HOST` (по умолчанию `./backups`) —
он смонтирован в `/backups`. В каталоге данных его держать нельзя, приложение
откажет.

Если контейнер пишет `unable to open database file` или `Permission denied`,
совместите uid/gid с владельцем каталога:

```bash
make perms                        # chown каталогов под uid/gid, под которым работает контейнер
# либо в .env: PROMPTDB_UID=$(id -u) PROMPTDB_GID=$(id -g), затем docker compose up -d
```

С `make up` такое редкость: каталоги создаёт ваш пользователь, и контейнер работает под
тем же uid. Если запись всё же недоступна, приложение говорит об этом прямо в логе, до
того как SQLite ответит `unable to open database file`.

Можно доверить каталог Docker'у: заменить bind-mount на именованный volume
(`promptdb-data:/data`) в `docker-compose.yml`.

### Библиотека на отдельном диске

Хост-каталоги объявлены в `.env`, и `make` читает тот же файл, поэтому `make backup`,
`make restore` и `make perms` попадают в те же папки, что видит контейнер:

```bash
# .env
PROMPTDB_DATA_HOST=/mnt/data_2/PromptDB/data
PROMPTDB_BACKUP_HOST=/mnt/data_2/PromptDB/backups
```

```bash
make up                           # каталоги создаются перед стартом, самим make
```

Диск должен быть смонтирован до запуска — иначе вместо библиотеки в контейнер
ляжет пустой каталог. Архивы копий при этом остаются рядом с данными, но не внутри
каталога данных: приложение откажет писать копию в `data/`.

`make run` и `make previews` на хосте используют те же каталоги, что и контейнер, —
но одновременно с контейнером их запускать нельзя: один `library.db`, два процесса.
Остановите стек (`make down`), прежде чем поднимать приложение на хосте.

### Перенос существующей библиотеки

Хост-приложение и контейнер не должны работать с одним `./data` одновременно —
выберите что-то одно. Чтобы файлы в `data/` оставались принадлежащими вашему
пользователю, укажите свой uid/gid в `.env`. Через `make up` это происходит само —
контейнер работает под тем же uid, что и `make`; `make perms` нужен обратное:
переложить владение на тот uid/gid, под которым работает контейнер.

```bash
PROMPTDB_UID=$(id -u)
PROMPTDB_GID=$(id -g)
docker compose up -d
```

Затем откройте Настройки → Backups: сохранённая папка копий — абсолютный путь
конкретного хоста (например `/home/user/PromptDB/backups`), и из контейнера её не
видно, создание копии ответит «the backup directory cannot be created». Замените её
на `/backups` — этот каталог уже смонтирован из `PROMPTDB_BACKUP_HOST`.

### Обновление

```bash
git pull
make build
make up
```

Миграции применяются автоматически при старте и идемпотентны; откат возможен
вместе с восстановлением `data/` из резервной копии (см.
[BACKUP.md](BACKUP.md)) — новые миграции не всегда совместимы со старой версией
программы. Перед обновлением сделайте `make backup`.

Раньше контейнер по умолчанию работал под uid `10001`, теперь — под uid того, кто
вызвал `make`. Если каталоги после прошлых запусков остались в старом владении, старт
ответит `the data directory … is not writable`, и это чинит один `make perms`.

## 2. Без Docker (systemd)

```bash
python3 -m venv /opt/promptdb/venv
/opt/promptdb/venv/bin/pip install -r backend/requirements.txt
```

`/etc/systemd/system/promptdb.service`:

```ini
[Unit]
Description=PromptDB
After=network.target

[Service]
Type=simple
User=promptdb
Group=promptdb
WorkingDirectory=/srv/promptdb
Environment=PROMPTDB_HOME=/srv/promptdb
Environment=PROMPTDB_HOST=127.0.0.1
Environment=PROMPTDB_PORT=8765
Environment=PROMPTDB_PASSWORD_HASH=see-make-hash-password
ExecStart=/opt/promptdb/venv/bin/python /srv/promptdb/start.py serve
Restart=always
# hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=/srv/promptdb/data

[Install]
WantedBy=multi-user.target
```

`start.py` в корневом каталоге сам кладёт `backend/` в `sys.path` и переходит в
каталог установки, поэтому `PYTHONPATH` больше не нужен; `PROMPTDB_HOME` задаёт
корень для `data/` и `web/`. Миграции можно применить заранее:
`python /srv/promptdb/start.py migrate`.

Остановка — обычный `SIGTERM` (или `Ctrl+C` в терминале): приложение закрывает
слушающий сокет, поток планировщика копий и базу, процесс выходит за доли секунды,
`Restart=always` поднимает его только когда это действительно нужно.

## 3. Reverse proxy и HTTPS

Приложение не терминирует TLS. Пример Caddy:

```
library.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name library.example.com;
    client_max_body_size 120m;          # больше, чем PROMPTDB_MAX_UPLOAD_MB
    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_request_buffering off;    # крупные загрузки идут потоком
    }
}
```

После включения HTTPS обязательно:

- `PROMPTDB_COOKIE_SECURE=true` — cookie сессии только по TLS;
- `PROMPTDB_BIND=127.0.0.1` — наружу не публикуем порт напрямую;
- потолок тела у proxy должен превышать `PROMPTDB_MAX_UPLOAD_MB`, иначе прокси
  вернёт свой `413` раньше приложения.

`PROMPTDB_BASE_URL` нужен, только если инстанс доступен под префиксом
(`/promptdb/`).

## 4. Диагностика

| Симптом | Причина и действие |
|---|---|
| `STATUS unhealthy` в `docker compose ps` | приложение не отвечает на `/api/health`; смотреть `docker compose logs` |
| `Permission denied` при старте | права на `data/` → `make perms` или `PROMPTDB_UID/GID` |
| `search_engine: "like"` в `/api/health` | сборка SQLite без FTS5; поиск работает через `LIKE`, результаты чуть менее точные |
| `database is locked` | второй писатель на том же файле (например, `sqlite3` CLI в той же папке); у приложения `busy_timeout = 30 s` |
| у видео нет превью-кадра (`has_preview: false`) | в образе/хосте нет `ffmpeg`; проверьте `PROMPTDB_FFMPEG_PATH`, затем `python3 -m app previews`. Лента при этом всё равно показывает первый кадр — его рисует браузер |
| `413` от nginx, а не от приложения | `client_max_body_size` меньше `PROMPTDB_MAX_UPLOAD_MB` |
| миниатюри нет, `has_thumb: false` | в Pillow нет кодека нужного формата; миниатюра пишется в PNG/JPEG либо пропускается |
| миниатюр нет вообще, интерфейс при этом работает | Pillow не импортируется: `docker compose exec promptdb python -c "import PIL; print(PIL.__version__)"`. Сборка образа проверяет импорт, так что помогает `docker compose build --no-cache` |
| браузер снова спрашивает пароль | сессия живёт 30 дней; убедитесь, что cookie не отбрасывается (`PROMPTDB_COOKIE_SECURE` ≠ HTTPS) |

Полезные команды:

```bash
docker compose exec promptdb stats            # счётчики и объём хранилища
cd backend && python3 -m app stats            # то же на bare metal
cd backend && python3 -m app previews         # пересобрать недостающие миниатюры и кадры
curl -s localhost:8765/api/health             # готовность и поисковый движок
```
