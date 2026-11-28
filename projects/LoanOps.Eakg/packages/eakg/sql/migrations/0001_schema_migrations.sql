-- M1a: schema migration version bookkeeping (idempotent).
CREATE TABLE IF NOT EXISTS eakg_schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
