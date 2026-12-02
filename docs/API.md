# JSON API

[Русский](API.md) · [English](API.en.md)

Все эндпоинты — под `/api`. Формат — JSON в UTF-8; ответы не содержат HTML.
Примеры ниже рассчитаны на `http://127.0.0.1:8765`.

## Общие правила

**Аутентификация.** Два равноценных способа:

- HTTP Basic: `PROMPTDB_USERNAME` + пароль (нужен скриптам и `curl`).
- Cookie `promptdb_session` — выдаётся `POST /api/login`; обязательна для
  `<img>`/`<video>` в браузере, которые не умеют слать Basic-заголовок.

`AUTH_ENABLED=false` — аутентификация не требуется нигде.

**CSRF.** Все мутации (`POST`, `PUT`, `PATCH`, `DELETE`) над `/api` и `/media`
требуют заголовок `X-Requested-With` (значение любое). Без него — `403 forbidden`.

**Ошибки.** Единая форма:

```json
{"error": {"code": "validation_error", "message": "steps must be an integer"}}
```

| Код | HTTP | Когда |
|---|---|---|
| `bad_request` | 400 | некорректный запрос, битый multipart, некорректный `limit`/`sort` |
| `forbidden` | 403 | у мутации нет заголовка `X-Requested-With` |
| `unauthorized` | 401 | нет/неверных учётных данных |
| `not_found` | 404 | нет элемента, группы, тега, загрузки, файла на диске |
| `method_not_allowed` | 405 | путь существует, метода нет |
| `conflict` | 409 | дубликат имени группы/тега |
| `payload_too_large` | 413 | файл больше `PROMPTDB_MAX_UPLOAD_MB`, тело больше лимита |
| `unsupported_media_type` | 415 | формат не из белого списка |
| `validation_error` | 422 | поля не проходят проверку |

**Пагинация.** Единая пара `limit`/`offset` и ответ с `total`, `has_more`.
`limit` ленты — 1…500 (по умолчанию из настроек), `offset` — до 1 000 000 000;
за пределами конца — пустой `items` при корректном `200`.

## Служебные

| Метод | Назначение |
|---|---|
| `GET /api/health` | `{status, version, time, search_engine}` — публичный, используется healthcheck'ом |

Публичны только `/api/health` и `/api/session`; всё остальное под `/api` требует
аутентификации.
Пока инстанс не настроен (в `users` нет строки), правила другие: доступны только
`/api/health`, `/api/session` и `/api/setup`, остальные отвечают
`409 setup_required`.
| `GET /api/session` | `{authenticated, auth_enabled, username}` — публичный |
| `GET /api/setup` | `{setup_required, version, suggestions}` — публичный; `suggestions` — текущие значения, с которых окно первоначальной настройки стартует, плюс `writable_roots` (каталоги, в которые этот процесс может писать) и `fixed_folders` (папки задает раскладка, окно их не спрашивает) |
| `POST /api/setup` | ответы окна: `{username, password, password_confirm, auth_enabled, data_dir, backup_dir, backup_auto_enabled, backup_time, backup_keep, items_per_page, thumbnail_max_edge, host, port}` → сохранённые значения плюс `moved` и `listen.restart_required`. Публичный только пока инстанс не настроен; после — `409` |
| `POST /api/login` | `{username, password}` → `{authenticated, username, cookie: true}` + `Set-Cookie`. Требует Basic-учётные данные в заголовке: эндпоинт меняет Basic на cookie-сессию |
| `POST /api/logout` | сбрасывает cookie |
| `GET /api/stats` | счётчики (в том числе `ungrouped` — материалы без группы) и объём хранилища |
| `GET /api/settings` | эффективные настройки, в том числе `home_group_ids` |
| `PUT /api/settings` | меняет `thumbnail_max_edge` (64–2048), `items_per_page` (1–500) и `home_group_ids` (список id групп, видимых на главной; `[]` — главная пустая) |
| `GET /api/backups` | каталог копий, настройки хранения, когда следующая автоматическая |
| `POST /api/backups` | копия сейчас; необязательное тело `{dir, keep}` → `201` |
| `PUT /api/backups/settings` | `{dir, keep, auto_enabled, auto_time}` — хотя бы одно поле |
| `POST /api/backups/restore` | `{"name": "…"}` — живая библиотека заменяется копией |
| `GET /api/backups/{name}/download` | сам архив, `application/gzip` |
| `DELETE /api/backups/{name}` | удалить архив, библиотеку не трогая |
| `POST /api/library/clear` | удалить материалы целиком или выбранных групп → `{removed, kept, backup}` |

