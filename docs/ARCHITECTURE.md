# Архитектура PromptDB

## 1. Модель процесса

Один процесс, один поток-акцептор + пул рабочих потоков (`ThreadingHTTPServer` из
stdlib). Никаких внешних сервисов: база — файл SQLite, файлы — локальный каталог.

```
Браузер (ES-модули, без сборщика)
   │ JSON API · HTTP Basic + session cookie · Range для видео/файлов
   ▼
backend/app/web      сервер, роутер, запрос/ответ, multipart, раздача static
backend/app/api      items · groups · tags · uploads · system · media_files
backend/app/queries  SQL: поиск, фильтры, сортировка, пагинация
backend/app/media    хранилище файлов, миниатюры, метаданные, загрузка, видео
backend/app/db.py    соединения, pragma, миграции, настройки
backend/app/auth.py  HTTP Basic, scrypt, session-токены
backend/app/config.py переменные окружения
   ▼
data/  (один volume)
   library.db · originals/<xx>/<id>.<ext> · thumbs/<xx>/<id>.webp
   previews/<xx>/<id>.jpg · uploads/ (временные файлы)
```

Зависимости направлены только внутрь: `api → queries|media → db|config`. Слой `api`
не знает ни о путях на диске, ни о разборе HTTP.

Обработчик любого эндпоинта имеет одну сигнатуру: `handler(app, request, params)`,
где `app` — агрегат (`config`, `db`, `auth`, `sessions`, `storage`, `uploads`,
`router`, `setting_int`, `is_authenticated`, `require_auth`), `request` — разобранный
запрос, `params` — path-параметры роутера. Это делает API-модули тонкими и
одинаковыми, а тесты гоняют боевой обработчик без сети.

## 2. Обработка запроса

1. `PromptDBHandler` читает запросный line, заголовки, тело (с жёстким лимитом
   `Content-Length` и проверкой обрезанного тела).
2. Общие заголовки безопасности (`CSP`, `nosniff`, `SAMEORIGIN`, `no-referrer`,
   `Cache-Control: no-store`) навешиваются на ответ centrally.
3. Middleware-цепочка: CSRF-проверка для мутаций (`X-Requested-With`, иначе `403`),
   аутентификация (Basic **или** cookie-сессия), затем `router.match(method, path)`.
4. Публичные пути — `/api/health` и `/api/session`; `POST /api/login` намеренно
   защищён Basic и лишь обменивает учётные данные на cookie-сессию.
5. Ошибки — исключения `app/errors.py`, сериализуемые в
   `{"error": {"code": ..., "message": ...}}`.

Коды: `400 bad_request`, `403 forbidden`, `401 unauthorized`, `404 not_found`,
`405 method_not_allowed`, `409 conflict`, `413 payload_too_large`,
`415 unsupported_media_type`, `422 validation_error`, `500 internal_error`.

## 3. База данных

SQLite в WAL, `foreign_keys = ON`, `busy_timeout = 30 s`, `synchronous = NORMAL`,
кэш 20 МБ. Соединение открывается на приложение; миграции — нумерованные `.sql`
из `backend/migrations` с таблицей `schema_migrations` (идемпотентно).

| Таблица | Назначение |
|---|---|
| `media_items` | материал: путь, тип, mime, размеры, длительность, промпт, negative, модель, seed, sampler, steps, cfg, `extra_parameters` (JSON), избранное, метки времени |
| `groups`, `tags` | сущности с уникальными именами `NOCASE` |
| `media_groups`, `media_tags` | связи M:N с `ON DELETE CASCADE` |
| `app_settings` | ключ-значение: размеры миниатюр и ленты, переопределяющие env |
| `auth_sessions` | токены cookie-сессий со сроком жизни |
| `media_search` | виртуальная FTS5-таблица (`content='media_items'`, `content_rowid='id'`) |
| `schema_migrations` | применённые миграции |

Индексы покрывают типовые сортировки (`created_at DESC`, `updated_at DESC`,
`title COLLATE NOCASE`), фильтры (`media_type`, `is_favorite`, `model_name COLLATE
NOCASE`, `prompt`) и связи (`group_id`, `tag_id`). Триггеры
`media_items_fts_ai/ad/au` держат FTS-индекс синхронным.

Поиск: запрос сначала пробует FTS5 (`MATCH` с корректным экранированием), при
отсутствии FTS5 или синтаксической ошибке — ветка `LIKE` с экранированием `%` и `_`
через `ESCAPE`. Поиск нечувствителен к регистру и работает для не-латиницы
(unicode61). `GET /api/health` сообщает, какой движок активен (`fts5` / `like`).

Метки времени хранятся в UTC с точностью до миллисекунд — иначе «Recently edited»
и кэш-ключ миниатюр (`?v=<updated_at>`) теряют порядок внутри одной секунды.

## 4. Файловое хранилище

Пути в базе хранятся **относительно** корня своего вида (`thumbs/2a/1042.webp`),
поэтому каталог данных можно переносить или восстанавливать целиком, а отдельные
виды можно вынести на другой диск. Каталог разбит на 256 подкаталогов по
`media_id & 0xFF` — иначе в одной папке лежат десятки тысяч файлов.

