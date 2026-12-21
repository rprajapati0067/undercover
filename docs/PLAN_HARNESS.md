# Plan: the harness

The plan for `docs/HARNESS.md`. It follows `docs/PROCESS.md` and is ticked off here; `docs/PLAN.md` is not touched.

## Starting point

This branch is the hello-world skeleton (`docs/STATUS.md`): a health route, a one-tool agent and a one-page dashboard. The pilot that `docs/HARNESS.md` builds on is not here, so this plan builds the parts of it that the harness needs, in the harness's shape from the start, rather than building the pilot's design and then rewriting it:

- the records, seeded from `data/` (never `data/evals/`), and the claim lifecycle with the $1,000 sign-off rule enforced by the backend
- the dashboard's queue, claim and instructions pages

Everything else in the plan is what `docs/HARNESS.md` asks for.

## Design in brief

**Two agents, one framework.** Both are LangChain `create_agent` agents on OpenRouter; no other agent framework.

- The **queue agent** runs once per run. Its tools let it list waiting claims, write its to-do list, hand a claim to a subagent, and finish the run with a summary. It chooses the order.
- The **claim agent** is a subagent built fresh for each claim, on a new thread, with only that claim's instructions and tools. It reads the claim, looks up sections of the wording and the manual, decides and pays. The queue agent only ever sees its one-line report, so the queue agent's context grows by a line per claim, not by a whole claim's work.

**The backend is the source of truth and the safety net.** The agent reaches everything through the API. The rules that must hold even if the model misbehaves are enforced there, not in prompts:

- a claim can only be started from `waiting`, so no claim is worked twice at once
- a claim can only be decided once, and paid once, and only for its approved payout
- a payout over $1,000 cannot be paid until a handler signs off
- a run cannot start more distinct claims than its cap
- a run cannot finish while a waiting claim within its cap was not tried

**Recovery lives in one place.** The `work_claim` tool wraps the subagent: it starts the claim, runs the subagent, and if anything goes wrong (an exception, a timeout, or the subagent ending without a decision) it reports the failure to the backend, which puts the claim back to `waiting` on the first failure and leaves it for a handler on the second. The tool always returns a line, so one bad claim never stops the run. Provider errors and timeouts are retried first by LangChain's `ModelRetryMiddleware`, and failed backend calls by `ToolRetryMiddleware`, so only real failures count as attempts. A run also returns any claim left `in_progress` by a crashed earlier run to the queue as a failed attempt.

**Claim statuses:** `waiting`, `in_progress`, `awaiting_signoff`, `decided`, and the new `handler` (left for a handler after two failures). A decision of `refer` is a `decided` claim whose decision is refer.

**To-do items:** one per claim, with status `todo`, `in_progress`, `done` or `handler`. The queue agent writes the whole list through its `write_todos` tool, which stores it on the run; the dashboard polls it.

**Documents by section.** The backend splits `policy_wording.md` and `claims_manual.md` on their `##` headings. The claim agent lists the headings, then reads only the sections it needs. Every read is recorded as a `read` step on the claim, and the claim page lists them.

**Steps.** A middleware on the claim agent records every tool call, its result and the agent's final reply as steps on the claim, so the claim page shows the work step by step while it happens.

## API

Every operation has an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | Notes |
|---|---|---|
| `list_claims` | `GET /api/claims` | id, type, customer, amount, status, decision |
| `get_claim` | `GET /api/claims/{claim_id}` | the claim with its policy, plan, customer and claim history |
| `start_claim` | `POST /api/claims/{claim_id}/start` | body `run_id`; `waiting` to `in_progress`; 409 otherwise or over the run's cap |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | `decision`, `payout`, `reason`, `section`; only from `in_progress`; over $1,000 goes to `awaiting_signoff` |
| `pay_claim` | `POST /api/claims/{claim_id}/pay` | `amount`; 409 unless approved, signed off if needed, unpaid and the amount equals the payout |
| `sign_off` | `POST /api/claims/{claim_id}/signoff` | `handler_id`; the dashboard's button; releases and records the payment |
| `fail_claim` | `POST /api/claims/{claim_id}/fail` | `error`; first failure back to `waiting`, second to `handler` |
| `add_step` / `list_steps` | `POST`/`GET /api/claims/{claim_id}/steps` | `kind` (`tool`, `read`, `reply`, `error`), `text` |
| `list_sections` | `GET /api/documents/{document}/sections` | `document` is `wording` or `manual`; numbers and titles |
| `read_section` | `GET /api/documents/{document}/sections/{number}` | one section's text |
| `get_instructions` | `GET /api/instructions` | the queue agent's and the claim agent's instructions |
| `start_run` | `POST /api/runs` | `cap` (0 means no cap); recovers stuck claims |
| `set_todos` | `PUT /api/runs/{run_id}/todos` | replaces the run's list |
| `finish_run` | `POST /api/runs/{run_id}/finish` | `summary`; 409 naming any missed waiting claims within the cap |
| `get_current_run` | `GET /api/runs/current` | the latest run, its to-do list and summary |

