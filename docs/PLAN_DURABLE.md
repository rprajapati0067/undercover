# Plan: durable state

The plan for `docs/DURABLE.md`. It follows `docs/PROCESS.md` and is ticked off here; `docs/PLAN_HARNESS.md` is finished and stays as it is.

SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Starting point

The harness is built (`docs/STATUS.md`): the backend on SQLite, the queue agent and the claim agent on `create_agent` with middleware, and the dashboard. This plan changes four things about it: the claim agent becomes a graph in the lab's style, its progress is saved in Supabase, a sign-off wakes it up, and the backend's records move to Supabase.

Two things to settle before implementing:

- **`.env` is in the folder above the repo** (`FDE/.env`). The brief has `npm run dev` pass `.env` to the backend and the agent, and the check runs "with `.env` moved out of the way", so it needs to be at the repo root, `undercover/.env`, where the labs expect it too. It is in `.gitignore`. I'll move it at the start of Phase 3 unless you'd rather do it yourself.
- **The Playwright MCP server** isn't connected in this session. The brief checks the sign-off through it in Phase 6. If it's still missing then, I'll use a Playwright script, as in the harness's Phase 5, and say so.

## Design in brief

**The claim agent as a graph, in the lab's shape.** `agent/graph.py` builds a `StateGraph` by hand, with the lab's names where they fit:

```
START -> agent -> (tool calls and under 30 model calls) -> tools -> agent
               -> otherwise -> outcome
outcome -> (approved, backend says awaiting_signoff) -> signoff -> pay -> END
        -> (approved)                                -> pay -> END
        -> (declined, referred or undecided)         -> END
```

- **State** (`ClaimState`): `messages` with `add_messages`, `claim_id`, `model_calls`, and the `decision`, `payout` and `status` the `outcome` node reads back from the backend.
- **`agent`**: calls the model with the tools and the claim instructions from the backend, and counts the call. Model errors and timeouts are retried with a LangGraph `RetryPolicy` on the node, in place of `ModelRetryMiddleware`.
- **`tools`**: a hand-written node that runs each tool call, records it on the claim as a step (or a `read` step for a section), and turns a backend refusal into a `Refused: ...` tool message for the model. It replaces the `ClaimSteps` and `Refusals` middleware. A `RetryPolicy` retries backend calls that didn't get through, in place of `ToolRetryMiddleware`.
- **`outcome`**: records the agent's last reply as a step and reads the claim back from the backend. The graph never compares the payout with the limit itself; it goes to `signoff` only when the backend has put the claim in `awaiting_signoff`.
- **`signoff`**: `interrupt()` with the claim id and payout, as in the lab. When it resumes with the handler's answer it records a step and moves on.
- **`pay`**: pays the approved payout through the backend. It's a node of its own, as in the lab, so the code before the interrupt is never what pays.
- **The model-call limit** of 30 is the `model_calls` count in the state, checked by the edge after `agent`. That replaces `ModelCallLimitMiddleware`.

The claim agent's tools become `get_claim`, `list_sections`, `read_section`, `calculate_payout` and `record_decision`; `pay_claim` goes. The queue agent stays on `create_agent` with its middleware.

**Saving progress.** `agent/checkpoint.py` gives one checkpointer per process: LangGraph's synchronous `PostgresSaver` on a `psycopg_pool.ConnectionPool` of at most 4 connections, with the lab's settings (`autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`) and `search_path=undercover`, when `DATABASE_URL` is set; otherwise an `InMemorySaver`, which is what the tests use. Every graph run uses `durability="sync"`. The queue agent's `create_agent` gets the same checkpointer, so a stopped queue run can be carried on.

**Threads and attempts.** Each attempt at a claim has its own thread, `CLM-1001-1a2b3c4d`, stored on the claim by `start_claim`. A claim found `in_progress` with a thread was stopped partway or signed off: the agent carries that thread on and the attempt count doesn't change. A failure (an exception, or the graph ending with no decision) goes through `fail_claim` as today, which clears the thread, so the next attempt starts afresh on a new one.

