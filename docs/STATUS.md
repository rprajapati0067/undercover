# Status

The harness (`docs/PLAN_HARNESS.md`) and durable state (`docs/PLAN_DURABLE.md`) are built. The swarm (`docs/PLAN_SWARM.md`) is built: a dispatcher works the queue with up to 25 claim agents at once, started from the dashboard, and evaluations score the agent on copies of labelled claims on a scoreboard. Phases 1 to 5 are done. Phase 6's live runs were done at 3 and 5 claim agents at once. The N=25 runs are on hold because OpenRouter limits this account to 20 requests a minute. The Langfuse tag check waits for a new dispatch, because the fix that gives each claim its own trace came after the last one.

## In progress: sending claims back and the agent on AgentCore Runtime (`docs/PLAN_RUNTIME.md`)

- Phase 1 is built: the claim graph pauses with `interrupt()` on every approval that waits for a sign-off, a payout over the limit or a payment the Gateway refused, and only there: an evaluation's copy goes straight to the end of its work instead. Saving to memory is now the last node, so a paused claim is saved once, after its sign-off. The agent's `resume_claim` refuses a claim whose thread has no interrupt waiting (`main.paused`), and a resume works on the current version of the configuration (`GET /api/configurations/current`). A sign-off changes the claim only while it waits for one (`change_while` in `backend/claims.py`), so of two answers at the same moment only one goes through. Lab 1's move of `runtime/` and `agentcore/` to the root is committed with this phase. Its live check, a real claim paused and signed off, comes with the live runs at the end.

## Built last: the context layer, memory and the Gateway (`docs/PLAN_CONTEXT.md`)

Its live runs are folded into `docs/PLAN_RUNTIME.md`'s.


- Phase 1 is built: the model's tools are in `agent/tools.py` and take one of two routes. With `UNDERCOVER_GATEWAY_URL` set, they and the payment go through the AgentCore Gateway as MCP tools (`agent/gateway.py`, signed for AWS with the AWS CLI's credentials); otherwise straight to the app with the key (`agent/direct.py`). `agent/mcp_call.py` makes each MCP call on an event loop of its own. The tools fill in the claim, its policy and its customer, so `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` take no id from the model. A call the Gateway refuses is recorded as a `refusal` step; a payment it refuses holds the claim for a handler's sign-off (`POST /api/claims/{id}/hold`). The security check reads the same text as `get_claim`. The agent's client reads `UNDERCOVER_API` for the app's address. `list_sections` is no longer one of the model's tools.
- Phase 2 is built: the context layer (`context/server.py`), an MCP server over data governance's seven files with seven read-only tools (`lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules`, `search_reference_data`, `search_documents`, `read_section`), each answer naming its file and the file's source. `uv run -m context` serves it at `http://127.0.0.1:8006/mcp`, and `npm run dev` starts it; on Lambda, `context.server.handler` builds a fresh server for each request. Seeding loads the plans from `context/plans.yaml` and the two documents, with their versions, into a new `documents` table. The app no longer serves the documents, and its agent API document has six operations. `npm run check` imports `context.server` with only the `context` group. The Supabase database needs `npm run seed` for the new table and column; until then the dashboard can't read claims there.
- Phase 3 is built: every decision record holds what claims manual section 14 asks. `calculate_payout` keeps the latest calculation of the claim's attempt (starting a claim clears it), and `record_decision` takes who made the decision (`decided_by`), which the agent fills in: "UnderCover Agent, version <n>", or "Security check" for the check's referrals. A record that falls short (a blank reason, section or maker, an approval paying nothing, a decline or referral paying something, an approval without its calculation or paying a different amount) is refused with a 422 naming section 14. The record holds the calculation, the maker, when, and the manual's version from the documents table. The payout rules now take the plans seeded from `context/plans.yaml`; until this phase they still read `data/plans.json` when imported, which Phase 2 had missed. The tests record approvals through one helper in each suite, the end-to-end tests through `recordDecision` in `e2e/agent.ts`.
- Phase 4 is built: with `UNDERCOVER_MEMORY_ID` set, the claim graph uses AgentCore Memory (`agent/memory.py`, `AgentCoreMemoryStore` from `langgraph-checkpoint-aws`, in the AWS CLI's region). A `remember` node after `outcome` saves the claim (its summary, benefit, incident date and place, and items, never the story or documents) as the customer's event and the decision as the agent's, with the customer as the actor and the claim as the session. Nothing is saved for a claim the check referred or for an evaluation's copy. `search_memory` searches only under the claim's customer and leaves out this claim's own summary; it's there only with memory on and outside evaluations. When AgentCore can't be reached, a save logs a warning and a search is a refusal. The claim agent's instructions and the improver's description of it name what the agent now has to go on. This phase also gave the model the context layer's other five tools (`lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules`, `search_reference_data`), which Phase 2 had left out.
- Phase 5 is built: a step is a tool call, a lookup, a memory search or save, a refusal, a reply or an error (`read` is gone), and a lookup's step carries its source: what was looked up and each file it came from with the file's system, owner and review date. On the Gateway a step names the tool as the Gateway does (`undercover-context___lookup_term`). Every refusal is a step of its own, whether the app, the context layer, memory or the Gateway refused. The claim page shows them as described under Built, and the claim page's unit tests have their own file (`dashboard/src/ClaimPage.test.tsx`), with the claims they share in `dashboard/src/testClaims.ts`. Still to do: the live runs, after one `npm run seed`. Until then Supabase has neither the `documents` table nor the new columns, so the live dashboard can't show claims.
- After Phase 5: the context layer's `read_section` now takes `document` as `policy_wording` or `claims_manual` and `number` as an integer, as the Week 3 Day 3 notebook calls it, and every answer names its document and section the same way. The context layer on Lambda needs redeploying (the notebook's Part 2) and the Gateway's context target re-syncing (Part 3) for the Gateway to see the new inputs.

