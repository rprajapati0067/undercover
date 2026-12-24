# Plan: a swarm of claim agents and a scoreboard

The plan for `docs/SWARM.md`. It follows `docs/PROCESS.md`, but is written and ticked off here, as the brief asks. `docs/PLAN_HARNESS.md` and `docs/PLAN_DURABLE.md` stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Starting point

Durable state is built (`docs/STATUS.md`): the claim agent is a LangGraph graph whose progress is saved in Supabase, a sign-off wakes it through the agent's service, and the queue agent (`create_agent` with a to-do list) hands it one claim at a time. One check from durable state is still open: a signed-off claim was paid 12 to 15 seconds after the sign-off, not within five. This brief asks for the same check under load.

This plan does five things:

- puts a dispatcher with no model in place of the queue agent, working up to N claims at once
- records the cost and time of every claim
- starts dispatches from the dashboard
- runs evaluations on copies of labelled claims
- adds a scoreboard

Where the brief and our build don't line up, I follow the brief's intent:

- **"The four parts in `docs/CODE_STANDARDS.md`" and "rules 10 and 13".** Our `CODE_STANDARDS.md` has 7 rules and doesn't list the agent's parts; `docs/TECH_STACK.md` does. The agent's parts go in `TECH_STACK.md`: the claim agent, the dispatcher, the checkpointer and the service, now that the queue agent goes. `CODE_STANDARDS.md` has nothing about runs or the queue agent to update. Your own uncommitted line 7 there stays as it is, uncommitted.
- **"The old to-do table".** Our to-do list is a column on `runs`, not a table. Seeding rebuilds `runs` without it.
- **"`e2e/run.spec.ts`".** Our equivalent is the run test in `e2e/dashboard.spec.ts`, which plays a run out through the API.

## Design in brief

### The dispatcher, in the lab's shape

`agent/dispatcher.py` builds the lab's graph with the lab's names:

```
START -> list_claims -> fan_out (one Send per claim) -> work_claim -> END
```

- **State:** `Dispatch` holds `run_id`, `claims` and `results: Annotated[list, operator.add]`, as in the lab.
- **`list_claims`:** asks the backend which claims the run is to work, and leaves out any claim the service is resuming after a sign-off. Code chooses the claims; there is no model.
- **`fan_out`:** returns one `Send("work_claim", {"claim_id": ..., "run_id": ...})` per claim.
- **`work_claim`:** calls the claim agent's single entry point, `main.work_claim(claim_id, run_id)`. If that sends the claim back to the queue after a first failure, it calls it once more, so the same dispatch tries the claim again. It returns `{"results": [{"claim_id", "line"}]}`.
- **Concurrency:** `dispatcher.invoke(..., {"max_concurrency": N})`, as in the lab's "Capping the swarm".
- **Saved progress:** the dispatcher has no checkpointer. Each claim keeps its own thread, as today, and the next dispatch finishes what a stopped one left, because claims in progress are listed first.

### Retries, as the brief describes

- **The worker's retries.** `work_claim` has `RetryPolicy(retry_on=(ModelRateLimitError, ModelTimeoutError), ...)`, from `langchain_core.exceptions`, which `langchain_openai` raises for a 429 and a timeout. The waits are 15, 30 and 60 seconds, enough to ride out a one-minute rate window.
- **Letting them through.** The harness function lets these two errors through without settling the claim. The retry then finds the claim in progress with its thread and carries it on from its last saved step, as the same attempt. That's safe because the backend never decides or pays a claim twice.
- **When the retries run out,** the node's `error_handler` (LangGraph 1.2's `add_node(..., error_handler=...)`, which receives a `NodeError`) records a step on the claim and returns a result line. The claim stays in progress for the next dispatch, and the dispatch carries on.
- **Any other error** fails the claim, as it does today: back to the queue the first time, left for a handler the second.
- **The claim agent's own retries are unchanged.** The model node still retries any error twice, after 2 and 4 seconds, so the worker's retry only starts after those.

### The harness function: the one place the dispatcher touches the claim agent