**How a claim gets carried on.** One function, `carry_on(claim_id)`, looks at the claim's thread with `graph.get_state`:

- waiting at `signoff` and the claim is signed off: resume with `Command(resume={"handler_id": ..., "signed_off_at": ...})`
- stopped partway (`next` is not empty): `invoke(None, ...)` carries on from the last saved step
- no saved thread (for example after a restart without Supabase): the claim fails and goes back in the queue

It's called in three places:

1. **The agent's service** (`agent/service.py`), a small FastAPI app on `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`, with `POST /api/claims/{claim_id}/resume`. It answers at once and carries the claim on in a background task. `npm run dev` starts it beside the backend and the dashboard.
2. **The backend's sign-off**, which saves the sign-off and then, in a FastAPI background task after the response, calls the service. If the service can't be reached it logs that and the sign-off stands.
3. **`uv run -m agent`**, which first carries on every `in_progress` claim with a thread (stopped, or signed off while the agent was away), then, if the latest run is still `running`, carries on that run's queue agent from its saved thread instead of starting a new one, and prints its summary. Otherwise it starts a new run as today.

**The lifecycle changes in the backend.**

| Step | Today | After this build |
|---|---|---|
| Approval up to $1,000 | `decided`, unpaid | stays `in_progress` until paid, then `decided` |
| Approval over $1,000 | `awaiting_signoff` | the same |
| Sign-off | pays, `decided` | records `signed_off_by` and `signed_off_at`, back to `in_progress`; no payment |
| Payment | refused while `awaiting_signoff` | refused unless the payout is within the limit or signed off; records `paid_at`; then `decided` |
| A repeat of the recorded decision or payment | 409 | returns the claim, as done |
| A different decision on a decided claim | 409 | 409 |
| A claim left `in_progress` when a run starts | failed as an attempt | left for the agent to carry on |

So `in_progress` covers "between the sign-off and the payment", as the brief asks, and "decided" always means finished.

**Payout rules in the backend.** `backend/payout.py` holds the rules from `labs/week2day1_payout.py`, with the approval limit read from `data/company.json`. `POST /api/claims/{claim_id}/payout` works out the payout for the claim's own policy. The API's rule of no optional inputs means a line's `quantity`, `nights` and `hours` become required.

**Tracing.** Each claim graph run gets Langfuse's `CallbackHandler`, as in `labs/week2day1.ipynb`, with `langfuse_session_id` set to the claim's thread id (`CLM-1001-1a2b3c4d`, named after the claim and its thread) in the config's metadata. The resume after a sign-off uses the same thread, so its trace lands in the same session. With no Langfuse keys in the environment there's no handler, so the tests never reach Langfuse. The CLI flushes Langfuse before it exits.

**The database.** `backend/db.py` describes our tables with SQLAlchemy Core and gives one engine: Postgres (`postgresql+psycopg`) when `DATABASE_URL` is set, with `search_path=undercover` on the connection, `pool_size=4`, `max_overflow=0` and `pool_pre_ping`; otherwise SQLite in `UNDERCOVER_DB` or `undercover.db`. Every query is written once in Core. Times are stored as ISO text set in Python, so they read the same on both. Reseeding creates the `undercover` schema if needed, drops and recreates our own tables, and leaves the checkpointer's tables alone; old threads are no longer referenced by any claim. The backend seeds itself on first start when the `claims` table is missing.

**Connections.** At most 4 per process: the backend's pool, the service's checkpointer pool and the CLI's checkpointer pool. Three processes, at most 12 in all, under the free plan's 15.

**Keeping tests off the network.** `agent/main.py` loads `.env` on import today, which would put `DATABASE_URL` in the tests' environment. Loading moves to the entry points (`agent/__main__.py` and the service), and the `npm run dev` scripts pass `.env` with `uv run --env-file .env`. `conftest.py` also removes `DATABASE_URL` and the Langfuse keys from the tests' environment.

## API

Every operation has an `operation_id`, a one-line docstring and no optional inputs. New and changed operations:

| Operation | Route | Notes |
|---|---|---|
| `calculate_payout` | `POST /api/claims/{claim_id}/payout` | new; `benefit`, `lines`, `paid_by_others`; the calculation, the payout and `needs_sign_off` |
| `start_claim` | `POST /api/claims/{claim_id}/start` | now also takes `thread_id`, stored on the claim |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | an approval up to the limit stays `in_progress`; a repeat of the recorded decision returns the claim |
| `pay_claim` | `POST /api/claims/{claim_id}/pay` | only with a sign-off above the limit; records `paid_at`; a repeat returns the claim |
| `sign_off` | `POST /api/claims/{claim_id}/signoff` | records who and when, back to `in_progress`, then calls the agent's service; no payment |
| `fail_claim` | `POST /api/claims/{claim_id}/fail` | also clears the thread |
| `start_run` | `POST /api/runs` | no longer fails claims left in progress |

A claim's summary gains `thread_id`, `signed_off_at` and `paid_at`. The agent's service has `resume_claim` (`POST /api/claims/{claim_id}/resume`) and `health` (`GET /api/health`).

## Commands

- `uv run -m backend.seed`: reseed SQLite, or Supabase when `DATABASE_URL` is set. For Supabase, `uv run --env-file .env -m backend.seed`, also as `npm run seed`
- `npm run dev`: the backend on 8000, the agent's service on 8002 and the dashboard, with `.env`
- `uv run -m agent`, `uv run -m agent --cap 5`, `uv run -m agent CLM-1001`: as today, after first carrying on stopped and signed-off claims and any stopped run

## Phases

### Phase 1: the payout rules

Brings the rules from `labs/week2day1_payout.py` into the backend and gives the claim agent a tool that uses them, while it is still on `create_agent`, so the change can be checked on its own. The claim instructions say to work out every approved payout with `calculate_payout`. The model-call limit goes from 25 to the brief's 30.

- [x] `backend/payout.py` has the rules, with the approval limit from `data/company.json`, not a constant
- [x] Tests: `POST /api/claims/{claim_id}/payout` applies the per-item limit, the electronics add-on, the cash limit, the deductible, what others paid, the benefit maximum and the trip cost cap, and sets `needs_sign_off` only above $1,000
- [x] Test: a missing `quantity`, `nights` or `hours` returns 422, and the OpenAPI check still passes
- [x] Test on a stub model: the claim agent calls `calculate_payout`, the call is recorded as a step, and it records the payout the tool gave
- [x] `GET /api/instructions` shows the claim instructions with `calculate_payout`
- [x] `npm run check:python` passes (ruff and pyright included)

### Phase 2: tracing in Langfuse

Every claim the agent works is traced, in a session named after the claim's thread. Loading `.env` moves out of `agent/main.py` into the entry point, so importing the agent no longer changes the environment.

- [x] Test: with Langfuse keys set, the claim agent's config has a `CallbackHandler` and `langfuse_session_id` equal to the thread id; without them it has no callbacks
- [x] Test: importing `agent.main` doesn't load `.env` (the tests' environment has no `DATABASE_URL` or Langfuse keys)
- [x] `uv run -m agent CLM-1001` against a freshly seeded SQLite database (one claim, default model) shows a trace in Langfuse, found through Langfuse's API by its session id, with the model calls and tool calls. On 2026-12-22: session `CLM-1001-63fb4feb`, one trace with 8 model calls and 19 tool calls, approved and paid $420.00. Langfuse Cloud has removed its v3 sessions API, so the check uses `GET /api/public/v2/observations` filtered on `sessionId`
- [x] `npm run check:python` passes

### Phase 3: the records on Supabase

Moves the backend to SQLAlchemy Core with the same behavior, so this phase changes where the data lives and nothing else. `.env` moves to the repo root (see Starting point) and the `npm run dev` scripts pass it. It was copied, so `FDE/.env` is still there too.

