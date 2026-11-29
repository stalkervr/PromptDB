-- Core data model (spec §12)

CREATE TABLE media_items (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    title             TEXT    NOT NULL DEFAULT '',
    description       TEXT    NOT NULL DEFAULT '',
    file_path         TEXT    NOT NULL,
    file_name         TEXT    NOT NULL DEFAULT '',
    thumb_path        TEXT,
    preview_path      TEXT,
    media_type        TEXT    NOT NULL CHECK (media_type IN ('image', 'video')),
    mime_type         TEXT    NOT NULL,
    file_size         INTEGER NOT NULL DEFAULT 0,
    width             INTEGER,
    height            INTEGER,
    duration          REAL,
    prompt            TEXT    NOT NULL DEFAULT '',
    negative_prompt   TEXT    NOT NULL DEFAULT '',
    model_name        TEXT    NOT NULL DEFAULT '',
    seed              TEXT,
    sampler           TEXT,
    steps             INTEGER,
    cfg_scale         REAL,
    extra_parameters  TEXT,
    is_favorite       INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1)),
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

CREATE TABLE groups (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL COLLATE NOCASE UNIQUE,
    description    TEXT NOT NULL DEFAULT '',
    cover_media_id INTEGER REFERENCES media_items(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at TEXT NOT NULL
);

-- Many-to-many links (spec §6.2): removing a group/tag never removes media.
CREATE TABLE media_groups (
    media_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES groups(id)     ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (media_id, group_id)
);

CREATE TABLE media_tags (
    media_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id)        ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (media_id, tag_id)
);

CREATE TABLE app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Indexes for feed ordering, filters and lookups (spec §16)
CREATE INDEX idx_media_created   ON media_items (created_at DESC, id DESC);
CREATE INDEX idx_media_updated   ON media_items (updated_at DESC, id DESC);
CREATE INDEX idx_media_title     ON media_items (title COLLATE NOCASE, id);
CREATE INDEX idx_media_type      ON media_items (media_type);
CREATE INDEX idx_media_favorite  ON media_items (is_favorite, created_at DESC);
CREATE INDEX idx_media_model     ON media_items (model_name COLLATE NOCASE);
CREATE INDEX idx_media_has_prompt ON media_items (prompt);
CREATE INDEX idx_groups_created  ON groups (created_at, id);
CREATE INDEX idx_tags_created    ON tags (created_at, id);
CREATE INDEX idx_media_groups_group ON media_groups (group_id, media_id);
CREATE INDEX idx_media_tags_tag     ON media_tags (tag_id, media_id);

INSERT INTO app_settings (key, value, updated_at) VALUES
    ('thumbnail_max_edge', '480', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    ('items_per_page', '60', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));