The instructions live in the backend as `backend/instructions/queue.md` and `backend/instructions/claim.md`, so the agent reads them through the API as `docs/TECH_STACK.md` requires.

## Commands

- `uv run -m backend.seed`: rebuild the SQLite database from `data/` (reseed)
- `uv run -m agent`: work every waiting claim
- `uv run -m agent --cap 5`: a trial run capped at five claims
- `uv run -m agent CLM-1001`: work one named claim

## Phases

### Phase 1: records and the claim lifecycle

Builds the backend's data and the rules every later phase relies on. `backend/db.py` holds the SQLite schema (claims, policies, customers, plans, handlers, steps, runs). `backend/seed.py` loads `data/` without opening `data/evals/`. The claim routes enforce the lifecycle, so the rules hold whatever the agent does.

- [x] `uv run -m backend.seed` creates the database with 25 claims, all `waiting`
- [x] A test shows that no file under `data/evals/` is read by the seed and that no Python file in `backend/` or `agent/` mentions `evals`
- [x] `GET /api/claims/CLM-1001` returns the claim with its policy, plan, customer and claim history
- [x] Tests: `start_claim` moves `waiting` to `in_progress` and returns 409 for any other status
- [x] Tests: `record_decision` works only from `in_progress`, a second decision returns 409, and an approval over $1,000 goes to `awaiting_signoff`
- [x] Tests: `pay_claim` returns 409 before sign-off on a payout over $1,000, for a second payment, for a wrong amount and for a declined claim; `sign_off` then records the payment
- [x] Tests: `fail_claim` sends a claim back to `waiting` the first time and to `handler` the second
- [x] Tests: steps are stored and listed in order
- [x] Every route has an `operation_id`, a one-line docstring and no optional inputs, checked by a test over the OpenAPI schema
- [x] `npm run check:python` passes with coverage at least 80%

### Phase 2: documents, instructions, runs and the to-do list

Builds the backend side of the harness. Sections come from the `##` headings, so the agent can look things up without being handed whole documents. Runs carry the cap, the to-do list and the summary, and the backend enforces the cap and the check for missed claims.

- [x] `GET /api/documents/manual/sections` lists the manual's 14 sections and `GET /api/documents/wording/sections` the wording's 12
- [x] `GET /api/documents/manual/sections/9` returns "Repeat claims" and nothing else; an unknown section returns 404
- [x] `GET /api/instructions` returns the queue and claim instructions (placeholders until Phase 6)
- [x] Tests: `start_run` stores the cap and sends a claim left `in_progress` back through `fail_claim`
- [x] Tests: `start_claim` returns 409 once a run has started as many distinct claims as its cap, but still lets a claim already started in that run be retried
- [x] Tests: `set_todos` replaces the list and `get_current_run` returns it with each item's status
- [x] Tests: `finish_run` returns 409 naming the waiting claims when the run is under its cap and claims are still waiting, and succeeds once there are none or the cap is reached
- [x] `npm run check:python` passes

### Phase 3: the claim agent

Builds the subagent that works one claim from a clean start. Its tools are `get_claim`, `list_sections`, `read_section`, `record_decision` and `pay_claim`, each bound to its claim. A step-recording middleware posts every tool call and result, and `read_section` calls as `read` steps. `ModelRetryMiddleware` and `ToolRetryMiddleware` retry provider errors, timeouts and failed backend calls, and `ModelCallLimitMiddleware` stops a claim that loops. The default model becomes `deepseek/deepseek-v4.1-flash` with low reasoning effort, and `MODEL_NAME` still overrides it. The entry point `run(claim_id, thread_id)` keeps its signature.

