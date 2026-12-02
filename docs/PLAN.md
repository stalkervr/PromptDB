# План разработки — AI Prompt Library

[Русский](PLAN.md) · [English](PLAN.en.md)

Документ фиксирует выбранный стек, архитектуру и поэтапный план реализации
спецификации `PROMPT_LIBRARY_SPEC.md`. Каждый этап завершается коммитом.

## 1. Выбор технологического стека

Критерии из спецификации (§11): простота self-hosted развёртывания один
`docker compose up -d`, надёжность хранения, производительность на 10 000+
изображений, простая резервная копия, отсутствие внешних облаков и обязательных
внешних API, возможность развития.

| Слой | Решение | Обоснование |
|---|---|---|
| Backend | Python 3.12+ (stdlib: `http.server`, `sqlite3`, `hashlib`, `mimetypes`) | Один процесс-монологит, нулевые runtime-зависимости → минимальная поверхность уязвимостей, мгновенный старт, простое обновление образа |
| Изображения | Pillow (единственная внешняя зависимость) | Зрелая библиотека: JPG/PNG/WEBP/GIF/AVIF, генерация миниатюр |
| Видео | `ffmpeg` / `ffprobe` (outils в образе) | Метаданные и превью-кадр; при отсутствии бинарника приложение деградирует корректно |
| База данных | SQLite (WAL) + FTS5 | Отдельный файл → резервное копирование одной кнопией; FTS5 — полнотекстовый поиск по промтам; миграции — простые `.sql` |
| Frontend | Vanilla JS (ES-модули) + CSS без сборщика | Нет `node_modules` в образе, нет сборки, кэширование по ETag; при этом Masonry, IntersectionObserver и theme switching полностью реализуются нативно |
| Деплой | Docker (multi-stage) + docker-compose, volumes | Требование §14 |

Отказ от SPA-фреймворка осознанный: приложение обслуживает один пользователь
на своём сервере, рендерится на клиенте из простых модулей, а сборщик Vite/React
добавил бы цепочку сборки без выигрыша для требований спецификации.

## 2. Архитектура

```
Browser (vanilla JS: masonry feed, viewer modal, upload form)
   │  JSON API + HTTP Basic auth + Range для видео
   ▼
backend/app
   ├── web/        HTTP-сервер, роутер, запрос/ответ, multipart, static
   ├── api/        items, groups, tags, uploads, settings (thin слой)
   ├── queries.py  SQL: поиск, фильтрация, сортировка, пагинация
   ├── media/      хранилище файлов, миниатюры, видео-метаданные, загрузка
   ├── auth.py     HTTP Basic + scrypt хэш пароля
   ├── db.py       соединения, миграции, pragma
   └── config.py   переменные окружения
   ▼
data/  (один volume)
   ├── library.db          SQLite
   ├── originals/<yy>/<id>.<ext>
   ├── thumbs/<yy>/<id>.webp
   ├── previews/<yy>/<id>.jpg     (видео-превью)
   └── uploads/                   временные загрузки
```

Модули зависят только внутрь: `api → queries/media → db/config`. Frontend не
знает о путях на диске: файлы отдаются эндпоинтами `/api/items/{id}/file|thumb|preview`,
путь всегда берётся из базы, а не из запроса (защита от path traversal).

## 3. Модель данных (§12)

`media_items`, `groups`, `tags`, `media_groups`, `media_tags`, `app_settings`,
`schema_migrations`; FTS5-таблица `media_search` с внешним содержимым и
триггерами синхронизации. Связи многие-ко-многим с `ON DELETE CASCADE`,
уникальность имён групп/тегов (NOCASE), индексы по полям сортировки, поиска,
фильтрации и избранного. Удаление группы не удаляет материалы.

## 4. API (§12.1)

