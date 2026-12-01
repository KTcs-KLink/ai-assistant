PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS demo_accounts (
  username TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('employee', 'hr_staff')),
  password_digest TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS demo_sessions (
  token_digest TEXT PRIMARY KEY,
  username TEXT NOT NULL REFERENCES demo_accounts(username) ON DELETE CASCADE,
  expiry INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS demo_sessions_expiry ON demo_sessions(expiry);

CREATE TABLE IF NOT EXISTS demo_login_attempts (
  rate_key TEXT PRIMARY KEY,
  attempts INTEGER NOT NULL,
  expiry INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS hr_source_files (
  sha256 TEXT PRIMARY KEY,
  bytes INTEGER NOT NULL,
  media_type TEXT NOT NULL,
  asset_path TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS hr_sources (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  section TEXT NOT NULL,
  version TEXT NOT NULL,
  body TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  source_file_sha256 TEXT NOT NULL REFERENCES hr_source_files(sha256),
  original_text_verified INTEGER NOT NULL CHECK (original_text_verified IN (0, 1))
);

CREATE VIRTUAL TABLE IF NOT EXISTS hr_source_search USING fts5(
  id UNINDEXED,
  heading,
  body,
  tokenize = 'trigram'
);

CREATE TABLE IF NOT EXISTS hr_original_forms (
  form_key TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  bytes INTEGER NOT NULL,
  media_type TEXT NOT NULL,
  asset_path TEXT NOT NULL UNIQUE
);
