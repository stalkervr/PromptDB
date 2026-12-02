# Развёртывание

[Русский](DEPLOYMENT.md) · [English](DEPLOYMENT.en.md)

## 1. Docker Compose (рекомендуется)

Требования: Docker Engine 20.10+ и Compose v2. Сборка не требует Node — фронтенд
отдаётся как есть.

```bash
mkdir -p /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups   # или те два пути, что стоят в x-folders:
docker compose build      # образ
docker compose up -d      # старт в фоне
docker compose ps         # STATUS должен стать "healthy"
docker compose logs -f    # журнал приложения
```

Настраивать ничего не нужно: настроек один файл — `docker-compose.yml`, в котором каждое
значение записано буквально (нет `.env`, нет `${VAR:-default}`). Приложение само применяет
миграции и создаёт каталог данных внутри смонтированного, а контейнер запускается под
`1000:1000`.
Хост-каталоги создайте заранее — `make dirs` или обычной `mkdir -p`: отсутствующие папки
compose делает от root, а bind-mount всегда приносит владельца хоста. Приложение работает не
от root и права не меняет — недоступный каталог оно называет в сообщении об ошибке. Чинит это
одна команда: `make perms` на хосте либо
`docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb` внутри стека
(тот же скрипт, `PROMPTDB_CHOWN=false` отключает в нём `chown`). Свой uid — строка `user:` в
`docker-compose.yml` и те же числа для команды: `PROMPTDB_UID=… PROMPTDB_GID=… make perms`.

`make build`, `make up`, `make ps`, `make logs` — те же шаги плюс мелочь, которую make делает
сам: создаёт каталоги от своего пользователя и берёт пути из блока `x-folders:`. Дальше по
тексту и `make`, и compose-команды означают одно и то же.

Первый запуск настраивается в браузере: приложение отдаёт одно окно — имя
пользователя, пароль (повтор, любая длина и сложность), спрашивать ли пароль при
входе, папку библиотеки, папку копий, время автоматических копий и сколько копий
хранить, а в сворачиваемом блоке — размер страницы ленты, сторону миниатюры, адрес и
порт. Ответы уходят в саму библиотеку (`users`, `app_config`, `app_settings`), поэтому
перезапуск и пересоздание контейнера начинают тот же инстанс; пока окно не
ответило, остальные эндпоинты отвечают `409 setup_required`.

Окно можно пропустить — для запуска скриптом, где отвечать некому:
`PROMPTDB_PASSWORD_HASH=<хэш>` или `PROMPTDB_PASSWORD=<пароль>` (хэшируется один раз,
при этом старте). Переменные читаются только пока в библиотеке нет пользователя:
сохранённый аккаунт всегда важнее, поэтому перезапуск не перетирает пароль, выбранный
в интерфейсе. Забытый пароль — `make password` или `./start.py reset-password`.

Образ: базовый `python:3.12-slim`, Pillow ставится в `site-packages` того же
интерпретатора и проверяется импортом прямо на сборке (молча пропавший Pillow —
это потерянные миниатюры, а не ошибка запуска), `ffmpeg`/`ffprobe` — из apt.
Процесс работает без root (uid/gid из `docker-compose.yml`, по умолчанию `1000:1000` — тот же, что у
аккаунта `promptdb` в образе), с `init: true` и `no-new-privileges`. Порт по умолчанию публикуется только на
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
`make seed` обращается к адресу и порту из `Makefile` (`BIND`/`PORT`, они же стоят в
`ports:` compose-файла), то есть наполняет именно контейнер, а не локальную копию
исходников. `PROMPTDB_BACKUP_DIR` в контейнере равен `/backups` и смонтирован из
хост-каталога из блока `x-folders:` — по умолчанию `/mnt/data_2/PromptDB/backups`.

### Каталог данных и права

Всё содержимое живёт в одном каталоге — в контейнере это `/data`, а на хосте тот каталог,
который смонтирован в него (по умолчанию `/mnt/data_2/PromptDB/data`):

```
data/
├── library.db            SQLite (+ -wal/-shm пока сервер работает)
├── originals/<xx>/…      исходники
├── thumbs/<xx>/…         миниатюры
├── previews/<xx>/…       превью видео
└── uploads/              временные загрузки
```

Копии из интерфейса лежат во втором хост-каталоге (по умолчанию
`/mnt/data_2/PromptDB/backups`) — он смонтирован в `/backups`. В каталоге данных его
держать нельзя, приложение откажет.