| Метод | Назначение |
|---|---|
| `GET /api/health` | готовность, версия |
| `GET/POST /api/items` | лента с фильтрами/сортировкой/пагинацией; создание |
| `GET/PATCH/DELETE /api/items/{id}` | просмотр, редактирование, удаление |
| `POST /api/items/{id}/favorite` | избранное |
| `POST/DELETE /api/items/{id}/groups/{gid}` | состав групп |
| `GET /api/items/{id}/file\|thumb\|preview` | раздача медиа c Range/ETag |
| `POST /api/uploads` | multipart/range-safe загрузка файла во временное хранилище |
| `GET/POST/PATCH/DELETE /api/groups` | группы |
| `GET/POST/PATCH/DELETE /api/tags` | теги (популярные, счётчики) |
| `GET/PUT /api/settings` | настройки (размер миниатюр, размер страницы) |
| `GET /api/stats` | счётчики для сайдбара |

Списки: `limit`/`offset` + `total` (серверная пагинация для infinite scroll).

## 5. Безопасность (§13)

HTTP Basic (отключаемый `AUTH_ENABLED=false`), пароль — `hashlib.scrypt`,
константное сравнение. Так как браузер не отправляет заголовок `Authorization`
для `<img>`/`<video>`, успешный логин дополнительно выдаёт HttpOnly cookie
`promptdb_session` с opaque-токеном (в БД хранится только SHA-256 токена, срок —
30 дней, отзыв при logout); медиа-запросы проходят по Basic **или** по этой
cookie. Все write-запросы к API требуют заголовок `X-Requested-With`. whitelist расширений и MIME, проверка «магии» файла,
лимит размера; сгенерированные имена файлов (`<id>.<ext>`), никакого
пользовательского пути на диске; параметры SQL только через placeholders;
HTML экранируется на клиенте (`textContent`); `X-Content-Type-Options`,
`Content-Disposition` для оригиналов, отсутствие CORS для write-операций +
обязательный заголовок `X-Requested-With` (CSRF-защита); статика отдаётся из
белого списка с нормализацией пути.

## 6. Этапы

Статус: ✅ завершён (коммит), ⏳ в работе, ⬜ ожидается.

