# `backend/app/core/` — Configuration, Security & Core Utilities

Shared runtime infrastructure kept decoupled from trading math.

## Modules
- `config.py` — Loads `config.yaml` and validates hard V1 locks (`execution_mode == "PAPER_ONLY"`, DuckDB memory caps, storage caps).
- `credentials.py` — Safe credential presence checks without logging or printing secrets (`AGENT-006`).
- `exceptions.py` — Typed domain exception hierarchy (`PaperOnlyGuardError`, `RiskCircuitBreakerError`, etc.).
- `launcher_helper.py` — Local startup helper utilities for `start_quantpulse.bat` / `start_quantpulse.sh`.
- `lockfile.py` — Single-instance lockfile (`data/quantpulse.lock`) preventing concurrent DB writers.
- `logging_setup.py` — Structured logging with `redact_secrets()` scrubbing tokens/keys.
- `rate_limiter.py` — Async token-bucket rate limiter protecting external API calls.
- `security.py` — Localhost-only CSRF session bootstrap token and security-header middleware helpers.
- `time_utils.py` — IST/UTC conversion, NSE trading-day helpers, and `build_trigger_date_meta()` next-session entry planning labels.
