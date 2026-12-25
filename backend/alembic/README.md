# `backend/alembic/` — SQLite Schema Migrations

Alembic migration environment managing versioned schema updates for `data/quantpulse.db`.

## Files
- `env.py` — Alembic runtime configuration bound to QuantPulse SQLAlchemy metadata.
- `script.py.mako` — Revision template.
- `versions/` — Applied schema migration scripts.
- `README` — Default Alembic scaffold note.
