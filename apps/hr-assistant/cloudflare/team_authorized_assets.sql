CREATE TABLE IF NOT EXISTS team_authorized_sources (
  sha256 TEXT PRIMARY KEY REFERENCES hr_source_files(sha256),
  reuse_reference TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_authorized_forms (
  form_key TEXT PRIMARY KEY REFERENCES hr_original_forms(form_key),
  sha256 TEXT NOT NULL,
  title TEXT NOT NULL,
  publisher_url TEXT NOT NULL,
  reuse_reference TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_form_catalog_refs (
  form_key TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  publisher_url TEXT NOT NULL
);
