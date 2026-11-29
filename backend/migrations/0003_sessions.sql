-- Server-side session tokens. Browsers never send the Authorization header for
-- <img>/<video> subresources, so a successful Basic login also issues a HttpOnly
-- session cookie that authorizes media requests. Tokens are stored hashed.

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash  TEXT PRIMARY KEY,
    username    TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires ON auth_sessions (expires_at);