`work_claim(claim_id, run_id)` moves into `agent/main.py`, beside the graph, with `carry_on`, `report` and `failed` from `agent/queue_agent.py`. It replaces `run(claim_id, thread_id)` as the claim agent's one entry point, so later it can point at the agent in the cloud.

- **A claim in progress with a thread** is carried on; a waiting one is started on a new thread.
- **A run id** is passed in, or `None` for `uv run -m agent CLM-1001` and the service's resume after a sign-off.
- **The claim's work time** is measured around each piece of work and recorded with the run. A claim that waits at `signoff` ends its piece of work there, so the wait for a handler is never counted.
- **For an evaluation copy** that ends waiting for sign-off, its saved thread is deleted. The copy counts as finished and can't be signed off.

### Checkpointer and connections

- **A saver for each claim run.** `agent/checkpoint.py` keeps one cached `ConnectionPool` (at most 4 connections) per process and gives each claim run a new `PostgresSaver` on it. One shared saver would make 25 claim agents take turns on its lock. The tests keep a single cached `InMemorySaver`.
- **Waiting, not failing.** The pool's `timeout` and SQLAlchemy's `pool_timeout` rise from 30 seconds to 5 minutes, so a claim agent waits for a connection rather than failing.
- **The connection budget:** the backend 4 and the agent's service 4, so 8 at most, within the 12 the brief allows.

### Cost and time

- **The table:** a new `usage` table holds `run_id` (empty when there's no run), `claim_id`, `input_tokens`, `output_tokens`, `cost`, `seconds` and `created_at`.
- **The operation:** one backend operation, `POST /api/claims/{claim_id}/usage`, writes a row.
- **The model node** records each reply's tokens and OpenRouter's `response_metadata["token_usage"]["cost"]`, as the lab does.
- **The harness function** records each piece of work's seconds.
- **The run** is passed to the graph when it's built, not saved in its state, so a claim carried on by a later dispatch records with that dispatch. Failed attempts count too, because their rows are already written.

### Runs: dispatches and evaluations

- **The `runs` table** becomes `run_id`, `kind` (`dispatch` or `evaluation`), `concurrency` (N), `status` (`running`, `finished` or `stopped`), `set_name` and `tiny` (evaluations only), `model`, `reasoning_effort` (`low`, or `none` with `MODEL_NAME`), `started_at` and `finished_at`. The cap and the to-do list go.
- **One run at a time.** Creating a run while another is running is refused with a 409. That's the backend's guard; the service has its own lock.
- **`POST /api/runs/{run_id}/work`** takes the claims a run is to work and records them in `run_claims`, so the run panel shows all of them from the start:
  - for a dispatch: every queue claim in progress, then every waiting one, oldest submitted first
  - for an evaluation: its copies
- **The summary** is built from the records whenever the run is read:
  - how many claims were approved, declined and referred
  - each payout waiting for a sign-off, with its amount
  - each claim left for a handler or still in progress
  - the model cost and the time: the run's elapsed time, and the claims' work time added up
- **"Oldest submitted first".** `data/claims.json` isn't in submitted order. Seeding will put the queue in `submitted_on` order, file order breaking ties, so the queue page and the dispatch agree.

### Starting runs: dashboard -> backend -> agent's service

- **`backend/agent_service.py`** is the backend's client for the service:
  - `start_dispatch(n)`
  - `start_evaluation(n, set_name, tiny)`
  - `resume(claim_id)`, the sign-off call, moved from `claims.py`
- **What the backend's start operations answer:** they pass the service's 409 through, and answer 503 "The agent's service is not running" when it can't be reached. They write nothing first.
- **The agent's service:**
  - `POST /api/dispatches` and `POST /api/evaluations` answer 202 at once, or 409 while its lock is held. Then, in the background, the service creates the run through the backend, runs the dispatcher and finishes the run.
  - When it starts, it marks any run still running as stopped (`POST /api/runs/stop`), waiting for the backend if `npm run dev` hasn't started it yet.
  - It keeps the set of claims it's resuming, which the dispatcher skips.
- **The dashboard** reaches the service only through the backend, and the claim agent gets no tool for starting a run.

### Evaluations and the answer key

- **The answer key.** Seeding adds two tables that no claim operation reads:
  - `held_out_claims`: the held-out claims, out of the queue
  - `answers`: the set, the claim, the handlers' decision and payout, and the `tiny` flag, for both sets
- **The copies.** Creating an evaluation copies the set's claims (the queue's 25 from their seeded records, or the held-out claims), or just the five `tiny` ones, into `claims`:
  - each copy gets a new id, `{claim_id}-E{run_id}`, written into its record too
  - `copy_of` holds the original's id and `evaluation_id` the run's