Самый частый случай — каталог, принадлежащий не тому uid, под которым стартует контейнер.
Остальные (read-only mount, запуск образа мимо compose) видны прямо в логе: приложение
проверяет запись до того, как SQLite ответит `unable to open database file`, и пишет, что
именно и какому uid отдать. Команда, которая это делает:

```bash
make perms                        # chown каталогов под uid/gid, под которым работает контейнер
# либо поменять user: в docker-compose.yml и пересоздать контейнер: docker compose up -d
```

Можно доверить каталог Docker'у: заменить bind-mount на именованный volume
(`promptdb-data:/data`) в `docker-compose.yml`.

### Папки: окно настройки их не спрашивает

Окно первоначальной настройки видит пути глазами процесса, а не браузера. В контейнере
единственные два пути, которые вообще куда-то ведут, — `/data` и `/backups`, смонтированные
из двух каталогов хоста, объявленных в блоке `x-folders:`. Поэтому образ объявляет папки
фиксированными (`PROMPTDB_FIXED_FOLDERS=1` — в образе и в `docker-compose.yml`), и окно
показывает оба пути как есть, а не просит их ввести: путь, придуманный в браузере, указал
бы на каталог внутри слоя образа, который исчезает при первом же пересоздании контейнера.

```bash
# docker-compose.yml — здесь выбираются папки; в браузере по-прежнему /data и /backups
#   x-folders: &folders
#     volumes:
#       - /mnt/data_2/PromptDB/data:/data
#       - /mnt/data_2/PromptDB/backups:/backups
docker compose up -d              # не restart: папки назначаются при пересоздании контейнера
```

Если нужен подкаталог уже смонтированного диска, объявление можно снять:
`PROMPTDB_FIXED_FOLDERS: "0"` в `docker-compose.yml` — окно снова спросит оба пути. Значение по умолчанию
приложение определяет само (работает ли процесс внутри контейнера), поэтому свой
compose-файл без этой строки ведёт себя так же.

### Библиотека на отдельном диске

Хост-каталоги объявлены один раз — в блоке `x-folders:` файла `docker-compose.yml`, который
контейнер монтирует целиком:

```yaml
x-folders: &folders
  volumes:
    - /mnt/data_2/PromptDB/data:/data
    - /mnt/data_2/PromptDB/backups:/backups

services:
  promptdb:
    <<: *folders          # тот же блок, что читают make и scripts/compose-folders.py
```

Второго места, где эти пути записаны, нет: `Makefile` не держит свою пару каталогов, а
спрашивает её у compose-файла — `scripts/compose-folders.py` печатает хост-стороны
`/data` и `/backups`, и `make backup`, `make restore`, `make previews`, `make dirs` и
`make perms` работают с ними. Поэтому `make` физически не может резервировать библиотеку,
которую контейнер не отдаёт. Меняя диск, правьте две строки в `x-folders:` — сервисы
заберут их сами. Держат это `test_make_reads_the_host_folders_from_the_compose_file` и
`test_the_service_mounts_the_declared_folders`; стек с
именованным volume (`promptdb-data:/data`) скрипт назовёт явно, и тогда пути передают
вручную: `make backup DATA_DIR=/path BACKUP_DIR=/path`.

```bash
mkdir -p /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups
# если папки до этого создал root: chown -R 1000:1000 /mnt/data_2/PromptDB/{data,backups}
docker compose down && docker compose up -d   # или make up: папки он создаёт сам
```

Проверить, что библиотека действительно на своём диске, можно и со стороны хоста, и прямо
из контейнера:

```bash
python3 scripts/compose-folders.py               # какие папки возьмёт make
docker compose config | grep -A3 volumes          # что compose прочитал
docker inspect promptdb --format '{{json .Mounts}}'   # чем контейнер смонтирован на самом деле
docker compose exec promptdb python -c "import os; print(sorted(os.listdir('/data')), os.access('/backups', os.W_OK))"
```

Монтирование применяется только при пересоздании контейнера: после правки файла нужен
`docker compose down && docker compose up -d`, а не `restart`.

Диск должен быть смонтирован до запуска — иначе вместо библиотеки в контейнер
ляжет пустой каталог. Архивы копий при этом остаются рядом с данными, но не внутри
каталога данных: приложение откажет писать копию в `data/`.