- [x] Test on a stub model: the agent reads the claim, lists and reads two sections, records an approval and pays it, and the claim ends `decided` and paid
- [x] Test: each tool call is stored as a step on the claim, and each section read as a `read` step naming the document and section
- [x] Test: when the stub model tries to pay a payout over $1,000, the claim stays `awaiting_signoff`, unpaid, and the agent is told why
- [x] Test: a stub model that raises once and then succeeds is retried without a failed attempt
- [x] Test: `model()` uses `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, and `MODEL_NAME` when set
- [x] `npm run check:python` passes

### Phase 4: the queue agent

Builds the agent that runs the queue. Its tools are `list_waiting_claims`, `write_todos`, `work_claim` and `finish_run`. `work_claim` starts the claim, runs a fresh claim agent on a new thread, and returns one line: the decision and payout, or what went wrong and whether the claim went back in the queue or was left for a handler. The orchestration (the order, the list, retrying failed claims, the final summary) is the agent's; the guarantees are the tool's and the backend's. `agent/__main__.py` gives the three commands.

- [x] Test on stub models: a run writes a to-do list, works each claim through `work_claim`, updates the list as it goes and finishes with a summary stored on the run
- [x] Test: a run capped at 2 works 2 claims and the others stay `waiting`; a third `work_claim` is refused
- [x] Test: a claim whose subagent raises does not stop the run; the next claim is still worked
- [x] Test: a failed claim goes back to `waiting`, is tried again in the same run, and succeeds
- [x] Test: a claim that fails twice ends `handler` and its to-do item `handler`
- [x] Test: a subagent that ends without recording a decision counts as a failure
- [x] Test: when the queue agent tries to finish with a claim missed, `finish_run` names it, the agent works it, and then finishes
- [x] Test: `work_claim` on a claim already decided returns a line saying so and changes nothing
- [x] `uv run -m agent --help` shows the claim id and `--cap` arguments
- [x] `npm run check:python` passes

### Phase 5: the dashboard

Builds the three pages in the brand's look, with hash routing to keep it small. The queue page shows each claim's status and, beside it, the current run's to-do list and summary, polling every two seconds. The claim page shows the claim, the decision with its reasons and section, the sections read, the steps as they arrive and a sign-off button when a payout waits. The instructions page shows both sets of instructions, read only.

- [x] Vitest: the queue page shows claims with each of the five statuses, and the to-do list with each item status
- [x] Vitest: the claim page shows the decision, the reasons, the sections read and the steps, and a sign-off button only for `awaiting_signoff`
- [x] Vitest: the instructions page shows the queue and claim instructions with no way to edit them
- [x] Playwright: on a freshly seeded test database, the queue lists 25 waiting claims, a claim page opens, and the instructions page shows both sets
- [x] Playwright: a run's to-do list, set through the API, appears on the queue page and updates when an item changes
- [x] Checked in the browser in light and dark mode and at phone width (screenshots taken with a Playwright script, as the Playwright MCP server was not available in this session)
- [x] `npm run check` passes

### Phase 6: the instructions, the documents and a live trial

Writes the real instructions from `policy_wording.md` and `claims_manual.md` alone, never from `data/evals/`. The queue instructions say how to plan the list, keep it current, retry claims that went back in the queue and check for missed claims before finishing. The claim instructions say how to look up sections, decide, work out the payout and pay. Then the documents are brought up to date and the trial is run.

- [x] `GET /api/instructions` returns the finished queue and claim instructions
- [x] `docs/SPEC.md` moves the claims manual out of "Not for now" and adds the to-do list, the sections read and the `handler` status to what the team sees
- [x] `docs/TECH_STACK.md` names the queue agent and claim subagent, the middleware and the default model `deepseek/deepseek-v4.1-flash`
- [x] `docs/STATUS.md` describes the product as built, with the four commands above and `npm run dev`
- [x] After `uv run -m backend.seed`, `uv run -m agent --cap 5` on the default model works five claims and prints a summary; the other 20 stay `waiting`. On 2026-12-21: CLM-1004 approved and paid $186.00, CLM-1013 declined, CLM-1019, CLM-1023 and CLM-1025 referred. The summary miscounted CLM-1013 as a referral
- [x] In the browser, during that run, the to-do list fills in and is ticked off, each worked claim shows its steps and the sections read, and no claim is left `in_progress`
- [x] `npm run check` passes

## Cost

The only live model use is Phase 6's trial: one run, reseeded first and capped at five claims, on DeepSeek V4.1 Flash. Every test uses a stub model.