- **Keeping copies apart.** The queue's list, its cards and a dispatch's work all leave out claims with an `evaluation_id`, and the sign-off refuses them. A copy's page shows that it's a copy and has no sign-off form.
- **Scoring.** `backend/scores.py` scores an evaluation from its own records with the lab's measures. A claim the agent didn't decide counts as a referral:
  - `decision_accuracy` and `accuracy` (within a dollar)
  - the cost of mistakes: a wrongful decline $1,500, a wrongful approval its payout, a needless referral $50, and a wrong amount the difference
  - the straight-through rate
  - model cost per claim, time per claim and the run's time
- **The agent's service never asks for the decisions.**

### Langfuse

Each claim keeps its session named after its thread. `thread_config` adds `langfuse_tags: ["run-<run_id>"]` to the metadata when there's a run, so a whole dispatch or evaluation can be found by its tag.

### The default model

`openai/gpt-6-luna` with `reasoning_effort="low"`, in place of DeepSeek V4.1 Flash. `MODEL_NAME` chooses another model, with no reasoning effort, and a run records that as `none`.

### What goes

- `agent/queue_agent.py`, its middleware and its tests
- `backend/instructions/queue.md`
- the to-do list: its endpoint, column, types and the e2e steps that use it
- `uv run -m agent` with no claim id, and `--cap`

`uv run -m agent CLM-1001` still works one claim, with no run. It also accepts several ids and works them one after another, each with no run. A batch now shows on the run panel through a dispatch from the dashboard.

## API

New and changed operations. Each has an `operation_id`, a one-line docstring and no optional inputs.

| Where | Operation | What it does |
|---|---|---|
| backend | `POST /api/dispatches` `start_dispatch` `{concurrency}` | asks the service to start a dispatch; 409 if a run is going, 503 if the service is down |
| backend | `POST /api/evaluations` `start_evaluation` `{concurrency, set_name, tiny}` | the same for an evaluation |
| backend | `GET /api/evaluations` `list_evaluations` | the scoreboard, newest first, with every measure |
| backend | `GET /api/evaluations/{run_id}` `get_evaluation` | an evaluation's claims, the handler's decision beside the agent's |
| backend | `POST /api/runs` `create_run` | creates a dispatch or an evaluation (with its copies); 409 if one is running. Used by the service |
| backend | `POST /api/runs/{run_id}/work` `take_run_claims` | the claims the run is to work, recorded on the run |
| backend | `POST /api/runs/{run_id}/finish` `finish_run` | marks the run finished |
| backend | `POST /api/runs/stop` `stop_runs` | marks every running run stopped |
| backend | `GET /api/runs/current` `get_current_run` | the latest dispatch, with its claims, summary, cost and time |
| backend | `POST /api/claims/{claim_id}/usage` `record_usage` | records tokens, cost and seconds with a run or none |
| backend | `POST /api/claims/{claim_id}/start` | `run_id` may now be null; the cap goes |
| backend | `PUT /api/runs/{run_id}/todos` | removed |
| service | `POST /api/dispatches`, `POST /api/evaluations` | answer 202 at once, or 409 while a run is going |

## Commands

- `npm run dev`: the backend, the agent's service and the dashboard, as today
- `npm run seed`: reseed Supabase, which also empties the scoreboard
- `uv run -m agent CLM-1001 [CLM-1002 ...]`: work named claims, with no run
- `npm run check`: every check, without `.env`

## Phases

The order is the brief's: the default model with cost and time, then the dispatcher, then starting it from the dashboard, then the evaluations and the scoreboard. The live runs on the real model are all in Phase 6, after one reseed.

### Phase 1: the default model, cost and time

