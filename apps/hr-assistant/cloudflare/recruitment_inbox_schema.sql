CREATE TABLE IF NOT EXISTS team_recruitment_email_receipts (
  submission_id TEXT PRIMARY KEY REFERENCES team_job_submissions(id) ON DELETE CASCADE,
  folder TEXT NOT NULL,
  uid_validity INTEGER NOT NULL,
  uid INTEGER NOT NULL,
  UNIQUE (folder,uid_validity,uid)
);

CREATE TABLE IF NOT EXISTS team_recruitment_inbox_state (
  folder TEXT PRIMARY KEY,
  uid_validity INTEGER NOT NULL,
  last_uid INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS team_recruitment_inbox_run (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  lease TEXT NOT NULL,
  lease_until INTEGER NOT NULL,
  last_started INTEGER NOT NULL,
  last_finished INTEGER,
  last_scheduled_finished INTEGER,
  authenticated INTEGER NOT NULL DEFAULT 0,
  outcome TEXT,
  matched INTEGER NOT NULL DEFAULT 0,
  received INTEGER NOT NULL DEFAULT 0,
  duplicate INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0
);
