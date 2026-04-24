# Copilot Instructions

## Build, test, and lint commands

### Python backend

- Install/sync dependencies: `uv pip sync uv.lock`
- Install the package for local CLI use: `pip install -e .`
- Run the full Python test suite: `pytest -q`

### Dashboard (`ui/`)

## Key conventions

- Follow `AGENTS.md` for non-trivial work. The repository expects the compound-engineering workflow:
  1. read the relevant `.agents` rules and learnings
  2. write/update a plan under `.agents/plans/`
  3. implement in small, testable increments
  4. capture durable learnings afterward
- Keep changes surgical and aligned with the existing layout. Prefer updating existing modules over introducing new top-level structure.
- For Python changes, run the narrowest relevant `pytest` target from the repository root. For UI changes, use the commands inside `ui/`.
- User-authenticated inference requests do not directly trust arbitrary workspaces. The gateway resolves them into the user’s provisioned workspace tree and namespaces sessions as `user_id::workspace_id::session_label`.
- Account inventory is expected to come from the database/vault-backed pool. Provider CLI auth files are runtime materialization targets, not a separate source of durable account records.
- Preserve honest observability contracts. When usage or quota values are unknown, the codebase prefers returning `null`/unknown instead of inventing defaults for the dashboard.
