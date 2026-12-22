# Status

The harness (`docs/PLAN_HARNESS.md`) is built on top of the pilot's records and screens. Durable state (`docs/PLAN_DURABLE.md`) is built: Phases 1 to 5 are done, and Phase 6's live trial is done apart from one check: a signed-off claim was paid 12 to 15 seconds after the sign-off, not within five. The service has been made faster since, and needs checking on a new held claim. The agent's instructions are in `backend/instructions/`, written from the policy wording and the claims manual.

## Built

- `backend/`: FastAPI with SQLAlchemy Core, on the Supabase database in `DATABASE_URL` (schema `undercover`, at most 4 connections) when it is set, and otherwise on SQLite (`undercover.db`, or the file in `UNDERCOVER_DB`). Seeded from `data/` without `data/evals/`. The claims queue with each claim's policy, plan, customer and history, and the claim lifecycle: start, decide, pay, sign off and fail, with steps on each claim. The policy wording and the claims manual by section, the agent's instructions, and runs with a cap, a to-do list and a check for missed claims before a run finishes. Payouts over $1,000 wait for a handler's sign-off, which records who and when; the payment records when it was made. A repeat of a recorded decision or payment returns the claim, and a different decision is refused. UnderCover's payout rules (`backend/payout.py`) work out the payout on an approved claim, with the approval limit from `data/company.json`.
- `agent/`: the claim agent, a LangGraph graph in `agent/main.py` (`run(claim_id, thread_id)`), with the nodes `agent`, `tools`, `outcome`, `signoff` and `pay`. It reads the claim, looks up sections of the wording and the manual, works out the payout with the payout rules and records its decision, through the backend's API. The `pay` node pays an approval; a payout over $1,000 first waits at `signoff` with `interrupt()` until a handler signs off. Progress is saved after every step by the checkpointer in `agent/checkpoint.py`: Postgres in Supabase when `DATABASE_URL` is set, otherwise memory. Every tool call and section read is recorded as a step on the claim, refusals go back to the model, model errors and timeouts are retried, and a claim stops after 30 model calls. Each claim is traced in Langfuse, in a session named after its thread, when the Langfuse keys are set. The default model is `deepseek/deepseek-v4.1-flash` with low reasoning effort, or `MODEL_NAME` if set.
- `agent/queue_agent.py`: the queue agent. One run works the waiting claims in the order it chooses, keeps a to-do list on the run, hands each claim to a claim agent on a thread of its own through `work_claim`, which carries a stopped claim on from its thread with `carry_on`, and finishes with a summary. A claim that fails goes back in the queue, and a second failure leaves it for a handler; a failure never stops the run.
- `agent/service.py`: the agent's service on `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`. The backend calls it after each sign-off and it carries the claim on in the background, so the claim is paid within seconds. If it isn't running, the sign-off stands and the next `uv run -m agent` picks the claim up.
- `dashboard/`: three pages in the brand's look. The queue, with a card for each status and its count, the current run's claims with their decision, payout and status, each claim's status and the current run's to-do list and summary, refreshed every two seconds. Each claim in full, with the decision and its reasons, the sections the agent read, its steps as they happen and a sign-off button for a payout over $1,000, then who signed off and when, and when the claim was paid. The agent's instructions, read only.
- `e2e/`: Playwright tests on their own seeded database (`e2e/test.db`), on ports 8001 and 5174, with a stand-in for the agent's service on 8003, so they never touch the dev database or the dev agent.

## Commands

- `npm run seed`: rebuild the Supabase database from `data/` (reseed), with `.env`. `uv run -m backend.seed` reseeds SQLite. The backend seeds itself on first start.
- `uv run -m agent`: first carry on any claim that was stopped or signed off while the agent was away, then work every waiting claim, or finish a queue run that was stopped.
- `uv run -m agent --cap 5`: a trial run capped at five claims; the rest stay waiting.
- `uv run -m agent CLM-1001`: work one named claim. `uv run -m agent CLM-1001 CLM-1008 CLM-1010` works several named claims in one run, with a to-do item for each from the start.
- `npm run dev`: start the backend (8000), the agent's service (8002) and the dashboard, with `.env` (it needs `.env` at the repo root).
- `npm run check`: run every check.

The agent needs `OPENROUTER_API_KEY` in `.env`, and traces to Langfuse with `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`. For a live trial, reseed first and cap the run at five claims.

## Known issues

- The queue agent's summaries and to-do lists are not always exact. In the first live trial it miscounted a decline as a referral; in the durable trial (2026-12-22) it marked CLM-1023 as left for a handler and "not in queue", though the claim had been carried on and referred. The decisions on the claims themselves were recorded correctly.
- A claim killed with `kill -9` loses the part of its Langfuse trace from before the kill, as the process can't flush it. The work itself carries on from the saved thread.
- Each round trip to Supabase takes about 180 ms from here and a new connection about 2.8 s, so a page of the dashboard takes about a second to load, and a payment after a sign-off took 12 to 15 seconds in the trial.
