-- First-run setup. The instance used to be configured by the environment, which
-- meant generating a password hash before the app would run at all. The first
-- window asks for the same things in the browser instead, so they have to live in
-- the library itself: the one user in "users", the rest of the instance settings
-- in "app_config" (preferences that already live in app_settings stay there).

CREATE TABLE app_config (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Single-user library (spec §13): exactly one row, written by the setup window
-- or seeded from PROMPTDB_USERNAME + PROMPTDB_PASSWORD_HASH for automation.
CREATE TABLE users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
