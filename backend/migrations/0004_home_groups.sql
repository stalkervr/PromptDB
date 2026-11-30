-- Home page curation: the feed shows only the groups the user ticks in Settings.
-- A group carries the flag itself, so a new material in a shown group appears on
-- the home page without touching the settings again.

ALTER TABLE groups ADD COLUMN show_on_home INTEGER NOT NULL DEFAULT 0;

-- Every library starts with these three groups, and they are on the home page
-- from the first run. INSERT OR IGNORE keeps a user's group of the same name;
-- the UPDATE below brings such a pre-existing group into the home page too.
INSERT OR IGNORE INTO groups (name, description, created_at, updated_at, show_on_home)
VALUES
    ('Persons',     '', strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), 1),
    ('Environment', '', strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), 1),
    ('Style',       '', strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'), 1);

UPDATE groups
   SET show_on_home = 1,
       updated_at   = strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
 WHERE name IN ('Persons', 'Environment', 'Style');
