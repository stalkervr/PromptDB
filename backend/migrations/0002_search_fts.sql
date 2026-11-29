-- Full text search over prompt related fields. Applied only when SQLite was
-- built with the fts5 module; otherwise search falls back to LIKE queries.

CREATE VIRTUAL TABLE media_search USING fts5(
    title,
    prompt,
    negative_prompt,
    description,
    model_name,
    content = media_items,
    content_rowid = id,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER media_items_fts_ai AFTER INSERT ON media_items BEGIN
    INSERT INTO media_search (rowid, title, prompt, negative_prompt, description, model_name)
    VALUES (new.id, new.title, new.prompt, new.negative_prompt, new.description, new.model_name);
END;

CREATE TRIGGER media_items_fts_ad AFTER DELETE ON media_items BEGIN
    INSERT INTO media_search (media_search, rowid, title, prompt, negative_prompt, description, model_name)
    VALUES ('delete', old.id, old.title, old.prompt, old.negative_prompt, old.description, old.model_name);
END;

CREATE TRIGGER media_items_fts_au AFTER UPDATE OF
    title, prompt, negative_prompt, description, model_name ON media_items BEGIN
    INSERT INTO media_search (media_search, rowid, title, prompt, negative_prompt, description, model_name)
    VALUES ('delete', old.id, old.title, old.prompt, old.negative_prompt, old.description, old.model_name);
    INSERT INTO media_search (rowid, title, prompt, negative_prompt, description, model_name)
    VALUES (new.id, new.title, new.prompt, new.negative_prompt, new.description, new.model_name);
END;