## Built before: security before AWS (`docs/PLAN_SECURE.md`)

SECURE's live checks are folded into the live runs at the end of `docs/PLAN_CONTEXT.md`.


- Phase 1 is built: the agent sends `UNDERCOVER_API_KEY` from `.env` in an `X-API-Key` header on every call to the backend (`agent/backend_api.py`). The backend (`backend/auth.py`) refuses the agent's routes without it (401), takes the key or a handler's sign-in on the shared reads (a claim, the settings, the configurations), and needs a signed-in handler everywhere else, so the key never stands in for one. Only `/api/health` is open. The agent's service won't start without the key. A test checks every route's guard.
- Phase 2 is built: a security check (`agent/check.py`), the claim graph's first node, has GPT-6 Luna at no reasoning (or the model in `MODEL_NAME`) read what the customer wrote, with the lab's instructions and Structured Outputs. A claim it flags is referred with its reason and payout 0, and the claim agent's model never sees it. Its finding is the claim's first step ("Security check"), its calls count in the claim's cost, and an answer it can't read is tried 3 times before the claim fails. Seeding adds CLM-1901 from `data/security/` to the queue (26 claims); an evaluation's set is now the claims our handlers decided, so CLM-1901 is in neither.
- Phase 3 is built: `GET /api/agent/openapi.json` gives the claim agent's eight operations (`get_claim`, `get_policy`, `get_claim_history`, `search_documents`, `read_section`, `calculate_payout`, `record_decision`, `pay_claim`) for the AgentCore Gateway, as Lab 2 expects; `get_policy`, `get_claim_history` (only the earlier claims, none of the customer's personal details) and `search_documents` (the sections holding every word of a query) were added for it, with no `servers` and no key or sign-in in it. A payment over the approval limit is refused with a 403 before the claim is read. A sign-off now pays the claim itself and decides it, without the agent's service; the agent's paused work is resumed afterwards and finishes without paying.
- Phase 4 is built: `npm run build` builds the dashboard into `dashboard/dist`, which the backend serves at `/` (any page outside `/api/` gets `index.html`). `backend.main.handler` is the Lambda handler (Mangum, no startup hook), and on Lambda each request opens its own database connection. `npm run check` imports the backend with only the `server` group installed. The deployment package, built as Lab 2 does, is 20.2 MB zipped. The live checks come next, after one `npm run seed`.

## Built last: the improver and sign-in (`docs/PLAN_IMPROVE.md`)