| # | Этап | Результат | Коммит | Статус |
|---|---|---|---|---|
| 0 | Инициализация | `.gitignore`, план | `chore: initialize repository and development plan` | ✅ |
| 1 | Каркас backend | config, db, миграции, схема | `feat(db): configuration, sqlite schema and migrations` | ✅ |
| 2 | HTTP-слой | сервер, роутер, запрос/ответ, multipart, static, auth | `feat(web): http server, router, multipart and basic auth` | ✅ |
| 3 | Медиа-слой | загрузка, валидация, миниатюры, видео-метаданные | `feat(media): upload store, thumbnails and video metadata` | ✅ |
| 4 | API материалов | CRUD, фильтры, поиск, пагинация | `feat(api): items CRUD with search, filters and pagination` | ✅ |
| 5 | API групп/тегов | CRUD, связи, избранное, статистика | `feat(api): groups, tags, favorites and stats endpoints` | ✅ |
| 5.1 | Сессии | cookie-сессия для медиа-запросов | `feat(auth): session cookie so media subresources stay authorized` | ✅ |
| 6 | Frontend: обзор | оболочка, темы, логин, masonry + infinite scroll, избранное, ленты группы/тега, просмотр only-read, быстрый «Add» | `feat(web): pinterest-style masonry feed with infinite scroll` | ✅ |
| 7 | Frontend: просмотр/добавление | просмотр: редактирование, удаление с подтверждением, зум, группы/теги прямо в модалке; полная форма загрузки §5.1–§5.3 (очередь файлов, dropzone, предзаполнение из метаданных файла) | `feat(web): viewer modal, prompt copy and upload form` | ✅ |
| 8 | Frontend: organization | CRUD групп/тегов, обложки, merge тегов, настройки, счётчики | `feat(web): groups, tags, favorites, settings and theming` | ✅ |
| 9 | Тесты | 149 тестов: unit + end-to-end через реальный обработчик | `test: unit and end-to-end coverage of core flows` | ✅ |
| 10 | Деплой | multi-stage Dockerfile, compose с healthcheck и non-root, `.env.example`, `Makefile`, `scripts/backup.sh`, `scripts/restore.sh`, `scripts/seed_demo.py` | `build: docker compose deployment and backup scripts` | ✅ |
| 11 | Документация | README (быстрый старт, конфигурация, безопасность) + `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/DEPLOYMENT.md`, `docs/BACKUP.md` | `docs: installation, configuration, backup and restore guides` | ✅ |
| 12 | Дизайн оболочки | одна тональность панели меню, боковой и подвала, лента в рамке с внутренней тенью, одинаковые радиусы и высоты элементов, модалки в той же рамке, плитка ленты мельче | `style(settings): four compact cards in one row…`, `fix(web): …` | ✅ |
| 13 | Рабочий процесс из файла | кнопка «скачать / скопировать workflow»: граф ComfyUI читается из PNG и из контейнера видео (MP4/MOV без `ffprobe`) | `feat(workflow): hand back the ComfyUI graph stored inside the original` | ✅ |
| 14 | Параметры генерации | подсказки по возрастанию доверия: A1111 → граф ComfyUI → блок кастомной ноды; в модалке запуск отдельно, остальное в сворачиваемых списках | `feat(metadata): read generation parameters out of the graph itself` | ✅ |
| 15 | Копии из приложения | копия кнопкой, хранение последних N, суточное расписание, восстановление, очистка библиотеки целиком или по группам | `feat(backup): …`, `feat(library): clear the whole library or chosen groups from Settings` | ✅ |
| 16 | Группы на главной | видимость групп настраивается в Настройках, материалы без группы — в плитке «No group» | `feat(home): let Settings decide which groups reach the home page` | ✅ |
| 17 | Окно первоначальной настройки | аккаунт и настройки инстанса в `users` / `app_config`, первое окно в браузере, перенос библиотеки на другой диск, `reset-password` вместо генерируемого пароля | `feat(setup): …`, `fix(auth): keep the password a restart used to throw away` | ✅ |
| 18 | Деплой без настройки | `start.py` в корне и чистая остановка по Ctrl+C, `docker compose build` → `docker compose up` без `.env`, healthcheck проходит до ответа окна | `feat(deploy): two commands from a clone to a running library` | ✅ |
| 19 | Настройки в одном файле | `.env` и `.env.example` убраны, каждое значение — литерал в `docker-compose.yml`, хост-каталоги библиотек и копий смонтированы в обоих сервисах, `Makefile` повторяет ту же пару | `refactor(deploy): keep every setting in one compose file` | ✅ |
| 20 | Один источник пути | хост-каталоги записаны в одном месте файла — блок `x-folders:`, который контейнер монтирует через `<<: *folders`; `scripts/compose-folders.py` печатает их для `make dirs/backup/restore/previews/perms`, в `Makefile` своего пути больше нет | `refactor(deploy): read the host folders out of the compose file` | ✅ |
| 21 | Один контейнер | сервис `perms` из стека убран: каталоги создаёт оператор (`make dirs`), владельца меняет он же — `make perms` или `docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb` | `refactor(deploy): leave the folder ownership to the operator` | ✅ |
| 22 | Документация на двух языках | у каждого документа появился английский двойник (`README.en.md`, `docs/*.en.md`), русский остаётся основным, каждая страница начинается с переключателя языка; `test_docs.py` следит, что у документа есть двойник и что языки ссылаются друг на друга | `docs(i18n): mirror every document in English` | ✅ |

Правило фронта (важно для CSP `style-src 'self'` без `'unsafe-inline'`): в
шаблонах не генерируются атрибуты `style=""`, динамические размеры задаются
через CSSOM (`element.style.…`); данные выводятся только через `textContent`.

## 7. Стратегия проверки

Тесты (`backend/tests`, стандарт `unittest`) гоняют запросы через **настоящий**
`PromptDBHandler` (разбор запроса, роутер, middleware, ответ) с временным `data/`:
загрузка → миниатюра → лента → поиск → редактирование → группы/теги → удаление,
плюс пагинация, Range-запросы для видео, auth 401, path traversal, CSRF-заголовок,
идемпотентность миграций и сохранность данных после «перезапуска» (повторное
открытие базы). Сокеты в песочнице разработки недоступны, поэтому порт не
поднимается — транспорт заменён in-memory потоками, логика сервера остаётся
боевой.

