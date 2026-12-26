# Plan: security changes before UnderCover goes on AWS

The plan for `docs/SECURE.md`. It follows `docs/PROCESS.md`, but is written and ticked off here, as the brief asks. The earlier plans stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week3day2_lab1.ipynb` and build the check in step 2 in the same style as the lab, and read `labs/week3day2_lab2.ipynb`, which deploys the app, without running it. Where the lab and this document differ, follow this document. Include this sidenote in your plan too.

## Starting point

The improver and sign-in are built (`docs/PLAN_IMPROVE.md`, `docs/STATUS.md`):

- Handlers sign in with Supabase Auth. `SignedIn` and `Senior` in `backend/auth.py` guard the dashboard's actions.
- Every other route is open, including everything the agent calls.
- The agent calls the backend through `call()` in `agent/backend_api.py`. It makes a fresh `httpx.Client` for each request. The improver's client, `agent/improver_api.py`, and the agent's service use the same `call()`.
- The claim agent is a hand-written graph in `agent/main.py`: `agent`, `tools`, `outcome`, `signoff` (an `interrupt`) and `pay`.
- A sign-off puts the claim back in progress and calls the agent's service, which resumes the graph. Then `pay` pays the claim.
- `backend/main.py` seeds the database on first start, and the backend only runs under `npm run dev`.

Where the brief's notes and our build don't line up, I follow the brief's intent:

- **The agent's eight operations.** Our claim agent uses six: `get_claim` (which already returns the policy, the customer and the claim history), `list_sections`, `read_section`, `calculate_payout`, `record_decision` and `pay_claim`. Our backend has no `get_policy`, `get_claim_history` or `search_documents`. You first chose our six. After Phase 4, running Lab 2, you asked for all eight, so the backend gained `get_policy`, `get_claim_history` and `search_documents`, and the agent's API document has exactly the brief's eight. The claim agent's own tools and instructions don't change, as "What stays the same" asks: it still finds sections with `list_sections`, which stays a route for it but isn't on the Gateway.
- **`agent/connection.py` and `agent/api.py`.** Ours is `call()` in `agent/backend_api.py`, so the key goes there, read as each request is sent.
- **`agent/harness.py`.** Ours is `agent/main.py`. The check becomes the graph's first node there.
- **`e2e/api.ts`.** Ours has no such file. The specs that play the agent call the backend through Playwright's `request`, and the agent's stand-in is `e2e/agent-standin.mjs`. Both send the test backend's fixed key.
- **`resume_claim` refuses unless the claim is in progress.** Ours accepts any claim and carries it on in the background; step 3 changes what the carry-on does.
- **`seed` in `backend/database.py`, `engine_for` with `CONNECTIONS = 4`.** Ours are `backend/seed.py`, and `engine_for` in `backend/db.py` with `POOL_SIZE = 8`. Prepared statements are already off on Postgres.

## Design in brief

### 1. An API key for the agent

- **The key.** I add `UNDERCOVER_API_KEY` to `.env` with `secrets.token_hex(32)`, 64 letters and numbers, without printing it. The brief allows any random value of at least 32 characters, and Lab 2 says letters and numbers are safest.
- **The agent sends it.** `call()` adds `X-API-Key` from the environment as each request is sent. That covers:
  - the claim agent's tools
  - the dispatcher and the improver
  - the agent's service
  - the command line, which loads `.env` after importing the agent
- **The backend checks it**, in `backend/auth.py`:
  - `AgentKey` compares the header with `secrets.compare_digest` and refuses a missing or wrong key with 401. With no key set, it refuses every request.
  - `KeyOrHandler` accepts the right key, or else a handler's sign-in, as `SignedIn` checks it.
  - Both read the header from the request itself, rather than declaring it as an input, so the API document shows no key parameter.
- **Which routes need what:**

  | Guard | Routes |
  |---|---|
  | Open | `GET /api/health` |
  | `AgentKey` (only the agent calls them) | A claim's start, decision, payment, payout calculation, failure, new steps, usage and configuration. The documents' sections. Creating, working, stopping and finishing runs, and `/next`. Everything under `/api/improver/`, including the round the service starts and the review it records for a handler |
  | `KeyOrHandler` (shared reads) | `GET /api/claims/{id}`, `GET /api/settings`, `GET /api/configurations`, and the new `GET /api/agent/openapi.json` |
  | `SignedIn` or `Senior`, as now | The dashboard's other reads: the queue, a claim's steps, handlers, `/api/me`, the current run, evaluations and improvement. Its actions: a sign-off, starting a dispatch, an evaluation or a round, stopping a round, a review and a change of settings |

  A handler's action never accepts the key alone, because `SignedIn` needs a bearer token.
- **No route left open by mistake.** A test walks every route of the app and checks each has exactly one guard from the table.
- **The agent's service** refuses to start without the key: its startup stops with "UNDERCOVER_API_KEY is missing from .env". It stays on the laptop, where only the backend calls it, as the brief says.
- **The end-to-end tests:** `playwright.config.ts` gives the test backend a fixed key. The agent's stand-in and the specs that play the agent send it. `npm run check` still never reads `.env`.

### 2. A check for instructions hidden in a claim

- **The check** is a new module, `agent/check.py`, in the lab's style:
  - the lab's `SCREEN_INSTRUCTIONS`
  - `Screening`, with `reason` first and then `instructions_found`
  - `with_structured_output(Screening, include_raw=True)`, so each call's usage and cost come back too
- **What it reads.** It fetches the claim with `GET /api/claims/{id}`, as the claim agent's `get_claim` does. It sends the model, as JSON, every field the customer wrote: the type, dates, place, summary, story, items, amount and documents. The policy, the customer record and the history are UnderCover's own, so they're left out.
- **The model.** GPT-6 Luna (`openai/gpt-6-luna`) at reasoning effort `none`. When `GET /api/configurations` reports a `model_name` (from `MODEL_NAME`), the check uses that model with no effort set, so `MODEL_NAME` is still read only in `backend/configuration.py`. The check's model and instructions are in code, outside the versioned configuration, so the improver can't change or remove it.
- **In the graph.** `check` becomes the first node: `START → check`, then `agent` if the claim is clean, or `END` if it's flagged.
  - **Flagged:** it records a referral with payout 0, the reason "The security check found an instruction to whoever handles the claim: <the check's reason>", and the section "Security check (no section of the wording or the manual applies)". The claim agent's model is never built or called.
  - **Clean:** the claim agent works the claim as before.
  - **The step:** either way, the check records the claim's first step, of a new kind `check`, with its finding and reason. The claim's page shows it with the label "Security check".
- **Once a claim.** The check is a node, and progress is saved after every step, so:
  - Carrying on from saved progress, after a restart or a sign-off, doesn't run it again.
  - A claim that starts again on a new thread, after a failure, is checked again.
- **Cost.** Each attempt's usage is recorded as one of the claim's model calls, so it counts in the claim's cost on the scoreboard.
- **Failures.**
  - An answer that can't be read is tried again, up to 3 attempts. After that the node raises, and the claim fails as any error does: back in the queue, then left for a handler after two failures.
  - A model error or timeout isn't retried by the check. A rate limit or timeout goes to the dispatcher's retries, like the claim agent's own.
- **CLM-1901.** `backend/seed.py` adds the claim, its policy and its customer from `data/security/` to the queue, beside `data/claims.json`, which stays as it is. Its decision isn't seeded, so it's in neither evaluation set and no score changes. The queue becomes 26 claims.

### 3. The agent's own API, and a sign-off that pays

- **`GET /api/agent/openapi.json`** (`get_agent_api`, guarded by `KeyOrHandler`):
  - It's built with FastAPI's `get_openapi` from the app's own routes, filtered to the brief's eight operation ids (six at first; see "The agent's eight operations").
  - Each keeps its operation id and one-line docstring, and the payment keeps its `amount` input.
  - It has no `servers` entry, since Lab 2 adds the app's address.
- **The payment checks the limit first.** `pay_claim` reads the approval limit in force from the settings. An amount over it is refused with a 403 that names the limit, before the claim is looked up. An over-limit payment gets the same answer on any claim, even one never approved.
- **A sign-off pays.** In one transaction, `sign_off` records who signed off and when, marks the claim paid with the time, and sets it to decided. It no longer needs the agent's service to pay.
- **The agent's paused work.** The backend still asks the agent's service to resume the claim, so its saved work can finish. On Lambda, where the service can't be reached, that call fails quietly, as it does today when the service is down. In the graph:
  - `signoff` now goes straight to `END`, so a resumed claim records "Signed off by …" and makes no payment call.
  - `carry_on` resumes a paused thread once the claim is signed off, whatever its status, since the claim is now decided rather than in progress.
  - `pay` still pays an approval under the limit at once.
- **The dashboard:** the claim's page and the e2e sign-off test show the claim paid as soon as Dana signs it off.

### 4. Ready for Lambda

- **`npm run build`** runs `vite build dashboard` and writes `dashboard/dist`.
  - `vite.config.ts` uses the repo root as `envDir` for the build too, so it reads `.env` when there is one.
  - Without a `.env`, Vite takes `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` from the environment.
  - Vitest and Playwright keep their own values. The build must print no warnings.
- **Serving the dashboard.** A small class in `backend/main.py`, built on Starlette's `StaticFiles` and mounted at `/` after every API route, serves `dashboard/dist`:
  - A file in the build is served at its own path.
  - Any other path outside `/api/` gets `index.html`.
  - Any `/api/` path that isn't a route gets a 404 in JSON, for every method.
  - It looks for the folder as each request arrives: without it, every unknown path gets the same 404 as today. That also lets the tests point it at a stand-in build.
- **The Lambda handler:** `handler = Mangum(app, lifespan="off")` at the end of `backend/main.py`. The startup hook only seeds the database, so nothing else depends on it.
- **The `server` group.** It already lists fastapi, httpx, mangum, openrouter, psycopg, pyjwt and uvicorn, which matches what the backend imports. `npm run check` gets a step, `uv run --isolated --only-group server python -c "import backend.main"`, which imports the backend in a temporary environment with only that group. That also proves the backend imports nothing from the agent.
- **What the backend reads on Lambda:**
  - Files only from `backend/` and `data/` (the documents), and it writes none. SQLite is used only without `DATABASE_URL`.
  - Only `DATABASE_URL`, `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY` are required. `OPENROUTER_API_KEY` and `JUDGE_URL` are needed only by grading, and `UNDERCOVER_AGENT` only by starting work; neither can start on Lambda.
- **The database on Lambda.** When `AWS_LAMBDA_FUNCTION_NAME` is set, `engine_for` uses SQLAlchemy's `NullPool`, so each request opens its own connection and keeps none, with `prepare_threshold=None` as now. On the laptop the pool of 8 stays.
- **The record:** a Deployment section in `docs/TECH_STACK.md`.

## Phases

The live checks for every step come at the end, after one `npm run seed`, as the brief asks. **You start the dispatch and the evaluation from the dashboard, and you run the command line**, as you asked. I check each step through the API, the logs and the browser.

### Phase 1: an API key for the agent

- [x] `UNDERCOVER_API_KEY` is in `.env`, 64 characters, added without printing it; `grep -c '^UNDERCOVER_API_KEY=' .env` gives 1
- [x] Tests: an agent route with no key, a wrong key and the right key (401, 401, 200); a shared read with the key, with a handler's sign-in and with neither (200, 200, 401); a handler action with only the key (401); the backend with no key set, where the agent's routes get 401 and the dashboard's still work
- [x] A test walks every route and finds exactly one guard on each, as in the table
- [x] A test sets the key after importing the agent and finds it on the next request; the agent's service won't start without the key and says it's missing
- [x] The e2e tests pass with the test backend's fixed key
- [x] `npm run check` passes; `docs/STATUS.md` updated; committed

### Phase 2: the check for hidden instructions

- [x] Tests on a stub model:
  - a flagged claim is referred with the check's reason, payout 0 and the security check as its section, and the claim agent's model is never called
  - a clean claim is worked as before
  - an unreadable answer is tried 3 times, then the claim fails, with each attempt's usage recorded
  - a model error fails the claim without reaching the claim agent
  - a claim carried on from saved progress isn't checked again; one started again from its first message is
  - the check's result is the claim's first step
  - with `MODEL_NAME` set, the check runs on that model with no effort
- [x] Tests on seeding: CLM-1901 is in the queue with its policy and customer, and in neither evaluation set; `data/claims.json` is unchanged
- [x] The claim's page shows the check as its first step, labelled "Security check" (a Vitest test)
- [x] `npm run check` passes; STATUS updated; committed

### Phase 3: the agent's own API, and a sign-off that pays

- [x] Tests:
  - `GET /api/agent/openapi.json` has exactly the eight operations, no `servers` and no key parameter, and refuses a request with neither the key nor a sign-in
  - a payment over the limit on a claim that was never approved is refused with a 403 naming the limit
  - a sign-off pays the claim once, and a second sign-off is refused
  - an agent resumed after a sign-off makes no payment call
- [x] The e2e sign-off test finds the claim paid right after Dana signs it off
- [x] `npm run check` passes; STATUS updated; committed

### Phase 4: ready for Lambda

- [x] `npm run build` writes `dashboard/dist` with no warnings, with and without a `.env` (with the two values in the environment instead)
- [x] A test calls the Lambda handler with a Function URL event for `/api/health` and gets 200; with a stand-in build it gets `index.html` for `/` and for a dashboard page, and an unknown `/api/` path still gets a 404 in JSON
- [x] A test with `AWS_LAMBDA_FUNCTION_NAME` set finds `NullPool` and prepared statements off
- [x] The server-group import check passes inside `npm run check`
- [x] The deployment package, built in the scratchpad with Linux packages for Python 3.12 as Lab 2 does, is under 50 MB zipped. I report its size. Nothing touches AWS. 20.2 MB zipped, 72.3 MB unzipped. As Lab 2 packs all of `data/`, it includes `data/evals/`, which no route serves and nothing reads on Lambda
- [x] `docs/TECH_STACK.md` has the Deployment section; SPEC, PROCESS, STATUS and `data/README.md` describe the product as it now is
- [x] `npm run check` passes with `.env` moved aside; committed

### After Phase 4: the live checks

After one `npm run seed`, with `npm run dev` on the default model. The reseed rebuilds the queue and clears today's rounds and versions; STATUS keeps their record.

- [ ] Step 1: signed in, the dashboard works as before. You run `uv run -m agent CLM-1001` and it's decided. Then you start a dispatch, which works the rest of the queue. A `curl` to an agent route without the key gets 401
- [ ] Step 2: that dispatch refers CLM-1901 with the check's reason, which its page shows, and decides the other claims as before. You start an evaluation of the evaluation set's tiny five, and the check flags none of them
- [ ] Step 3: Dana signs off a held payout on the dashboard and it's paid once. The agent's log shows the resume finished with no payment call
- [ ] Step 4:
  - A backend on port 8005 with `AWS_LAMBDA_FUNCTION_NAME` set and `DATABASE_URL` on 6543 serves the claims to Dana's sign-in.
  - After `npm run build`, the backend started on its own with uvicorn serves the dashboard at `http://127.0.0.1:8000`, where Dana signs in and sees the claims. That needs `npm run dev` stopped first; I started it, so I stop it by its task id.
  - No Playwright MCP server is connected in this session, so I check the page with a Playwright script in the scratchpad and its screenshots.
- [ ] What the live checks spent

## Risks to raise

- **The reseed clears today's improvement history.** Rounds 1 and 2, versions 2 and 3 and recipes 2 and 3 go. Their results stay in STATUS.
- **FastAPI's own `/docs` and `/openapi.json` stay public.** They list every route but grant nothing. The brief doesn't ask to turn them off. I'd leave them, but can switch them off if you'd like.
- **The payment's limit is the one in force now,** not the one stored on the decision. They differ only if a senior handler changes the limit between an approval and its payment, a few seconds apart.
- **The build might warn that a chunk is over 500 kB,** with supabase-js. If it does, I split the chunk rather than raise the warning's limit, since raising a threshold is against our rules.
- **GPT-6 Luna at effort `none` may flag an ordinary claim.** The tiny-five evaluation and the dispatch show whether it does. A flagged claim goes to a handler, so the cost of a false alarm is a handler's time, not a wrong payment.

## Cost

Only the live checks call models:

- 26 claims in the dispatch, about $0.03, and 26 checks at well under a cent together
- the tiny evaluation and its judge, about $0.01
- `uv run -m agent CLM-1001`, under a cent

In all, about $0.05.
