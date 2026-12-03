CREATE TABLE IF NOT EXISTS users (
    identifier TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('student', 'cashier', 'registrar')),
    name TEXT NOT NULL,
    password_salt BYTEA NOT NULL,
    password_digest BYTEA NOT NULL,
    pin_digest BYTEA,
    token_digest BYTEA,
    course TEXT,
    year_level TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP::TEXT
);

-- Apply registration metadata to databases created by the previous version.
ALTER TABLE users ADD COLUMN IF NOT EXISTS course TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS year_level TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TEXT;
ALTER TABLE users ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP::TEXT;

ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_password_revision BIGINT NOT NULL DEFAULT 0;