Три файла добавлены на этапе 9: `test_feed_edges.py` (границы поиска: LIKE-ветка без
FTS5, экранирование `%`/`_`, не-латиница, некорректные `limit`/`offset`, размер
страницы из настроек, уникальность `?v=` у миниатюр), `test_upload_limits.py`
(потолок размера в multipart и в raw-body, обрезанный/некорректный multipart,
отсутствие «мусора» в `uploads/` после отказа) и `test_end_to_end.py` (полный
проход загрузчик → лента → поиск → правка → группы/теги → статистика → удаление →
перезапуск). Он нашёл два реальных дефекта: метки времени с точностью до секунды
ломали сортировку «Recently edited» и кэш-ключ миниатюр, а статистика хранилища
не учитывала незавершённые загрузки.

`backend/tests/test_frontend_assets.py` проверяет контракты фронта без JS-раннера:
оболочка и все её ассеты отдаются, ES-импорты разрешаются, каждый `getElementById`
и каждая иконка спрайта объявлены в `index.html`, ни один модуль не печатает
`style=""`, каждый вызов `api.…` существует, а `accept` выбора файла совпадает со
списком форматов сервера. Именно эта проверка нашла потерянный `api.tag()`.

`backend/tests/test_deployment.py` (18 тестов) выполняет сами скрипты против реальной
библиотеки: `backup.sh` делает снимок работающей БД (online backup API) и проверяет
`integrity_check`, архив содержит `library.db`, `manifest.json`, оригиналы и миниатюры;
после стирания каталога `restore.sh` восстанавливает материалы, и открытое заново
приложение видит 2 элемента, их промт, теги, группы, миниатюру и исходный файл.
Отдельно проверяется, что restore без `--force` не трогает живую библиотеку, что
старые архивы обрезаются до `--keep`, и что демо-файлы `seed_demo.py` несут
`parameters`, которые приложение действительно извлекает. Тесты нашли три реальных
дефекта: `$work/db` не создавался перед снимком, `grep -q` в пайплайне обрывал `tar`
по SIGPIPE (ошибочный вердикт «это не бэкап»), а метка архива с точностью до секунды
склейла несколько бэкапов в один файл.

`backend/tests/test_docs.py` (8 тестов) держит документацию в согласии с деревом:
относительные ссылки ведут на существующие файлы, упомянутые `make`-цели объявлены в
`Makefile`, упоминаемые скрипты существуют и исполняемы, все названные переменные
реально читаются `app/config.py` (или относятся к хосту), а ссылка из
интерфейса всегда ведёт на существующий файл.
Плюс двойники: у каждой русской страницы есть английская версия, и обе ссылаются
друг на друга.

Docker-сборка проверяется пользователем
в среде с сетью: `docker compose up -d` (в песочнице разработки демон Docker недоступен).

## 8. Чек-лист приёмки (§19) и где он закрыт