This comes first because it changes nothing about how claims are worked. Everything after it can then show cost and time.

- [x] `model()` uses `openai/gpt-6-luna` with low reasoning effort by default; with `MODEL_NAME` it uses that model with no reasoning effort. Tests cover both
- [x] The `usage` table and `POST /api/claims/{claim_id}/usage`; a test records a row with a run and one with none
- [x] Test on a stub model that reports usage as OpenRouter does: each model call records its tokens and cost with the run it was made in
- [x] Test: a claim's work time is recorded with its run, and a claim held for sign-off, then resumed after a wait, records only the time it was working: a stand-in clock moves on during the wait and none of it is counted
- [x] Test: a failed attempt's usage stays with its run
- [x] `npm run check:python` passes, ruff and pyright included
- Note: the harness functions (`work_claim`, `carry_on` and their helpers) moved into `agent/main.py` in this phase rather than Phase 2, so work time and the run could be passed through once. `queue_agent.py` calls them until Phase 2 removes it

### Phase 2: the dispatcher in place of the queue agent

The heart of the brief: code instead of a model chooses the claims, and N claim agents work at once.

- [x] `agent/dispatcher.py` builds the lab's graph (`list_claims`, `fan_out` with `Send`, `work_claim`) with no model and no checkpointer, and `dispatch(run_id, n)` invokes it with `max_concurrency=n`
- [x] `main.work_claim(claim_id, run_id)` is the only call from the dispatcher into the claim agent; `agent/queue_agent.py`, `backend/instructions/queue.md`, the to-do list and `--cap` are gone
- [x] Runs are reshaped; `POST /api/runs/{run_id}/work` lists claims in progress first, then waiting ones oldest submitted first; seeding orders the queue by `submitted_on`, and on Supabase it locks only the tables that exist
- [x] Test: never more than N claims are worked at once (a stand-in claim agent counts how many are running, for N of 1, 3 and 25)
- [x] Test on a stub model that raises `ModelRateLimitError` once: the claim carries on from its saved step, with one attempt, one decision and one payment
- [x] Test: a claim that keeps hitting rate limits stays in progress with its thread, a step says so, and the other claims in the dispatch are finished
- [x] Test: a claim that fails with another error goes back to the queue and is tried once more in the same dispatch; one that fails twice is left for a handler, and the dispatch finishes
- [x] Test: a dispatch carries on a claim left in progress by an earlier one as the same attempt, on the same thread
- [x] Test: a dispatch skips a claim the service is resuming
- [x] Test: the run's summary is built from the records: the counts, each payout waiting for sign-off, each claim left for a handler or in progress, the model cost and the time
- [x] Test: each claim run gets its own saver on one shared pool (checked on a Postgres URL without connecting); the pool and the engine wait for a connection rather than fail
- [x] Test: each claim's trace config carries `langfuse_tags` with its run's id, and none without a run
- [x] Test: `uv run -m agent CLM-1001` works the claim with no run; `uv run -m agent` with no id prints the usage
- [x] `npm run check:python` passes
- Note: in LangGraph 1.2.12, a failure in a node with several `Send` tasks at once never reached the node's `error_handler`; the whole graph raised instead. It worked with a single `Send`. LangGraph 1.3.6 fixes this, so `langgraph>=1.3.6` is now a direct dependency (`uv add`), which moved LangChain from 1.4.2 to 1.7.1. LangGraph's types don't yet include handlers that take a `NodeError`, so the handler is passed with one `cast`, with a comment
- Note: the tests raise a new rate-limit error each time, as a provider does; one error object raised repeatedly collects LangGraph's notes on every pass

### Phase 3: starting a dispatch from the dashboard

This makes dispatches usable by handlers, through the service, as in the cloud later.