- [x] `sqlalchemy` is in the project's dependencies and `uv sync` installs it
- [x] Every existing backend and agent test passes unchanged on SQLite, with no network
- [x] Test: with a Postgres `DATABASE_URL` the engine is `postgresql+psycopg`, sets `search_path=undercover`, and has `pool_size` 4 and no overflow (checked without connecting)
- [x] `uv run --env-file .env -m backend.seed` seeds Supabase; through the Supabase MCP server, `undercover.claims` has 25 waiting claims and `public` has none of our tables
- [x] Reseeding Supabase a second time works and gives the same counts
- [x] `npm run dev` serves the queue from Supabase: `GET /api/claims` lists 25 claims and the queue page shows them (checked with a Playwright script). Each round trip to Supabase takes about 180 ms, so the queue loads customers in one query and the pool uses `pool_recycle` rather than a ping on every checkout
- [x] `npm run check` passes with `.env` moved out of the way

### Phase 4: the claim agent as a graph

Replaces `create_agent` for the claim agent with the hand-written graph and the checkpointer, and changes the backend's lifecycle to match: sign-off no longer pays, paying is the graph's `pay` node, and repeats count as done. The claim instructions lose `pay_claim`.

- [x] Test on a stub model: a claim under the limit is read, decided and paid by the `pay` node; it ends `decided`, paid once, with `paid_at`
- [x] Test: the steps are recorded as before (tools, sections read, the reply), and a refusal reaches the model as `Refused: ...`
- [x] Test: the stub model approves $1,500; the graph stops at `signoff` with an interrupt, the claim is `awaiting_signoff` and unpaid
- [x] Test: the sign-off records the handler and the time and puts the claim `in_progress`, unpaid; `carry_on` resumes the graph, which pays it; carrying it on again pays nothing more
- [x] Test: paying a claim over the limit without a sign-off is still refused, whatever calls it (`test_payment_over_the_limit_needs_signoff` in the backend; the graph pays only when the backend's status allows)
- [x] Test: a decline or referral ends the graph with no payment
- [x] Test: a graph stopped partway (a stub model that raises a stop after three steps) carries on from its last saved step with `carry_on`: earlier steps are not repeated, the attempts stay the same and there is one decision
- [x] Test: a claim whose graph raises an error fails, goes back in the queue with its thread cleared, and the next attempt runs on a new thread
- [x] Test: the graph stops after 30 model calls and the claim counts as a failure
- [x] Test: a model timeout is retried by the node's retry policy with no failed attempt
- [x] Tests: a repeat of the recorded decision returns the claim; a different decision on a decided claim returns 409; a repeat payment returns the claim
- [x] The graph's Mermaid diagram (`graph.get_graph().draw_mermaid()`) shows the nodes and edges above
- [x] `npm run check` passes

### Phase 5: the agent's service and carrying on after a restart

Adds the service on 8002, the backend's call to it after a sign-off, and the CLI's carrying on of stopped claims and runs. The claim page shows who signed off and when, and when the claim was paid. The end-to-end tests use a stand-in for the service on port 8003.

- [x] `npm run dev` starts the backend, the agent's service and the dashboard, and `GET http://127.0.0.1:8002/api/health` answers
- [x] Test: `POST /api/claims/{claim_id}/resume` on the service carries the signed-off claim on and it ends paid
- [x] Test: a sign-off calls the service at `UNDERCOVER_AGENT` once it's saved; with the service unreachable the sign-off still returns 200 and stands. The test caught that a background task ran before the request's commit, so the sign-off now commits before it calls the service
- [x] Test: `start_run` leaves an `in_progress` claim alone
- [x] Test: a CLI run first carries on a stopped claim and a signed-off claim, then works the queue
- [x] Test: a queue run that was stopped is carried on by the next run, which finishes it rather than starting a new one
- [x] Vitest: the claim page shows the handler and the time of the sign-off, and the payment's time; the queue shows a signed-off claim as in progress
- [x] Playwright: on the test database, a claim is put in `awaiting_signoff` through the API, signed off on the dashboard, and the stand-in on 8003 receives the resume for that claim; the page shows the sign-off
- [x] Every new `package.json` script is a `uv run` command or a `.mjs` file, and the stand-in is a `.mjs` file (`e2e/agent-standin.mjs`; `eslint.config.js` now treats `**/*.mjs` like `**/*.js`, as plain Node scripts)
- [x] `npm run check` passes with `.env` moved out of the way

### Phase 6: the documents and a live trial on Supabase

Brings the documents up to date and runs one trial on the default model, reseeded first and capped at five claims. The kill and the carry-on happen inside that same capped run, so the trial costs five claims.

- [x] `docs/SPEC.md`'s "Working the queue" describes the wait for a sign-off, the agent picking the claim back up, and carrying on after a stop; its Rules are unchanged
- [x] `docs/TECH_STACK.md` describes Supabase with SQLAlchemy Core, the claim agent as a LangGraph graph with the Postgres checkpointer, the agent's service and Langfuse
- [x] `docs/PROCESS.md` says `npm run dev` starts the agent's service too and that the check needs no `.env`
- [x] `docs/STATUS.md` describes the product as built, with every command
- [x] After reseeding Supabase, `uv run -m agent --cap 5` is killed after a claim's first steps; the next `uv run -m agent` carries that claim on with the same thread, the attempts unchanged and one decision, and finishes the run with five claims worked. On 2026-12-22: killed (`kill -9`) during CLM-1023 after 8 steps, on thread `CLM-1023-2d92e989`; the next run carried it on with the same thread, attempts 0, one `get_claim` and one decision (refer), and finished run 1 with CLM-1023, CLM-1013, CLM-1019, CLM-1025 and CLM-1004 worked (one approved and paid $186.00, one declined, three referred); 20 claims stay waiting. CLM-1025 and CLM-1004 each failed once and succeeded on the retry; the two faults behind those failures are fixed (see the notes below)
- [x] A claim over the limit waits for a sign-off. If none of the five is over the limit, I'll say so and ask before working one more named claim. After a reseed, `uv run -m agent CLM-1001 CLM-1008 CLM-1011 CLM-1018 CLM-1010` (one run): CLM-1008 ($2,240.00) and CLM-1011 ($1,150.00) waited for sign-off
- [ ] Signed off on the dashboard through the Playwright MCP server, the claim shows as paid within five seconds, with the handler and the time. Not met yet. The student signed both off on the dashboard by hand; each was paid once, with the handler and the time, but 15 s (CLM-1008) and 12 s (CLM-1011) after the sign-off. Each round trip to Supabase takes about 0.2 s from here, and opening a connection about 2.8 s. Since then the service connects its checkpointer at start, keeps two connections open and checks them with `SELECT 1` (the pooler takes up to 1.2 s over an empty query). To check again on a new held claim
- [x] During the run, the Supabase MCP server shows at most 12 connections in `pg_stat_activity` whose user is postgres. Checked three times through the Supabase MCP server: 6, 6 and 8 connections
- [x] Through Langfuse's API, the held claim's session has traces from before and after the sign-off. Sessions `CLM-1008-ea441771` and `CLM-1011-9026ec8b` each have a trace from before the sign-off (the claim's work, 7 model calls) and one from after it (the graph, `signoff` and `pay`)
- [ ] `npm run check` passes with `.env` moved out of the way

Notes from the trial:

- None of the five claims the queue agent chose could go over $1,000 (the largest claimed $420), so the checks on a held claim used a second run of named claims, with the student's agreement.
- CLM-1025 failed once with a 500 from the backend: a pooled connection the Supabase pooler had closed. The backend's pool pings connections before use again (`pool_pre_ping`), which costs one round trip per request.
- CLM-1004 failed once because the model passed a section number as a number; the old tool node sent that back to the model, and the graph's `tools` node now does too.
- The part of CLM-1023's trace from before the `kill -9` never reached Langfuse, because a killed process can't flush; the trace after the carry-on is in its session.

## Cost

Live model use: one claim in Phase 2 to see a trace, and the capped trial of five claims in Phase 6, both on DeepSeek V4.1 Flash. Every test uses a stub model. Supabase and Langfuse stay on their free plans.
