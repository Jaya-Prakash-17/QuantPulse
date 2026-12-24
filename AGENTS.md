# QuantPulse — Canonical AI Coding Agent Instructions (v2.0)

> **Single Source of Truth (Shared Repository):** This repository (`d:\QuantPulse\QuantPluse`) is actively shared between **Antigravity** and **Claude Code** (and compatible coding agents such as Codex, Cursor, and Windsurf). This file is the single canonical policy for all agents and subagents. Keep this file concise and high-signal; detailed schemas, strategy math, and phase gates live in [`docs/INDEX.md`](./docs/INDEX.md) and [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md).

## 0. Shared-Repo Session Handoff (Antigravity ↔ Claude Code)
- **Session Start:** Read [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md) and [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) before designing or editing code so Antigravity and Claude Code stay synchronized across turns.
- **Unresolved Decisions:** Check [`docs/OPEN_DECISIONS.md`](./docs/OPEN_DECISIONS.md) (`DEC-01`–`DEC-08`) before starting gated phases (`2`, `3`, `4`, `5`, `10`, or `V2/V3`). Never silently override an owner decision.

## 1. Non-Negotiable Laptop Safety & Permission Rules (`AGENT-001` to `AGENT-006`)
- **`AGENT-001` (Project-Root Sandbox):** MUST resolve the actual repository root before editing and reject any path traversal or symlink escape outside that root. MUST NOT modify OS files, Windows Registry, system Python, global PATH, or unrelated user directories.
- **`AGENT-002` (Explicit Install Permission Gate):** MUST NOT run `pip install`, `npm install`, `winget`, or download binaries without first printing exact package names, pinned versions, and estimated disk size (MB) and receiving explicit user `Y/n` confirmation. All installs MUST stay local (`./.venv` or `./frontend/node_modules`).
- **`AGENT-003` (Read-Only Discovery Auto-Allowed):** MAY run safe, local, read-only inspection commands (`ls`, `git status`, `git diff`, reading repo files, running local `pytest` on existing tests) without interrupting the user for permission.
- **`AGENT-004` (No Heavy Daemons):** MUST NOT introduce Docker Desktop, WSL2 containers, PostgreSQL, Redis, Elasticsearch, or Electron.
- **`AGENT-005` (V1 Paper-Only Hard Lock):** MUST keep `EXECUTION_MODE=PAPER_ONLY` enforced in V1. MUST NOT call live broker order endpoints, place real-money orders, or prompt the user to enable live execution during V1 build phases.
- **`AGENT-006` (Secrets Hygiene):** MUST NOT read `.env`, OS credential stores, or private keys, and MUST NOT print tokens or personal account data to logs or summaries.

## 2. Engineering, SOLID, Context & Changelog Rules (`AGENT-007` to `AGENT-016`)
- **`AGENT-007` (Minimal Context Loading):** Load ONLY `AGENTS.md`, `docs/MEMORY_CONTEXT.md`, `docs/SESSION_STATE.md`, `docs/INDEX.md`, and the 1–2 volume files specified for the current phase. Use targeted search and line-range reads rather than dumping the whole repo.
- **`AGENT-008` (Inspect Before Writing):** Inspect existing directory layout and interfaces before creating files; do not duplicate existing modules.
- **`AGENT-009` (Small Diffs & Test-First Gates):** Run the narrowest relevant `pytest` / typecheck / build suite first, then the full phase gate. MUST NOT weaken or delete tests to force a green gate.
- **`AGENT-010` (Honest Reporting):** NEVER claim a phase, test, or benchmark passed unless the exact command was executed after the final edit and its exit code and output were observed. Report changed files, decisions, test results, and blockers concisely without pasting full file contents.
- **`AGENT-011` (Session State Log):** Append a 3–5 line entry to [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) at the end of each phase or handoff session (date, agent `[Antigravity]` / `[Claude Code]`, completed work, exact test commands run & outcome, open blockers) so the next session resumes cleanly.
- **`AGENT-012` (Closed-Bar & Determinism Discipline):** Multi-timeframe logic MUST use actual bar close timestamps (`bar_close_time <= t`) and tag live forming bars `PROVISIONAL` (`volume=NULL`, `oi=NULL`; never synthesize volume/OI from LTP ticks). Volatile numbers (STT, API limits, regulations) MUST reference [`docs/SOURCE_REGISTER.md`](./docs/SOURCE_REGISTER.md) rather than being hardcoded across prompts.
- **`AGENT-013` (Mandatory SOLID Architecture & Code Quality):** Every implementation, bug fix, and refactor MUST follow SOLID principles:
  - *Single Responsibility:* Keep modules, classes, and functions focused on one cohesive concern (e.g., separate feed transport, candle aggregation, indicators, strategy evaluation, risk state, storage, and HTTP routes).
  - *Open/Closed:* Extend via protocols/abstract interfaces, strategy registries, and effective-dated YAML configs (`config/cost_schedules.yaml`) rather than patching core engines with ad-hoc conditionals.
  - *Liskov Substitution:* All concrete adapters (`GrowwBrokerAdapter`, `MockBrokerAdapter`, future V2 brokers) and strategies MUST honor their base contracts cleanly (V1 order calls raise documented `PaperOnlyGuardError`).
  - *Interface Segregation:* Keep repository, broker, and service interfaces small and consumer-specific.
  - *Dependency Inversion:* Domain services depend on abstractions and injected dependencies—NEVER import `growwapi` outside `backend/app/brokers/groww_adapter.py` or hardcode I/O inside pure strategy/risk/backtest logic.
- **`AGENT-014` (Mandatory Changelog & Documentation Updates):** No task is complete until changelogs and docs are synchronized:
  - **Root Changelog ([`CHANGELOG.md`](./CHANGELOG.md)):** Every completed task, fix, or phase MUST add an entry under `[Unreleased]` tagging the active agent (`[Antigravity]` or `[Claude Code]`), summary of changes, modified paths, SOLID/architectural notes, and verified checks.
  - **Docs & Spec Changelog ([`docs/`](./docs/), [`docs/CHANGELOG.md`](./docs/CHANGELOG.md), [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md)):** Whenever changes affect architecture, schemas, APIs, config, strategy rules, risk math, or project state, update the relevant `docs/` volume(s), record the revision in `docs/CHANGELOG.md`, and update `docs/MEMORY_CONTEXT.md` if core architecture, scope, or open decisions change.
- **`AGENT-015` (Mandatory Subagent & Worker Prompting):** Whenever delegating work to any subagent, swarm worker, or parallel task agent (in Antigravity or Claude Code), the prompt MUST explicitly instruct the agent to:
  1. Complete the task in a **SOLID** way adhering to existing abstractions (`AGENT-013`),
  2. Update [`CHANGELOG.md`](./CHANGELOG.md) (and `docs/` + [`docs/CHANGELOG.md`](./docs/CHANGELOG.md) when contracts, specs, or architecture change — or return exact entries to the parent coordinator if working read-only/isolated),
  3. Update [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) at phase/session boundaries (`AGENT-011`), and
  4. Verify changes with targeted tests and report only directly observed results (`AGENT-010`).
- **`AGENT-016` (Main-Branch Push & Changelog Revert Policy):** When asked to commit and push changes, push directly to `main` (`git push origin main`) without force-pushing, and ALWAYS include a concise **Revert / Rollback** step inside the corresponding [`CHANGELOG.md`](./CHANGELOG.md) entry (naming the base commit and exact `git revert` command) so any change can be safely reversed later.