- [x] The service's `POST /api/dispatches` answers 202 and works the dispatch in the background; tests on stand-ins: a second start while one runs gets 409, the run is created through the backend with N, the model and the effort, and is finished at the end
- [x] Test: when the service starts, a run left running is marked stopped
- [x] `backend/agent_service.py`: test that the backend's `POST /api/dispatches` passes N to the service, passes a 409 through, and answers 503 when the service isn't running; the sign-off's call moves here and its tests still pass
- [x] The queue page has "Claim agents at once" (1 to 25, starting at 3) and "Start dispatch", with the refusal or "The agent's service is not running" shown; Vitest covers both
- [x] The run panel shows the dispatch's claims and where each stands, and when finished the summary, model cost and time; no to-do list. The instructions page shows the claim agent's instructions only. Vitest covers these
- [x] End-to-end: starting a dispatch on the dashboard reaches the stand-in service with the N chosen (the stand-in records it)
- [x] End-to-end: a dispatch played out through the API shows its claims and summary in the run panel, replacing the to-do test
- [x] Screenshots in light and dark mode, wide and phone width, look right; `npm run check` passes
- Note: the start form is a component of its own (`dashboard/src/StartForm.tsx`), which the scoreboard reuses. On a phone, the dispatch's table scrolls sideways inside its panel. Screenshots were taken on a scratch SQLite backend with a dispatch played out through the API, since `npm run dev` was stopped
- Note: the sign-off's end-to-end test starts its claim with no run, as only one run can be going at a time

### Phase 4: evaluations

This lets the team measure the agent without touching the queue.

- [x] Seeding stores the held-out claims and the handlers' decisions for both sets in tables of their own; test that no claim operation's response carries anything from them: `get_claim` on a copy has no handler's decision, payout, reason or calculation
- [x] Test: creating an evaluation makes copies with new ids, written into their records, for the whole set or its five `tiny` claims; the queue's list and counts are unchanged, and a dispatch never works a copy
- [x] Test on a stub model: an evaluation works its copies through the same dispatcher; a copy approved over the limit counts as finished, its saved thread is gone, and its sign-off is refused with a 409
- [x] Test: an evaluation records its set, N, the model and the effort, and each claim's decision, payout, reason, cost and time
- [x] Test: the measures match ones worked out by hand on a small set: a right approval, a wrong amount, a wrongful decline, a wrongful approval, a needless referral and an undecided claim
- [x] Test: an evaluation that was stopped partway shows as stopped
- [x] The service's `POST /api/evaluations` and the backend's, with the same 409 and 503 tests as a dispatch
- [x] `npm run check:python` passes
- Note: the earlier guard test, "no product code mentions `data/evals`", now allows `backend/seed.py` alone, since the brief has seeding store the answer key. The tests above check that nothing from it reaches a claim operation's response
- Note: the reseed locks `claims` first, as before, now that new tables sort before it

### Phase 5: the scoreboard

This is where the team sees the measures, without reading traces.

- [x] A Scoreboard page in the navigation: a form for the set (evaluation or held-out), "Only the five tiny claims", and N from 1 to 25, starting at 3; then the evaluations, newest first, with every measure
- [x] Each evaluation opens to its claims: the handler's decision and payout beside the agent's, the misses marked, each claim linked to its page; a copy's page shows it's a copy, with no sign-off form
- [x] Vitest covers the form, the list, a miss and a copy's page
- [x] End-to-end: starting an evaluation reaches the stand-in service with N, the set and `tiny`; and the scoreboard shows an evaluation the test plays out through the API, with its measures
- [x] Screenshots in light and dark mode, wide and phone width, look right; `npm run check` passes with `.env` moved out of the way
- Note: the scoreboard's dashboard tests are in `dashboard/src/Scoreboard.test.tsx`, because ESLint caps a file at 500 lines. The measures have cards of their own, so a long figure such as $6,250.00 fits

### Phase 6: the live runs and the documents

The brief's live checks, on the default model, after one `npm run seed`, with `npm run dev` running. The Playwright MCP server isn't connected in this session; if it's still missing I'll use a Playwright script, as before, and say so.

- Note, 24 December: the first N=25 dispatch on the session pooler (port 5432) filled its 15 connections. The backend lost 4 mid-request and the checkpointer was refused, so the claim agents waited. We moved to the transaction pooler (port 6543): no prepared statements in either pool, and 8 connections each. The same N=25 dispatch then used at most 6 real connections with no database errors, but OpenRouter's 20-a-minute limit on new accounts held 15 claims in progress after 4 tries each

