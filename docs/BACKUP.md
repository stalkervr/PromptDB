# Резервные копии и восстановление

Библиотека — это один каталог: `library.db` плюс файлы. `uploads/` резервировать
не нужно (это временные незавершённые загрузки), всё остальное — нужно.

## 1. Создание копии

```bash
make backup
# эквивалент:
./scripts/backup.sh --data ./data --out ./backups --keep 14
```

Что делает `scripts/backup.sh`:

1. Снимает базу через **SQLite online backup API** — сервер может продолжать
   работать, снимок всё равно транзакционно целостный. Останавливать приложение не
   требуется (но и не должно быть двух писателей на файле).
2. Проверяет снимок `PRAGMA integrity_check`; при любой проблеме копия не создаётся.
3. Пишет `manifest.json`: счётчики по таблицам и сохранённые настройки — чтобы
   архив можно было опознать и сверить после восстановления.
4. Архивирует `originals/`, `thumbs/`, `previews/`, затем добавляет в тот же tar
   `library.db` и `manifest.json`, сжимает gzip.
5. Кладёт в `PROMPTDB_BACKUP_DIR` (по умолчанию `./backups`) файл
   `promptdb-<UTC>.tar.gz` и обновляет симлинк `latest.tar.gz`.
6. Удаляет старые архивы, оставляя `PROMPTDB_BACKUP_KEEP` (по умолчанию 14, `0` —
   не удалять ничего).

Автономный запуск (без переменных окружения):

```bash
PROMPTDB_DATA_DIR=/srv/promptdb/data PROMPTDB_BACKUP_DIR=/mnt/backup ./scripts/backup.sh
```

### Раз в сутки, cron

```cron
15 3 * * * cd /srv/promptdb && PROMPTDB_DATA_DIR=./data PROMPTDB_BACKUP_DIR=/mnt/backup PROMPTDB_BACKUP_KEEP=30 ./scripts/backup.sh >> /var/log/promptdb-backup.log 2>&1
```

Копии имеют смысл, только если они уезжают на другой носитель: синхронизируйте
`backups/` (`restic`, `rclone`, `rsync`) — файлы самодостаточны и не зависят от хоста.

## 2. Что внутри архива

```bash
./scripts/restore.sh --from backups/latest.tar.gz --list
```

```
./
./previews/…
./thumbs/…
./originals/…
./library.db
./manifest.json
```

`manifest.json` выглядит так:

```json
{"label": "20261129-031500Z", "created_utc": "20261129-031500Z",
 "tables": {"media_items": 1284, "groups": 12, "tags": 340,
            "media_groups": 900, "media_tags": 2100, "app_settings": 2},
 "settings": {"thumbnail_max_edge": "640", "items_per_page": "80"}}
```

## 3. Восстановление

```bash
# 1) посмотреть, что в архиве, ничего не записывая
./scripts/restore.sh --from backups/promptdb-20261129-031500Z.tar.gz --dry-run

# 2) остановить приложение
docker compose down                    # или systemctl stop promptdb

# 3) восстановить
make restore
# эквивалент:
./scripts/restore.sh --from backups/latest.tar.gz --data ./data --force
```

Поведение `scripts/restore.sh`:

- Отказывается писать в непустой каталог без `--force`; с `--force` текущий
  каталог переименовывается в `<data>.before-restore.<UTC>` — то есть живая
  библиотека не уничтожается, а остаётся рядом.
- Требует наличия `./library.db` в архиве: архив от другой программы отклоняется.
- Печатит `manifest.json` до записи, чтобы можно было сверить счётчики.
- Удаляет `library.db-wal`/`library.db-shm` после распаковки — старая пара WAL
  иначе «перетянет» восстановленную базу.
- После распаковки проверяет `PRAGMA integrity_check` и печатает
  `items=… groups=… tags=…`.

Затем:

```bash
docker compose up -d
docker compose exec promptdb stats      # счётчики должны совпасть с manifest.json
```

Открыть интерфейс, проверить ленту и поиск, сделать свежую копию.

## 4. Сценарии отказа

| Что случилось | Что делать |
|---|---|
| Файл на диске потерян, база цела | карточка элемента отдаёт `404` на файл/миниатюру, элемент из ленты не пропадает; восстановите конкретный файл из архива или удалите элемент |
| `library.db` повреждён | `restore.sh` целиком: база и файлы из одного архива согласованы по определению |
| Нужен один материал из старой копии | распакуйте архив во временный каталог (`--data /tmp/check`) и заберите файл; либо поднимите копию на другом порту: `PROMPTDB_DATA_DIR=/tmp/check PROMPTDB_PORT=8766 python3 -m app serve` |
| Перенос на другой хост | `docker compose down`, распакуйте архив в каталог данных нового хоста, `make perms`, `docker compose up -d` |
| Копия «не читается» | `./scripts/restore.sh --from <файл> --list` — если tar/gzip повреждён, возьмите более старый архив; симлинк `latest.tar.gz` указывает на последний успешный |

## 5. Проверка копий

Резервная копия, которую не проверяли, не является резервной копией. Раз в месяц:

```bash
make restore-check
# эквивалент:
dir=$(mktemp -d /tmp/promptdb-restore-check.XXXXXX)
./scripts/restore.sh --from backups/latest.tar.gz --data $dir
cd backend && PROMPTDB_DATA_DIR=$dir python3 -m app stats
```

`make restore-check` распаковывает архив во временный каталог и печатает счётчики,
не трогая живую библиотеку. Если `items`, `groups`, `tags` совпадают с
`manifest.json` из архива — копия рабочая; каталог проверки можно удалить.