- `MediaStorage.allocate()` — путь для записи, `absolute()` — безопасное чтение
  (отбрасывает всё, что выходит за пределы корня вида, т.е. path traversal).
- Загрузка и создание элемента — два шага: файл попадает в `uploads/`, затем
  атомарно переносится в `originals/` вместе с генерацией миниатюры. Осиротевшие
  загрузки старше 6 часов удаляются при старте (`cleanup_uploads`).
- Миниатюры: Pillow, WEBP по умолчанию; если кодек недоступен, кодек выбирается из
  записываемых (`PNG` → `JPEG`), деградация прозрачна для клиента.
- Видео: `ffprobe` читает размеры и длительность, `ffmpeg` делает превью-кадр. Без
  этих бинарников превью-кадра нет, но лента дорисовывает первый кадр сама:
  `feed.js` подключает `muted <video>` с `#t=0.1`, а раздача поддерживает `Range`.
- `app/media/derive.py` пересобирает недостающие производные файлы (`previews`
  в CLI): помогает, когда Pillow или `ffmpeg` появились уже после загрузки файлов.
- Раздача файлов идёт из БД, а не из пути запроса: `/api/items/{id}/file|thumb|preview`.
  Поддержаны `HEAD` и `Range` (206) для потокового воспроизведения видео.

## 5. Аутентификация

`AUTH_ENABLED=true`: HTTP Basic (`PROMPTDB_USERNAME` + scrypt-хэш
`PROMPTDB_PASSWORD_HASH`) и вход в интерфейс через `POST /api/login`, который выдаёт
cookie `promptdb_session` (HttpOnly, SameSite=Strict, 30 дней, `Secure` при
`PROMPTDB_COOKIE_SECURE=true`). Cookie нужна потому, что `<img>` и `<video>` не
перешлют Basic-заголовок: без сессии миниатюры в ленте были бы неавторизованы.
Сравнение хэша — `hmac.compare_digest`.

При пустом `PROMPTDB_PASSWORD_HASH` генерируется одноразовый пароль и печатается в
лог — библиотека никогда не стартует «без пароля» по молчанию.

## 6. Фронтенд

Vanilla JS, ES-модули, без сборщика и без зависимостей; CSS один файл.

| Модуль | Ответственность |
|---|---|
| `api.js` | обёртка над fetch: заголовок CSRF, единая обработка ошибок |
| `bus.js`, `state.js`, `dom.js` | события, состояние фильтра/ленты, построение DOM |
| `router.js` | hash-роуты: `#/`, `#/favorites`, `#/groups[/{id}]`, `#/tags[/{id}]`, `#/items/{id}`, `#/settings` |
| `feed.js` | masonry-колонки, IntersectionObserver, бесконечная прокрутка, фильтры |
| `viewer.js` | модалка просмотра: копирование промпта, метаданные, правки, удаление, группы/теги |
| `upload.js` | dropzone, очередь файлов, предзаполнение из метаданных, публикация |
| `panels.js` | панели групп и тегов, обложки, merge тегов, настройки, карточка сервера |
| `theme.js`, `toast.js`, `modal.js`, `main.js` | темы, уведомления, модалки, маршрутизация и сборка |

Правила, обязательные из-за CSP (`style-src 'self'`, без `'unsafe-inline'`):
никаких атрибутов `style=""` в разметке — динамические размеры задаются через CSSOM;
данные выводятся только через `textContent`, поэтому пользовательский текст не может
стать HTML. Иконки — один SVG-спрайт в `index.html`.

Static-ассеты отдаются с `ETag` и `Cache-Control: no-cache` для CSS/JS (revalidate →
обновления применяются сразу) и `max-age=300` для изображений.

## 7. Деградация и отказы

| Условие | Поведение |
|---|---|
| SQLite без FTS5 | поиск через `LIKE`, `search_engine: "like"` в `/api/health` |
| Pillow не установлен | загрузка изображений работает, но миниатюра и размеры не создаются (`has_thumb: false`, лента показывает исходник) |
| Нет WEBP-кодека | миниатюры в PNG/JPEG |
| Нет `ffmpeg`/`ffprobe` | метаданные видео могут быть не прочитаны; вместо превью-кадра лента использует первый кадр, который рисует сам браузер, после установки `ffmpeg` — `python3 -m app previews` |
| Файл на диске потерян | 404 на раздачу, запись в лог; БД не «чинится» молча |
| Обрыв загрузки | файл остаётся в `uploads/` и удаляется по TTL или `DELETE /api/uploads/{id}` |

## 8. Тесты как часть архитектуры

`backend/tests/support.py` строит `PromptDBHandler.__new__` и подаёт ему сырые байты
запроса в `rfile`, забирая ответ из `wfile`. Порт не поднимается (в песочнице сокеты
недоступны), но проверяются разбор запроса, роутинг, middleware, аутентификация,
framing и keep-alive. Отдельные наборы: границы поиска и пагинации, лимиты загрузки и
`413`, полный сквозной проход, деплой-скрипты (реально исполняются), контракты
ассетов фронта.
