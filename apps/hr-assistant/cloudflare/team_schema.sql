CREATE TABLE IF NOT EXISTS team_form_links (
  form_key TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_form_pages (
  form_key TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  page_label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_onboarding_previews (
  hire_number TEXT PRIMARY KEY,
  starts_on TEXT NOT NULL,
  name TEXT NOT NULL,
  department TEXT NOT NULL,
  recipient TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_welfare_requests (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL REFERENCES demo_accounts(username),
  program TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('submitted', 'approved')),
  created_at INTEGER NOT NULL,
  approved_at INTEGER
);

CREATE INDEX IF NOT EXISTS team_welfare_owner ON team_welfare_requests(owner, created_at);
