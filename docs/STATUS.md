# Status

The harness build (`docs/PLAN_HARNESS.md`) is in progress.

## Built

- `backend/`: FastAPI on SQLite (`undercover.db`, or the file in `UNDERCOVER_DB`), seeded from `data/` without `data/evals/`. The claims queue with each claim's policy, plan, customer and history, and the claim lifecycle: start, decide, pay, sign off and fail, with steps on each claim. The policy wording and the claims manual by section, the agent's instructions, and runs with a cap, a to-do list and a check for missed claims before a run finishes. Payouts over $1,000 wait for a handler's sign-off, and no claim is decided or paid twice.
- `agent/`: the claim agent, `run(claim_id, thread_id)` in `agent/main.py`, which works one claim from a clean start: it reads the claim, looks up sections of the wording and the manual, decides and pays, through the backend's API. Every tool call and section read is recorded as a step on the claim. Model errors and timeouts are retried. The default model is `deepseek/deepseek-v4.1-flash` with low reasoning effort, or `MODEL_NAME` if set.
- `dashboard/`: the skeleton's one page.

## Commands

- `uv run -m backend.seed`: rebuild the database from `data/` (reseed). The backend seeds itself on first start.
- `npm run dev`: start the backend and the dashboard.
- `npm run check`: run every check.