- [x] A dispatch at N=3 from the dashboard is stopped partway with `kill -9` on every process listening on port 8002 (`lsof -ti tcp:8002`), which stops `npm run dev`. After `npm run dev` again, a dispatch at N=25 carries on the claims left in progress as the same attempts (same threads, attempts unchanged) and works the rest with 25 at once, as their start times show
- [ ] That run takes well under the sum of its claims' times. Claims worked from the start take about as long as at N=3, or I report where the time goes, keeping to 4 connections
- [ ] Claims held for sign-off wait; a sign-off on the dashboard is paid within five seconds
- [x] No claim fails for want of a connection, and through the Supabase MCP server `pg_stat_activity` shows no more than 12 connections whose user is postgres during the dispatch
- [ ] An evaluation of the evaluation set at N=25 and one of the held-out set's five `tiny` claims at N=5 appear on the scoreboard with every measure; the queue page's counts are the same before and after
- [ ] Through Langfuse's API, the N=25 dispatch's claims are found together by their tag
- [x] `docs/SPEC.md` (working the queue and what the team needs to see; Rules untouched), `docs/TECH_STACK.md`, `docs/PROCESS.md` (these runs replace the five-claim cap) and `docs/STATUS.md` describe the product as it now is
- [x] `npm run check` passes with `.env` moved out of the way
- Note: the dispatch at N=3 was killed with three claims in progress. They carried on with the same threads and 0 attempts, but in a dispatch at N=25 that OpenRouter's limit held to 7 finished claims; a dispatch at 5 finished the other 15 in 2 minutes. On the transaction pooler, at most 6 connections were open during the N=25 dispatch, with no database errors
- Note: run time against the sum of the claims' times isn't ticked, because the N=25 run measured OpenRouter's limit, not the swarm. At N=5, the 15 claims' working time was 6 minutes 16 seconds in a run of 2 minutes 3 seconds
- Note: sign-off to payment took about 5 seconds for CLM-1008 during a dispatch, and 10.5 seconds for CLM-1003 with nothing running. Not ticked
- Note: the evaluations ran at N=5, not 25, on the student's decision because of the rate limit: evaluation 4 (the evaluation set, 88% decision accuracy) and evaluation 5 (the five tiny held-out claims, 100%). The queue was the same before and after. Not ticked, as N=25 is still to run
- Note: the Langfuse check found no session or tag on the dispatcher's claims. Each claim's graph inherited the dispatcher node's run, and Langfuse sets a trace's session and tags only on a run with no parent. The claim's graph now runs in a fresh context, with a test. The check waits for a new dispatch, which the student will start from the dashboard
- Note: on the student's request, a running run's status is a green pill with a pulse, and the scoreboard's first column holds each evaluation's number, start, set, claim agents and model

## Risks to raise before Phase 6

- **OpenRouter's limit on new accounts.** You hit it in the lab today: GPT-6 Luna allows 20 requests a minute on a new account. A dispatch at N=25 makes around 200 model calls, so it would be held to about 10 minutes, and many claims could run out of retries and stay in progress for the next dispatch. The design handles that safely, but the timing checks would then measure the limit, not the swarm. Before Phase 6 it's worth checking whether the limit has lifted, or adding credit. Otherwise I'll run it and report what the limit did.
- **The sign-off within five seconds** was 12 to 15 seconds in durable state, and under a dispatch the resume shares the service's 4 connections with 25 claim agents. I'll measure it and report where the time goes rather than add connections.
- **The backend's 4 connections** are shared by 25 claim agents' calls and the dashboard's polling, so claims at N=25 may be slower than at N=3. The brief expects that report.

## Cost

Live model use is only in Phase 6, on GPT-6 Luna with low effort:

- the N=3 dispatch and the N=25 dispatch, 25 claims between them
- the evaluation set, 25 claims
- the five `tiny` held-out claims

That's about 55 claim runs, plus any carried on after a rate limit. The lab says its swarm costs a few cents a run. This time the run panel and the scoreboard will show the real cost, and I'll report it. Every test uses a stub model. Supabase and Langfuse stay on their free plans.