- Phase 1 is built: handlers sign in with Supabase Auth (`backend/auth.py`, `dashboard/src/SignIn.tsx`). Starting a dispatch or an evaluation needs a signed-in handler, and a sign-off needs one who can approve over the limit (only Dana Whitfield). The sign-off records the signed-in handler. The end-to-end tests sign in through a stand-in for Supabase Auth (`e2e/outside-standin.mjs`).
- Phase 2 is built: the claim agent's configuration in versions (`backend/configuration.py`), seeded as version 1 with recipe 1 and the first settings (`data/improvement.json`, `data/models.json`). Each run records its version, and the claim agent builds its prompt and model from it. The approval limit is a setting, stored on each decision. The Configuration page replaces Instructions, and a Settings page changes the settings (senior handlers only) and the appearance.
- Phase 3 is built: the judge (`backend/judge.py`, Jev through OpenRouter's Decisions endpoint) grades each claim of an evaluation in parallel as it finishes (`backend/grading.py`), with the handlers' reasons and references now seeded. The scoreboard shows the average grade, and an evaluation's page each claim's grade with its two checks. The end-to-end tests use a stand-in for the judge in `e2e/outside-standin.mjs`, beside the one for Supabase Auth.
- Phase 4 is built: the improver (`agent/improver.py`, with its client `agent/improver_api.py`) works a round at a time through the agent's service (`POST /api/rounds` and `POST /api/rounds/{id}/review`), pausing for a senior handler on each proposal. The backend (`backend/improvement.py`) keeps the rounds, the improver's view, each version's held-out scores, the spending limit checked before each claim, and the verdict by our rule (`backend/rule.py`). The Configuration page shows each version's held-out scores.
- Phase 5 is built: the Improvement page (`#/improvement`) starts and stops rounds after a confirmation, shows the current round's stage as it happens and what it has spent, and lets a senior handler approve a proposal, or reject it with a reason for the improver. It lists the rounds with held-out scores before and after, the verdict and the cost, charts each version's held-out accuracy and grade, and shows the recipe's versions. A handler who can't review sees why.
- Phase 6 is built: every page opens with the same header (title, a line on what it's for, a way back where there is one, and its actions on the right), numbers are right-aligned in every table, statuses are pills everywhere, and the chart uses the brand's series colors. The documents are up to date. The live runs are done (below), apart from Marcus's view of a held payout's page.

## Built

- `backend/`: FastAPI with SQLAlchemy Core, on the Supabase database in `DATABASE_URL` (schema `undercover`, through the transaction pooler on port 6543, with no prepared statements and at most 8 connections) when it is set, and otherwise on SQLite (`undercover.db`, or the file in `UNDERCOVER_DB`).
  - Seeding: from `data/`. `backend/seed.py` is the only code that reads `data/evals/`. It loads the evaluation and held-out claims and our handlers' answers into `held_out_claims` and `answers`, which the agent can't reach.
  - The queue: each claim's policy, plan, customer and history, in the order the claims came in.
  - The claim lifecycle: start, decide, pay, sign off and fail, with steps on each claim.
  - The documents: the policy wording and the claims manual by section.
  - Sign-in: Supabase Auth tokens checked in `backend/auth.py`; `GET /api/me` gives the signed-in handler.
  - The configuration: the claim agent's instructions, model and effort in versions, the current one, the settings as a history, and the models allowed (`backend/configuration.py`).
  - The judge: Jev grades each claim of an evaluation as it finishes (`backend/judge.py`, `backend/grading.py`).
  - Improvement: the improver's rounds, what it reads, each version's held-out scores, the spending limit before each claim and the verdict by our rule (`backend/improvement.py`, `backend/rule.py`).
  - Runs: a dispatch works the queue, and an evaluation works copies of a set's claims (`CLM-1003-E4`, with `copy_of` and `evaluation_id`), which are never paid or signed off. Only one run is running at a time, and a run left running by a crash is stopped when the agent's service starts.
  - Usage: each model call's tokens and cost, and each claim's working time, recorded in `usage` with its run.
  - Scores: `backend/scores.py` scores an evaluation with the labs' measures, in `/api/evaluations`.
  - Starting runs: the backend starts dispatches and evaluations on the agent's service, answering 409 if one is running and 503 if the service is down.
  - Sign-off: payouts over the approval limit wait for a sign-off by a signed-in handler who can approve over the limit, which pays the claim and records who and when. The backend refuses any payment over the limit from the agent.
  - The agent's API key: the agent's routes need `UNDERCOVER_API_KEY` in `X-API-Key`; the shared reads take the key or a handler; the rest need a handler.
  - Repeats: a repeat of a recorded decision or payment returns the claim, and a different decision is refused.
  - Payouts: UnderCover's payout rules (`backend/payout.py`) work out the payout on an approved claim, with the approval limit in force, which is stored on each decision.
- `agent/main.py`: the claim agent, a LangGraph graph with the nodes `check`, `agent`, `tools`, `outcome`, `remember`, `signoff` and `pay`. Its tools are in `agent/tools.py`, on the direct route (`agent/direct.py`) or the Gateway (`agent/gateway.py`), and its memory in `agent/memory.py`.
- `context/`: the context layer, an MCP server with seven read-only tools over data governance's files, on `127.0.0.1:8006`.
  - The security check (`agent/check.py`): a second model reads what the customer wrote first, and a claim with an instruction hidden in it is referred to a handler without the claim agent's model seeing it.
  - It reads the claim, looks up sections of the wording and the manual, works out the payout with the payout rules and records its decision, through the backend's API.
  - Paying: `pay` pays an approval under the limit. One over the limit waits at `signoff` with `interrupt()`; the handler's sign-off pays it, and the agent then finishes without paying.
  - Retries and limits: refusals go back to the model, model errors and timeouts are retried, and a claim stops after 30 model calls.
  - `work_claim`: carries on a claim stopped partway from its saved thread, or starts it on a new one. A failure sends the claim back to the queue; a second failure leaves it for a handler.
  - Tracing: each claim is its own trace in Langfuse when the keys are set, in a session named after its thread and tagged `run-<id>`, and `round-<id>` in a round's evaluation.
  - The configuration: its instructions, model and effort come from its run's version, which starts as `openai/gpt-6-luna` at low effort, or `MODEL_NAME` if set, with none.
- `agent/dispatcher.py`: the dispatcher, a LangGraph graph with no model. It lists the run's claims (those in progress first, then the waiting ones in order) and fans them out with `Send`, N at once.
  - A rate limit or timeout is retried 4 times, 15 seconds apart. A claim that still can't finish stays in progress for the next dispatch.
  - Before each claim it asks the backend whether the run may start another; a run whose round was stopped or spent its limit stops.
  - It then finishes the run.
- `agent/improver.py`: the improver, `create_agent` on GPT-6 Luna at medium effort with the lab's four tools, which pauses for a senior handler's review of each proposed change or recipe, and runs a version's evaluations through the dispatcher. Each round's traces are one Langfuse session.
- `agent/checkpoint.py`: LangGraph's Postgres checkpointer in Supabase, on a pool shared by the claim agents, so progress is saved after every step. Without `DATABASE_URL`, progress is kept in memory.
- `agent/service.py`: the agent's service on `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`.
  - It starts dispatches, evaluations and rounds in the background, one at a time, and carries a round on after a review.
  - It finishes a claim's paused work after a sign-off.
  - On start, it stops any run a crash left running, and any round that was working; a round waiting for review keeps waiting.
- `dashboard/`: a sign-in, then six pages in the brand's look in light or dark mode, refreshed every two seconds. The header shows the signed-in handler's name and role, with Sign out.
  - The queue: a card for each status with its count, and the Current dispatch panel. The panel starts a dispatch with N claim agents and shows its status (a running run pulses in green), its model cost, run time and working time, and each claim's decision, payout, status, cost and time.
  - The scoreboard: it starts an evaluation and lists every evaluation with its measures. Each one opens to its claims, with our handler's decision beside the agent's and the misses marked.
  - A claim page: each claim in full, with the whole decision record (the calculation line by line, who decided, when and under which manual version), a Context used panel listing everything the agent looked up once each, grouped by file with each file's system, owner and review date, its steps as they happen (tool calls, lookups, memory searches and saves, and refusals, which stand out in Coral, the Gateway's labelled as its own), and a sign-off for a payout over the limit or one the Gateway held, which a handler who can't approve it sees explained. A copy's page says it's a copy and has no sign-off.
  - The scoreboard and each evaluation also show the judge's grades.
  - Configuration: every version of the claim agent's configuration with its held-out scores and what it changed.
  - Improvement: start and stop rounds, review proposals, the rounds with their verdicts and costs, a chart of the versions tried and the recipe's versions.
  - Settings: the settings, changed by a senior handler after a confirmation, the models allowed and the appearance.
- `e2e/`: Playwright tests on their own seeded database (`e2e/test.db`), on ports 8001 and 5174, with a stand-in for the agent's service on 8003 and one for Supabase Auth and the judge on 8004, so they never touch the dev database, the dev agent, Supabase Auth or OpenRouter. Each spec signs in first.

## Commands

- `npm run seed`: rebuild the Supabase database from `data/` (reseed), with `.env`. `uv run -m backend.seed` reseeds SQLite. The backend seeds itself on first start.
- `npm run dev`: start the backend (8000), the agent's service (8002), the context layer (8006) and the dashboard (5173), with `.env` (it needs `.env` at the repo root). Sign in, then start dispatches, evaluations and improvement rounds from the dashboard.
- `uv run -m agent CLM-1001`: work one named claim. `uv run -m agent CLM-1001 CLM-1008` works several, one after another.
- `npm run build`: build the dashboard into `dashboard/dist`. Then `uv run --env-file .env -m uvicorn backend.main:app` serves the dashboard and the API together at `http://127.0.0.1:8000`, as the app runs on Lambda.
- `npm run check`: run every check.

The agent and the backend share `UNDERCOVER_API_KEY` in `.env`. The agent and the judge need `OPENROUTER_API_KEY`; sign-in needs `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`, and the handlers' Supabase Auth users share `HANDLER_PASSWORD`. The agent traces to Langfuse with `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`. `DATABASE_URL` is Supabase's transaction pooler, port 6543.

## Live runs, 26 December: sign-in and two improvement rounds

- Sign-in: all three handlers sign in with Supabase Auth; the backend knows Dana as a senior handler, refuses Marcus's change of a setting and start of a round with 403, and anyone without a token with 401.
- Dispatch 1, version 1 at 5 claim agents: all 25 claims in 4 minutes 24 seconds, $0.029; 17 approved, 5 declined, 3 referred. Dana signed off CLM-1008's $2,240 and it was paid 11 seconds later.
- Version 1's held-out runs: 92% and 88% accuracy (one claim apart), grade 1.53 and 1.48, $0.0011 and 90 seconds a claim. On the evaluation set: 84%, grade 1.45.
- Round 1 (recipe 1): the first change was rejected for giving no reason and long rules; the second, eight one-sentence checks, became version 2. Held-out 92%, grade 1.54: rolled back, as nothing improved by more than its noise. Recipe 2 approved. $0.180.
- Round 2 (recipe 2): three targeted steps on proof of value, a delay's cause and a third claim became version 3. Held-out 94%, grade 1.58 (runs of 1.65 and 1.50), time up 12%: rolled back for the same reason. The first recipe ran its steps into one line and was rejected; recipe 3 approved. $0.091.
- The rounds ran 25 claim agents at once with no rate limits. Each round's improver is one Langfuse session, `round-1` and `round-2`.
- In all, $0.30: the dispatch, nine evaluations ($0.258 for the claim agents, $0.007 for the judge) and the improver ($0.006).
- Fixed during the run: the improver proposed a change without its reason, which reached the handler; a proposal missing anything now goes back to the improver. The chart showed a version before its verdict; it now waits for the verdict.

## Live runs, 24 December

- The first dispatch at 25 claim agents ran out of database connections. The session pooler (port 5432) allows 15 connections; the backend lost 4 mid-request and the checkpointer was refused. On the transaction pooler (port 6543), the same dispatch used at most 6 real connections and had no database errors.
- A dispatch at 3 claim agents was stopped with `kill -9`. The next dispatch carried on its three claims left in progress on the same threads, with no new attempts.
- At 25 claim agents, the claim agents made about 40 model calls a minute against OpenRouter's limit of 20. 7 claims finished, and 15 ran out of retries and stayed in progress. A dispatch at 5 then finished all 15 in 2 minutes, for $0.008.
- Sign-off to payment: about 5 seconds for CLM-1008 during a dispatch, and 10.5 seconds for CLM-1003 with nothing running.
- Evaluation 4, the evaluation set at 5 claim agents: 88% decision accuracy, $182 cost of mistakes, 80% straight through, $0.0011 a claim, 7 minutes 33 seconds.
- Evaluation 5, the five tiny held-out claims at 5: 100%, $0, 80% straight through, 51 seconds.
- The queue was the same before and after both evaluations.

## Known issues

- When the sign-off's call to the agent fails or times out, the sign-off and the payment stand and a warning is logged, but the agent never finishes the claim's paused work, so the claim isn't saved to memory.

- Three times on 26 December a check run stopped and waited: once in the end-to-end tests, twice as pytest finished. Twelve runs straight after, including a full `npm run check`, passed in under a minute, and the cause wasn't found. If `npm run check` sits for more than a few minutes, stop it and run it again.

- On 24 December OpenRouter limited this account to 20 requests a minute for GPT-6 Luna, so more than about 5 claim agents at once ran into rate limits. On 26 December the rounds ran 25 at once with none. If the limit returns, claims that run out of retries stay in progress for the next dispatch, and a round's evaluation finishes with fewer claims; set "claim agents at once" to 5 on the Settings page.
- A sign-off is paid in 5 to 11 seconds, not always within five. Each round trip to Supabase takes about 180 ms from here, and carrying a claim on reads and writes its checkpoints several times.
- After `kill -9` on the agent's service, `npm run dev` stops but the backend's reloader can keep running and hold port 8000. Stop it before `npm run dev` again, or the backend can't start.
- A claim killed with `kill -9` loses the part of its Langfuse trace from before the kill, as the process can't flush it. The work itself carries on from the saved thread.
- Claims worked by the dispatcher before 24 December's fix have no session or run tag in Langfuse.