| Критерий | Реализация | Проверка |
|---|---|---|
| Pinterest-лента с бесконечной прокруткой | `web/js/feed.js`: masonry-колонки + `IntersectionObserver` | `test_items_api.py`, `test_feed_edges.py` |
| Светлая и тёмная темы | `web/js/theme.js` (+ `prefers-color-scheme`), переменные в `app.css` | `test_frontend_assets.py` |
| Адаптивный интерфейс | брейкпоинты 1180/900/560 px, `prefers-reduced-motion` | визуально; CSS отдаётся — `test_frontend_assets.py` |
| Боковая навигация и поиск | `web/index.html`, фильтры ленты → `GET /api/items?q=` | `test_items_api.py`, `test_feed_edges.py` |
| Загрузка изображения и видео | `POST /api/uploads` (multipart/raw), белый список по магическим байтам | `test_media.py`, `test_upload_limits.py`, `test_end_to_end.py` |
| Prompt и Negative Prompt, редактирование, удаление | `POST/PATCH/DELETE /api/items…` | `test_items_api.py`, `test_viewer_actions.py`, `test_end_to_end.py` |
| Скачивание оригинала | `GET /api/items/{id}/file?download=1` | `test_end_to_end.py` |
| Копирование промпта | `viewer.js` (Clipboard API и fallback) | `test_viewer_actions.py`, контракт `api.*` в `test_frontend_assets.py` |
| Избранное | `POST /api/items/{id}/favorite`, фильтр `?favorite=1` | `test_items_api.py`, `test_end_to_end.py` |
| Создание, переименование и удаление групп; несколько групп у материала | `docs/API.md` → Groups, `cover_media_id` | `test_groups_tags.py`, `test_viewer_actions.py` |
| Теги и фильтрация по группам/тегам | `group_match`/`tag_match` = `any`/`all`, объединение тегов | `test_groups_tags.py`, `test_feed_edges.py` |
| Медиа на сервере и миниатюры | `app/media/storage.py` (256 подкаталогов), Pillow | `test_media.py`, `test_end_to_end.py` |
| База сохраняется между перезапусками | SQLite WAL, миграции при открытии | `test_end_to_end.py` (второе приложение поверх того же каталога) |
| Серверная пагинация | `limit`/`offset`, `total`, `has_more` | `test_feed_edges.py` |
| Инструкция по резервному копированию | `docs/BACKUP.md`, `scripts/backup.sh`, `scripts/restore.sh` | `test_deployment.py` (настоящий backup → restore) |
| Запуск через Docker Compose | `Dockerfile`, `docker-compose.yml`, `Makefile` | контракт образа и переменных в `test_deployment.py`; сборка — в среде с Docker |
| Конфигурация в одном файле | значения записаны буквально в `docker-compose.yml` → `app/config.py`, хост-каталоги читаются из блока `x-folders:` скриптом `scripts/compose-folders.py` | `test_config.py`, контракт compose в `test_deployment.py` |
| Данные сохраняются после перезапуска контейнера | bind-mount `/mnt/data_2/PromptDB/data:/data` | контракт compose + `test_deployment.py` |
| Документация на двух языках | `README.md` + `README.en.md`, `docs/*.md` + `docs/*.en.md`, переключатель языка на каждой странице | `test_docs.py` (двойники, ссылки, `make`-цели, переменные) |

Итог: 22 этапа выполчены и закоммичены, `cd backend && python3 -m unittest discover
-s tests -t .` — 402 теста, все зелёные.

Этапы 12–19 появились уже после спецификации: их просил заказчик по ходу работы, и
каждый закрыт тестами — `test_setup_window.py`, `test_setup_location.py` и
`test_accounts.py` держат окно первоначальной настройки (409 до ответа, перенос
библиотеки, приоритет сохранённого аккаунта над переменными окружения),
`test_viewer_actions.py` — граф и его сворачивание, `test_backups.py` и
`test_library_clear.py` — копии и очистку, `test_home_groups.py` и `test_ungrouped.py`
— видимость групп.

Отдельная история — права на смонтированные каталоги. `docker compose up` на свежем
клонировании падал на `PermissionError: [Errno 13] … '/data/originals'`: bind-mount
приносит владельца хоста, а контейнер приложения работает без root, поэтому и починить
это сам не мог. Теперь `ensure_dirs()` не роняет старт, а CLI проверяет запись до
SQLite и для всех команд (`cli.writable()`), и в стек добавлен сервис `perms`
(`docker/perms.sh`), который под root один раз отдаёт `/data` и `/backups` тому uid/gid,
под которым работает библиотека. Держат это `test_config.py`, `test_startup.py` и
контракт compose в `test_deployment.py`. Позже выяснилось, что сервис решал задачу, которой не
было: каталоги на хосте создают заранее и дают им uid/gid контейнера, и второй контейнер ради
одной `chown -R` этому только мешал — этап 21 убрал сервис, а скрипт оставил ручной командой.

