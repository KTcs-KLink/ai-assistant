CREATE TABLE IF NOT EXISTS team_mail_items (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL REFERENCES demo_accounts(username),
  department TEXT NOT NULL,
  sender TEXT NOT NULL,
  recipient TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  directory_revision TEXT NOT NULL,
  digest TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('awaiting_approval','sending','sent','failed','uncertain','cancelled')),
  revision INTEGER NOT NULL DEFAULT 1,
  approved_by TEXT REFERENCES demo_accounts(username),
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL,
  message_id TEXT
);

CREATE INDEX IF NOT EXISTS team_mail_owner ON team_mail_items(owner,created DESC);
CREATE INDEX IF NOT EXISTS team_mail_status ON team_mail_items(status,created DESC);