Значения, сохранённые через `PUT /api/settings`, хранятся в базе и имеют приоритет
над переменными окружения. `home_group_ids` — это не настройка-число, а вид
групп: `PUT` выставляет флаг `show_on_home` у перечисленных групп и снимает его
у остальных. Неизвестный id или не список — `422`; проверка выполняется до
записи, поэтому отклонённый запрос не меняет ни числа, ни группы.

`POST /api/setup` проверяет все поля до первой записи — опечатка в последнем не оставляет
сохранёнными первые двенадцать. Пароль не имеет ни минимальной длины, ни требований к
составу (потолок 512 символов — дальше он не влезает в Basic-заголовок). `data_dir`
переносит библиотеку на другой диск только пока она пуста, поэтому окно предлагается
именно на первом запуске; `host` и `port` применяются после перезапуска.

`data_dir` и `backup_dir` необязательны: без них остаются текущие. Когда раскладка объявила
папки фиксированными (`PROMPTDB_FIXED_FOLDERS`, а в контейнере и так — это смонтированные
каталоги), ответ, который пытается перенести одну из них, получает `422` с указанием, где её
менять: в блоке `x-folders:` внутри `docker-compose.yml` или через `PROMPTDB_DATA_DIR` /
`PROMPTDB_BACKUP_DIR` на хосте.

`GET /api/stats`:

```json
{"items": 1284, "images": 1200, "videos": 84, "favorites": 61, "with_prompt": 1198,
 "groups": 12, "tags": 340, "ungrouped": 7,
 "storage": {"total_bytes": 4123456789,
             "kinds": {"originals": {"files": 1284, "bytes": 3900000000},
                       "thumbs": {"files": 1284, "bytes": 120000000},
                       "previews": {"files": 84, "bytes": 21000000},
                       "uploads": {"files": 0, "bytes": 0}},
             "database_bytes": 1048576}}
```

## Резервные копии

Копия — один `promptdb-<UTC>.tar.gz`: `library.db`, `originals/`, `thumbs/`,
`previews/` и `manifest.json`. Формат совпадает с `scripts/backup.sh`, поэтому
архивы взаимозаменяемы.

```json
{"dir": "/srv/promptdb/backups", "keep": 2, "auto_enabled": true,
 "auto_time": "03:15", "next_run": "2026-11-30",
 "last": {"run": "2026-11-29T03:15:04+00:00",
          "file": "promptdb-20261129-031500Z.tar.gz", "status": "ok"},
 "max_keep": 60, "exists": true,
 "archives": [{"name": "promptdb-20261129-031500Z.tar.gz", "bytes": 1048576,
               "modified_at": "2026-11-29T03:15:04+00:00"}]}
```

- `keep` — 0…60, `0` значит «хранить всё»; при уменьшении лишнее удаляется сразу.
- `auto_time` — `HH:MM` локального времени сервера, одна копия в сутки.
- `PUT /api/backups/settings` с пустым телом даёт `422`; пустой `dir` — тоже.
- `POST /api/backups` добавляет к ответу `archive` и `pruned` — какие архивы
  удалены по правилу хранения.
- `POST /api/backups/restore` добавляет `from`, `counts`, `manifest`, `kept` и
  `safety` — архив живой библиотеки, написанный перед откатом. Живой каталог при
  этом переезжает в `<data>.before-restore.<UTC>`.
- `name` — только имя файла из каталога копий: путь из запроса не используется,
  чужой путь даёт `422`, несуществующий архив — `404`.
- Пока идёт копия или откат, остальные запросы дают `409`.
- При включённой аутентификации `restore` отдаёт новый `Set-Cookie`: таблица
  сессий тоже пришла из архива.

## Очистка библиотеки

`POST /api/library/clear` удаляет материалы и их файлы на диске. Группы и теги
остаются — уходит только то, что в них лежит, поэтому структура, собранную в
настройках, терять не нужно.

```json
{"all": true, "backup": true}
{"group_ids": [3, 7, "none"], "backup": true}
```

- `all: true` — вся библиотека; `group_ids` — список id групп, `"none"` означает
  материалы без группы. Ни одного и ни другого — `422`.
- Материал состоит в нескольких группах: очистка любой из них удаляет его.
- `backup` (по умолчанию `true`) — перед удалением пишется страховая копия всей
  библиотеки, её имя приходит в ответе; восстановить её можно на той же странице.
  `backup: false` — без копии.
- Ответ: `{"removed": 12, "kept": 40, "all": false, "groups": ["Persons"],
  "no_group": false, "backup": "promptdb-20261130-041500Z.tar.gz"}`.
- Несуществующий id группы — `422` (ничего не удаляется), пустая выборка — `422`.
- Очистка идёт под тем же замком, что копия и откат: одновременно работает только
  одно из трёх, остальные запросы дают `409`.

