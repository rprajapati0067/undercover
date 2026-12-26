# Status

The harness (`docs/PLAN_HARNESS.md`) and durable state (`docs/PLAN_DURABLE.md`) are built. The swarm (`docs/PLAN_SWARM.md`) is built: a dispatcher works the queue with up to 25 claim agents at once, started from the dashboard, and evaluations score the agent on copies of labelled claims on a scoreboard. Phases 1 to 5 are done. Phase 6's live runs were done at 3 and 5 claim agents at once. The N=25 runs are on hold because OpenRouter limits this account to 20 requests a minute. The Langfuse tag check waits for a new dispatch, because the fix that gives each claim its own trace came after the last one.

## In progress: the improver and sign-in (`docs/PLAN_IMPROVE.md`)

- Phase 1 is built: handlers sign in with Supabase Auth (`backend/auth.py`, `dashboard/src/SignIn.tsx`). Starting a dispatch or an evaluation needs a signed-in handler, and a sign-off needs one who can approve over the limit (only Dana Whitfield). The sign-off records the signed-in handler. The end-to-end tests sign in through a stand-in for Supabase Auth (`e2e/auth-standin.mjs`). 
- Phase 2 is built: the claim agent's configuration in versions (`backend/configuration.py`), seeded as version 1 with recipe 1 and the first settings (`data/improvement.json`, `data/models.json`). Each run records its version, and the claim agent builds its prompt and model from it. The approval limit is a setting, stored on each decision. The Configuration page replaces Instructions, and a Settings page changes the settings (senior handlers only) and the appearance.
- Phase 3 is built: the judge (`backend/judge.py`, Jev through OpenRouter's Decisions endpoint) grades each claim of an evaluation in parallel as it finishes (`backend/grading.py`), with the handlers' reasons and references now seeded. The scoreboard shows the average grade, and an evaluation's page each claim's grade with its two checks. The end-to-end tests use a stand-in for the judge in `e2e/outside-standin.mjs`, beside the one for Supabase Auth.
- Phase 4 is built: the improver (`agent/improver.py`, with its client `agent/improver_api.py`) works a round at a time through the agent's service (`POST /api/rounds` and `POST /api/rounds/{id}/review`), pausing for a senior handler on each proposal. The backend (`backend/improvement.py`) keeps the rounds, the improver's view, each version's held-out scores, the spending limit checked before each claim, and the verdict by our rule (`backend/rule.py`). The Configuration page shows each version's held-out scores.
- Phase 5 is built: the Improvement page (`#/improvement`) starts and stops rounds after a confirmation, shows the current round's stage as it happens and what it has spent, and lets a senior handler approve a proposal, or reject it with a reason for the improver. It lists the rounds with held-out scores before and after, the verdict and the cost, charts each version's held-out accuracy and grade, and shows the recipe's versions. A handler who can't review sees why.
- The live check of the sign-in waits for `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` and `HANDLER_PASSWORD` in `.env`.

## Built

- `backend/`: FastAPI with SQLAlchemy Core, on the Supabase database in `DATABASE_URL` (schema `undercover`, through the transaction pooler on port 6543, with no prepared statements and at most 8 connections) when it is set, and otherwise on SQLite (`undercover.db`, or the file in `UNDERCOVER_DB`).
  - Seeding: from `data/`. `backend/seed.py` is the only code that reads `data/evals/`. It loads the evaluation and held-out claims and our handlers' answers into `held_out_claims` and `answers`, which the agent can't reach.
  - The queue: each claim's policy, plan, customer and history, in the order the claims came in.
  - The claim lifecycle: start, decide, pay, sign off and fail, with steps on each claim.
  - The documents: the policy wording and the claims manual by section, and the claim agent's instructions.
  - Runs: a dispatch works the queue, and an evaluation works copies of a set's claims (`CLM-1003-E4`, with `copy_of` and `evaluation_id`), which are never paid or signed off. Only one run is running at a time, and a run left running by a crash is stopped when the agent's service starts.
  - Usage: each model call's tokens and cost, and each claim's working time, recorded in `usage` with its run.
  - Scores: `backend/scores.py` scores an evaluation with the labs' measures, in `/api/evaluations`.
  - Starting runs: the backend starts dispatches and evaluations on the agent's service, answering 409 if one is running and 503 if the service is down.
  - Sign-off: payouts over $1,000 wait for a handler's sign-off, which records who and when; the payment records when it was made.
  - Repeats: a repeat of a recorded decision or payment returns the claim, and a different decision is refused.
  - Payouts: UnderCover's payout rules (`backend/payout.py`) work out the payout on an approved claim, with the approval limit from `data/company.json`.
- `agent/main.py`: the claim agent, a LangGraph graph with the nodes `agent`, `tools`, `outcome`, `signoff` and `pay`.
  - It reads the claim, looks up sections of the wording and the manual, works out the payout with the payout rules and records its decision, through the backend's API.
  - Paying: `pay` pays an approval. A payout over $1,000 first waits at `signoff` with `interrupt()` until a handler signs off.
  - Retries and limits: refusals go back to the model, model errors and timeouts are retried, and a claim stops after 30 model calls.
  - `work_claim`: carries on a claim stopped partway from its saved thread, or starts it on a new one. A failure sends the claim back to the queue; a second failure leaves it for a handler.
  - Tracing: each claim is its own trace in Langfuse when the keys are set, in a session named after its thread and tagged `run-<id>`.
  - The model: `openai/gpt-6-luna` with low reasoning effort by default, or `MODEL_NAME` if set, with none.
- `agent/dispatcher.py`: the dispatcher, a LangGraph graph with no model. It lists the run's claims (those in progress first, then the waiting ones in order) and fans them out with `Send`, N at once.
  - A rate limit or timeout is retried 4 times, 15 seconds apart. A claim that still can't finish stays in progress for the next dispatch.
  - It then finishes the run.
- `agent/checkpoint.py`: LangGraph's Postgres checkpointer in Supabase, on a pool shared by the claim agents, so progress is saved after every step. Without `DATABASE_URL`, progress is kept in memory.
- `agent/service.py`: the agent's service on `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`.
  - It starts dispatches and evaluations in the background, one at a time.
  - It carries a claim on after a sign-off.
  - On start, it stops any run a crash left running.
- `dashboard/`: four pages in the brand's look, refreshed every two seconds.
  - The queue: a card for each status with its count, and the Current dispatch panel. The panel starts a dispatch with N claim agents and shows its status (a running run pulses in green), its model cost, run time and working time, and each claim's decision, payout, status, cost and time.
  - The scoreboard: it starts an evaluation and lists every evaluation with its measures. Each one opens to its claims, with our handler's decision beside the agent's and the misses marked.
  - A claim page: each claim in full, with the decision and its reasons, the sections the agent read, its steps as they happen and a sign-off for a payout over $1,000. A copy's page says it's a copy and has no sign-off.
  - The instructions page: the claim agent's instructions, read only.
- `e2e/`: Playwright tests on their own seeded database (`e2e/test.db`), on ports 8001 and 5174, with a stand-in for the agent's service on 8003, so they never touch the dev database or the dev agent.

## Commands

- `npm run seed`: rebuild the Supabase database from `data/` (reseed), with `.env`. `uv run -m backend.seed` reseeds SQLite. The backend seeds itself on first start.
- `npm run dev`: start the backend (8000), the agent's service (8002) and the dashboard (5173), with `.env` (it needs `.env` at the repo root). Start dispatches and evaluations from the dashboard.
- `uv run -m agent CLM-1001`: work one named claim. `uv run -m agent CLM-1001 CLM-1008` works several, one after another.
- `npm run check`: run every check.

The agent needs `OPENROUTER_API_KEY` in `.env`, and traces to Langfuse with `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`. `DATABASE_URL` is Supabase's transaction pooler, port 6543.

## Live runs, 24 December

- The first dispatch at 25 claim agents ran out of database connections. The session pooler (port 5432) allows 15 connections; the backend lost 4 mid-request and the checkpointer was refused. On the transaction pooler (port 6543), the same dispatch used at most 6 real connections and had no database errors.
- A dispatch at 3 claim agents was stopped with `kill -9`. The next dispatch carried on its three claims left in progress on the same threads, with no new attempts.
- At 25 claim agents, the claim agents made about 40 model calls a minute against OpenRouter's limit of 20. 7 claims finished, and 15 ran out of retries and stayed in progress. A dispatch at 5 then finished all 15 in 2 minutes, for $0.008.
- Sign-off to payment: about 5 seconds for CLM-1008 during a dispatch, and 10.5 seconds for CLM-1003 with nothing running.
- Evaluation 4, the evaluation set at 5 claim agents: 88% decision accuracy, $182 cost of mistakes, 80% straight through, $0.0011 a claim, 7 minutes 33 seconds.
- Evaluation 5, the five tiny held-out claims at 5: 100%, $0, 80% straight through, 51 seconds.
- The queue was the same before and after both evaluations.

## Known issues

- OpenRouter limits this account to 20 requests a minute for GPT-6 Luna, so more than about 5 claim agents at once run into rate limits. Claims that run out of retries stay in progress for the next dispatch.
- A sign-off is paid in 5 to 11 seconds, not always within five. Each round trip to Supabase takes about 180 ms from here, and carrying a claim on reads and writes its checkpoints several times.
- After `kill -9` on the agent's service, `npm run dev` stops but the backend's reloader can keep running and hold port 8000. Stop it before `npm run dev` again, or the backend can't start.
- A claim killed with `kill -9` loses the part of its Langfuse trace from before the kill, as the process can't flush it. The work itself carries on from the saved thread.
- Claims worked by the dispatcher before 24 December's fix have no session or run tag in Langfuse.