`make run` и `make previews` на хосте используют те же каталоги, что и контейнер, —
но одновременно с контейнером их запускать нельзя: один `library.db`, два процесса.
Остановите стек (`make down`), прежде чем поднимать приложение на хосте.

### Перенос существующей библиотеки

Хост-приложение и контейнер не должны работать с одним `./data` одновременно —
выберите что-то одно. Чтобы файлы в `data/` оставались принадлежащими вашему пользователю,
запишите свой uid/gid в `docker-compose.yml` — в строку `user:` сервиса `promptdb` — и
передайте те же числа смене владельца: `PROMPTDB_UID=… PROMPTDB_GID=… make perms`. Наоборот,
`make perms` без чисел отдаёт каталоги тому uid/gid, под которым работает контейнер.

Затем откройте Настройки → Backups: сохранённая папка копий — абсолютный путь
конкретного хоста (например `/home/user/PromptDB/backups`), и из контейнера её не
видно, создание копии ответит «the backup directory cannot be created». Замените её
на `/backups` — этот каталог уже смонтирован из хост-папки, объявленной в `x-folders:`.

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

Раньше контейнер по умолчанию работал под uid `10001`, и каждый первый запуск кончался правкой
переменных хоста: теперь это `1000:1000`, записанные в `docker-compose.yml` буквально. Каталог,
оставшийся в чужом владении, стек сам не перекрашивает — старт ответит
`the data directory … is not writable` и назовёт путь; чинит это одна `make perms`.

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
Environment=PROMPTDB_DATA_DIR=/srv/promptdb/data
# Окно первоначальной настройки достаточно открыть один раз. Если сервис ставится
# без браузера, аккаунт можно передать заранее (только для первого старта):
# Environment=PROMPTDB_PASSWORD=<пароль>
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
| `Permission denied` / «the data directory … is not writable» при старте | каталог принадлежит не тому uid, под которым работает контейнер — чаще всего его создал root: `make perms`, либо `user:` в `docker-compose.yml` = владелец каталога. Read-only mount приложение не обходит, оно только называет путь |
| `make perms` не помог | `user:` в `docker-compose.yml` и числа команды должны совпасть: `PROMPTDB_UID=$(id -u) PROMPTDB_GID=$(id -g) make perms`, затем `docker compose up -d` (не `restart`) |
| `search_engine: "like"` в `/api/health` | сборка SQLite без FTS5; поиск работает через `LIKE`, результаты чуть менее точные |
| `database is locked` | второй писатель на том же файле (например, `sqlite3` CLI в той же папке); у приложения `busy_timeout = 30 s` |
| у видео нет превью-кадра (`has_preview: false`) | в образе/хосте нет `ffmpeg`; проверьте `PROMPTDB_FFMPEG_PATH`, затем `python3 -m app previews`. Лента при этом всё равно показывает первый кадр — его рисует браузер |
| `413` от nginx, а не от приложения | `client_max_body_size` меньше `PROMPTDB_MAX_UPLOAD_MB` |
| миниатюри нет, `has_thumb: false` | в Pillow нет кодека нужного формата; миниатюра пишется в PNG/JPEG либо пропускается |
| миниатюр нет вообще, интерфейс при этом работает | Pillow не импортируется: `docker compose exec promptdb python -c "import PIL; print(PIL.__version__)"`. Сборка образа проверяет импорт, так что помогает `docker compose build --no-cache` |
| браузер снова спрашивает пароль | сессия живёт 30 дней; убедитесь, что cookie не отбрасывается (`PROMPTDB_COOKIE_SECURE` ≠ HTTPS) |
| `409 setup_required` в ответ на любой `/api/...` | окно первоначальной настройки ещё не заполнено — откройте инстанс в браузере. Так же отвечает библиотека, восстановленная из копии, сделанной до окна: у неё нет пользователя, поэтому окно появится снова |
| окно появилось повторно на настроенном инстансе | восстановили копию без таблицы `users` (или удалили её из базы). После ответа окна настройки и аккаунт снова лежат в библиотеке |

Полезные команды:

```bash
docker compose exec promptdb stats            # счётчики и объём хранилища
cd backend && python3 -m app stats            # то же на bare metal
cd backend && python3 -m app previews         # пересобрать недостающие миниатюры и кадры
curl -s localhost:8765/api/health             # готовность и поисковый движок
```