## Загрузка файла → создание элемента

Загрузка и создание — два шага, чтобы метаданные можно было показать и
отредактировать до появления элемента в ленте.

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' \
     -F file=@image.png http://127.0.0.1:8765/api/uploads
```

`201` →

```json
{"upload_id": "6f2c…", "media_type": "image", "mime_type": "image/png",
 "file_size": 2048576, "width": 1024, "height": 1024, "duration": null,
 "original_name": "image.png",
 "metadata_hints": {"prompt": "a red fox in the snow", "negative_prompt": "blurry",
                    "model_name": "dreamlike-xl", "seed": "41526899484532",
                    "sampler": "DPM++ 2M Karras", "steps": 28, "cfg_scale": 7.5}}
```

`metadata_hints` — то, что файл рассказывает о своём запуске: текст A1111, граф
ComfyUI (PNG-чанки или теги контейнера видео) и JSON-блок кастомной ноды
сохранения. Прочитанное применяется к пустым полям при создании элемента и не
перезаписывает то, что передано явно; `scheduler` и LoRA уезжают в `extra_parameters`.

Формат определяется по магическим байтам, расширение и заявленный MIME только
подтверждают выбор; неподписанный под расширение файл — `415`. Вместо multipart
можно отправить тело файла (`Content-Type: image/png`), имя — в `?name=` или
`Content-Disposition`.

`GET /api/uploads/{upload_id}` — проверка, что загрузка ещё жива;
`DELETE /api/uploads/{upload_id}` — отменить (`204`). Неиспользованные загрузки
удаляются автоматически через 6 часов.

Создание элемента:

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' -H 'Content-Type: application/json' \
  -d '{"upload_id":"6f2c…","title":"Fox","use_metadata_hints":true,
       "tags":["animals","snow"],"groups":["Winter"],"is_favorite":true}' \
  http://127.0.0.1:8765/api/items
```

`201` → полный объект элемента. Поля: `upload_id` (обязательно), `title`,
`description`, `prompt`, `negative_prompt`, `model_name`, `seed`, `sampler`,
`steps`, `cfg_scale`, `extra_parameters` (объект), `is_favorite`,
`use_metadata_hints` (подставить значения из `metadata_hints`, если поля не
переданы явно), `groups[]` и `tags[]` — имена **или** числовые id; неизвестные
имена создают группу/тег.

## Лента и поиск

`GET /api/items`

| Параметр | Значения |
|---|---|
| `q` | полнотекстовый запрос (FTS5, при отсутствии — `LIKE`); не-латиница поддерживается |
| `type` | `image` \| `video` \| `all` |
| `favorite` | `1` — только избранное |
| `group`, `tag` | id; повторяется несколько раз |
| `no_group` | `1` — только материалы, не входящие ни в одну группу (страница «No group») |
| `group_match`, `tag_match` | `any` (по умолчанию) \| `all` |
| `home` | `all` — не ограничивать ленту группами главной страницы (по умолчанию лента ограничена) |
| `model` | точное имя модели без учёта регистра |
| `has_prompt` | `1` — только с непустым промптом |
| `sort` | `created_desc` (default), `created_asc`, `updated_desc`, `updated_asc`, `title_asc`, `title_desc`, `id_desc` |
| `limit`, `offset` | пагинация |

Ответ: `{items, total, limit, offset, has_more, filters}`; в `filters` есть
`home_only` — `true`, если лента ограничена группами главной страницы.

Главная страница курируется: без `home=all` и без явного `?group=` /
`/api/groups/{id}/items` / `?no_group=1` видны только материалы отмеченных в
настройках групп (`groups.show_on_home`). Отмечено ноль групп — лента пустая.
Поиск, фильтр по типу и избранное сужают уже этот набор; избранное во фронтенде
открывается с `home=all`.

`?no_group=1` — список материалов без группы. Курирование его не ограничивает (по
определению таких материалов нет ни в одной группе), а остальные фильтры работают
как обычно. На уровне SQL это `NOT EXISTS` по `media_groups`.

Элемент ленты:

```json
{"id": 1042, "title": "Fox", "media_type": "image", "mime_type": "image/png",
 "file_size": 2048576, "width": 1024, "height": 1024, "duration": null,
 "is_favorite": true, "has_prompt": true, "model_name": "dreamlike-xl",
 "created_at": "2026-11-29T10:00:00.000+00:00", "updated_at": "2026-11-29T10:05:12.000+00:00",
 "thumb_url": "/api/items/1042/thumb?v=2026-11-29T10:05:12.000%2B00:00",
 "preview_url": null, "file_url": "/api/items/1042/file", "aspect_ratio": 1.0,
 "groups": [{"id": 3, "name": "Winter", "item_count": 12}],
 "tags": [{"id": 7, "name": "animals", "count": 40}]}
```