Вторая половина той же истории — окно первоначальной настройки. Процесс видит пути своими
глазами, а не глазами браузера: путь, придуманный в окне контейнера, указывает на каталог
внутри слоя образа, который исчезает при первом пересоздании. Поэтому окно отвечает на два
вопроса. Сначала оно объясняет: `paths.writable_roots()` называет каталоги, в которые этот
процесс действительно может писать, и отказ `mkdir` (`paths.creation_problem()`) сохраняет
причину («Permission denied: /mnt/data_2») и добавляет, кому именно нельзя создавать папки
там и где именно выбирается диск на хосте. Затем оно перестаёт спрашивать: образ объявляет
папки
фиксированными (`PROMPTDB_FIXED_FOLDERS=1` в `Dockerfile` и `docker-compose.yml`; без явной
строки значение определяет сам `paths.in_container()`), и окно показывает `/data` и
`/backups` как есть, рядом — где их менять на самом деле (две строки блока `x-folders:` в
`docker-compose.yml`). Ответ, присланный API-клиентом и пытающийся перенести
библиотеку, получает тот же отказ (`setup._refuse_moved_folder`). Держат это
`FixedFoldersTests` в `test_setup_window.py`, тест переменной в `test_config.py`,
подсказка в `test_backups.py` и контракт образа в `test_deployment.py`.

Третья половина той же истории — сам `.env`. Он пережил и окно первоначальной настройки, и
сервис `perms`, и в итоге начал терять настройки: две переменные хост-каталогов из файла,
который лежал не рядом с тем `docker-compose.yml`, откуда
запустили compose, просто не применялись, и библиотека молча создавалась в `./data` рядом с
compose-файлом. Найти это по логу невозможно — контейнер отрабатывает штатно. Поэтому
файла настроек больше нет: `docker-compose.yml` записывает каждое значение буквально,
без подстановок из окружения, и монтирует `/data` и `/backups` из каталогов диска
в обоих сервисах — и `perms`, чтобы тот не перекрашивал папки, которых библиотека не
видит. Ту же ошибку повторял и `Makefile` со своей парой `DATA_DIR`/`BACKUP_DIR`: две
записи одного пути — это путь, который может разойтись, и `make backup` тогда снимает
библиотеку, которую контейнер не отдаёт. Поэтому хост-каталоги теперь записаны в одном
месте: `scripts/compose-folders.py` читает `x-folders:` и печатает обе папки, `make` берёт их
оттуда, а `test_make_reads_the_host_folders_from_the_compose_file` сверяет вывод скрипта с
тем, что реально смонтировано. Тот же фокус повторён внутри самого файла: пока каталоги
монтировали два сервиса, это были три записи одного пути, поэтому они объявлены блоком
`x-folders:`, а контейнер забирает его через `<<: *folders`. Стек с именованным volume папку на хосте не называет —
скрипт говорит об этом прямо, и пути передают вручную. Отсутствие интерполяции и
возвращение `.env.example` ловит `test_the_stack_is_configured_in_one_file`.
Тексты отказа (`paths.creation_problem`, `setup._refuse_moved_folder`, подсказка окна)
отправляют теперь в `x-folders:` вместо несуществующих переменных.

Четвёртая половина — документация. Репозиторий рос на русском, потому что на этом языке
говорят заказчик и разработчик: комментарии в коде, сообщения CLI и история коммитов тоже
русские. Владельцу это удобно, всем остальным — бесполезно, поэтому этап 22 не переводил
проект, а зеркалил его: рядом с каждым документом лёг второй файл с `.en` в имени, и каждая
страница начинается с переключателя между двумя. Русский остаётся источником — английский файл
никогда не становится тем, что правят, он повторяет. `test_every_page_has_an_english_twin`
падает, если документ потерял двойника, а существующие проверки (ссылки, `make`-цели,
переменные) теперь проходят по обоим языкам: руководство, обещающее несуществующую цель,
провалится в любой из двух версий. Спецификация `PROMPT_LIBRARY_SPEC.md` осталась русской
намеренно: это источник, из которого проект строился, а не руководство, которое читают сегодня.