`?v=` — ключ кэша миниатюры, меняется при правке элемента.

## Элемент

| Метод | Что делает |
|---|---|
| `GET /api/items/{id}` | полный объект |
| `PATCH`/`PUT /api/items/{id}` | частичное обновление тех же полей, что и при создании; `upload_id` заменяет файл (нельзя заменить изображение видео) |
| `DELETE /api/items/{id}` | `204`; удаляет файл, миниатюру и превью |
| `POST /api/items/{id}/favorite` | `{is_favorite: true\|false}` |
| `POST /api/items/{id}/groups` · `DELETE /api/items/{id}/groups/{group_id}` | связи с группами |
| `POST /api/items/{id}/tags` · `DELETE /api/items/{id}/tags/{tag_id}` | связи с тегами |

В детали добавлены `description`, `prompt`, `negative_prompt`, `seed`, `sampler`,
`steps`, `cfg_scale`, `file_name`, `extra_parameters` (объект или `null`),
`has_thumb`, `has_preview` и `workflow` — `{kind: "workflow"|"prompt", bytes: N}`
или `null`. `file_name` — имя, с которым файл загрузили; для
старых записей, где оно не сохранилось, — пусто (служебный id
временного хранилища наружу не выводится). Сам граф в деталь не кладётся: он весит сотни килобайт и нужен только
тогда, когда пользователь жмёт «скопировать» или «скачать».

## Файлы

| Путь | Примечание |
|---|---|
| `GET`/`HEAD /api/items/{id}/file` | оригинал; `?download=1` — `Content-Disposition: attachment` |
| `GET /api/items/{id}/thumb` | миниатюра; `Cache-Control: public, max-age=31536000, immutable` |
| `GET /api/items/{id}/preview` | превью-кадр видео |
| `GET`/`HEAD /api/items/{id}/workflow` | ComfyUI-граф из оригинала как `application/json`; `?download=1` — вложение `<имя>-workflow.json`; `404`, если файл его не содержит |

Путь на диске берётся из строки базы, поэтому path traversal структурно невозможен.
Поддержаны `ETag`/`If-None-Match` (`304`), `Accept-Ranges: bytes` и `Range` → `206`
(для `bytes=0-` возвращается `200`, некорректный диапазон — `416`).

## Группы

| Метод | Что делает |
|---|---|
| `GET /api/groups` | `?limit&offset&sort=name\|items_desc\|created_desc\|created_asc&q` → `{groups, total, limit, offset}` |
| `POST /api/groups` | `{name, description?, cover_media_id?}` → `201`; дубликат имени — `409` |
| `GET /api/groups/{id}` | строка группы |
| `PATCH`/`PUT /api/groups/{id}` | `{name?, description?, cover_media_id? \| null}` — обложка |
| `DELETE /api/groups/{id}` | `204`; материалы **не** удаляются |
| `GET /api/groups/{id}/items` | лента группы с теми же фильтрами и пагинацией, что у `/api/items` |

Строка группы: `{id, name, description, show_on_home, cover_media_id,
cover_thumb_url, item_count, created_at, updated_at}`. `show_on_home` — участвует
ли группа в ленте главной страницы; у новых групп флаг `0`, меняют его только
настройки.

## Теги

| Метод | Что делает |
|---|---|
| `GET /api/tags` | `?limit&sort=popular\|name\|created_desc&q` → `{tags, total}` |
| `GET /api/tags/popular` | `{tags}` — самые употребимые теги (`?limit=40&q=`) |
| `POST /api/tags` | `{name}` → `201` |
| `GET /api/tags/{id}` | `{id, name, created_at, count}` |
| `PATCH`/`PUT /api/tags/{id}` | `{name}` — переименование; совпадение с существующим тегом (без учёта регистра) **объединяет** теги, остаётся исходное написание. `{merge_into: <id>}` — явное объединение |
| `DELETE /api/tags/{id}` | `204`; у материалов теги снимаются |
| `GET /api/tags/{id}/items` | лента материалов с тегом |

## Пример: загрузка видео с Range-воспроизведением

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' -F file=@clip.mp4 \
  http://127.0.0.1:8765/api/uploads
# → media_type: "video", duration, width/height из ffprobe
curl -u admin:secret -H 'X-Requested-With: fetch' -H 'Content-Type: application/json' \
  -d '{"upload_id":"…","title":"Clip"}' http://127.0.0.1:8765/api/items
curl -u admin:secret -H 'Range: bytes=0-1023' \
  -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/api/items/1043/file
# 206
```
