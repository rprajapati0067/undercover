# Plan: an improver for the claim agent, and handlers who sign in

The plan for `docs/IMPROVE.md`. It follows `docs/PROCESS.md`, but is written and ticked off here, as the brief asks. The earlier plans stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week2day5.ipynb` and build the judge, the configuration's versions and the improver in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Why this build comes now

`docs/SECURE.md` (Week 3 Day 2) is in `docs/`, but it assumes this build is done: shared reads need "the key or a signed-in handler", handler actions refuse the key alone, and the improver's service records rounds and reviews. We agreed to build IMPROVE first and plan SECURE afterwards. Nothing in this plan builds anything SECURE asks for. The agent's calls to the backend stay open until then, as this brief says.

## Starting point

The swarm is built (`docs/STATUS.md`):

- A dispatcher (`agent/dispatcher.py`) works runs with up to N claim agents at once.
- Evaluations work copies of labelled claims and are scored on the scoreboard.
- The agent's service (`agent/service.py`) starts runs one at a time, guarded by a `threading.Lock`.
- There is no sign-in. SPEC.md says "No sign-in". A sign-off picks a handler from a list.
- The claim agent reads its instructions from `GET /api/instructions` (`backend/instructions/claim.md`). The model comes from `MODEL_NAME` or GPT-6 Luna at low effort (`agent/main.py`, `model_settings`).
- The approval limit is read from the `company` record seeded from `data/company.json`.

Where the brief's notes and our build don't line up, I follow the brief's intent:

- **`agent/api.py`, `test_the_agent_cant_read_the_scoreboard`.** Our claim agent's client is `agent/backend_api.py`, one generic `call(method, path)`. The improver gets its own client module, `agent/improver_api.py`, with a named function for each of its calls. A new test runs the claim agent on a stub model against a test backend and checks that nothing it calls is under `/api/evaluations`, `/api/rounds`, `/api/improvement` or `/api/configurations` beyond its own version.
- **`handler_decisions`.** Ours is the `answers` table, holding the decision, the payout and `tiny`. Seeding adds `reason` and `reference` from `data/evals/`, which the brief allows me to open for this change.
- **`SignOffForm.tsx`.** Our sign-off is in `ClaimPage.tsx`, with a handler list. It gives way to the signed-in handler.
- **`CODE_STANDARDS.md` rules 7, 13 and 14.** Ours has 6 committed rules, plus your own uncommitted line 7, which stays as it is. As in the swarm plan, the agent's parts and their clients go in `docs/TECH_STACK.md`. The improver's instructions are written as goals around the recipe, as rule 14 intends.
- **`data/handlers.json`** already has each handler's email. Seeding keeps it in the handler records, and the backend looks handlers up by it.

## Before implementing: your setup from the end of the lab

The lab's "Setting up for the product" section needs doing in your Supabase and OpenRouter accounts. Your `.env` doesn't have these yet:

1. Add the three handlers as users in Supabase Auth with one password, and turn off "Allow new users to sign up".
2. Add three lines to `.env`: `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` and `HANDLER_PASSWORD`.
3. Set a credit limit on your OpenRouter key, such as $5.

The lab's cell 79 checks the first two. Phases 1 to 5 build and test without them, because the tests use stand-ins. The live checks in Phase 1 and Phase 6 need them.

## Design in brief

### 1. Sign-in

- **The dashboard** uses `@supabase/supabase-js` with `signInWithPassword`. Its client (`dashboard/src/supabase.ts`) reads `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` once.
  - Without a session, every page shows the sign-in form. There is no sign-up.
  - The header shows the signed-in handler's name and role, with a Sign out button.
  - `api.ts` sends `Authorization: Bearer <access token>` on every request, so every action carries it.
- **Vite** gets `envDir: ".."` for `npm run dev` only, by making `vite.config.ts` a function of the command. Vitest and Playwright set their own values.
- **The backend** gets a new module, `backend/auth.py`:
  - `PyJWKClient` on `{VITE_SUPABASE_URL}/auth/v1/.well-known/jwks.json`, made once.
  - `jwt.decode` with the key's algorithm and the audience `authenticated`.
  - The handler is found by the token's email.
  - Two dependencies:
    - `SignedIn` refuses a missing, invalid or unknown sign-in with 401.
    - `Senior` is a signed-in handler with `can_approve_over_limit`, and refuses anyone else with a 403 that says why.
  - `GET /api/me` (`get_signed_in_handler`) returns the handler for the header and for what each page lets them do.
  - Added with `uv add "pyjwt[crypto]"`. No Supabase secret is needed.
- **Which routes need what:**
  - `SignedIn`: starting a dispatch or an evaluation.
  - `Senior`: signing off over the limit, starting or stopping a round, approving or rejecting a proposal, and changing a setting.
  - A sign-off records the signed-in handler. Its body no longer takes `handler_id`.
  - Reads and the agent's service's writes (`/api/runs`, the claim lifecycle, rounds' records) stay open until SECURE.
- **`data/handlers.json`:** Marcus Oyelaran and Priya Raman get `can_approve_over_limit: false`.
- **The end-to-end tests** get an Auth stand-in, `e2e/auth-standin.mjs` on port 8004, built on `node:crypto` with no new package:
  - It makes an ES256 key pair at start and serves its public key at `/auth/v1/.well-known/jwks.json`.
  - At `/auth/v1/token?grant_type=password` it signs a token for the three handlers' emails with a test password, in the shape supabase-js expects (`access_token`, `refresh_token`, `expires_in` and `user`).
  - It answers the browser's CORS preflight.
  - Each spec signs in through a helper in `e2e/signin.ts`.

### 2. The configuration's versions, and the settings

New tables, all rebuilt by `npm run seed`:

| Table | Holds |
|---|---|
| `configurations` | `version`, `instructions`, `model`, `reasoning_effort`, `reason`, `proposed_by` ("seed" or "improver"), `round_id`, `approved_by`, `approved_at`, `created_at` |
| `recipes` | `version`, `recipe`, `reason`, `proposed_by`, `round_id`, `approved_by`, `approved_at`, `created_at` |
| `settings` | one row per change: `settings_id`, `data` (JSON of every setting), `changed_by`, `changed_at`. The newest row is the current settings |
| `current` | one row naming the current configuration version |

- **Seeding** makes version 1 of each and the first settings:
  - **The configuration:** `backend/instructions/claim.md` with `openai/gpt-6-luna` at `low`.
  - **The recipe:** the lab's first recipe, in a new `backend/instructions/recipe.md`.
  - **The settings:** the approval limit from `data/company.json`. Everything else comes from a new `data/improvement.json`, with the lab's values:
    - objectives: accuracy 0.6 and grade 1.0
    - noise and tolerance, as in the lab
    - spending limit per round: $0.50
    - claim agents at once: 25
  - **The models allowed** go in a new `data/models.json`, with numeric prices in dollars per million input and output tokens. They are read from the file and never changed on the page.
- **`MODEL_NAME`** is read in one place, `backend/configuration.py`. With it set, the models allowed are that one model at effort `default` and price 0. A version's effective model is that model. The agent gets the model from the run or the version it's given, so it no longer reads `MODEL_NAME` itself.
- **Runs record their version:** a `version` column on `runs`, which replaces the run's `model` and `reasoning_effort` as the source of truth. Those two stay on the run as recorded, effort `default` where none is set.
  - A dispatch, and an evaluation started on the Scoreboard, use the current version.
  - A round's evaluation uses the version under test.
  - The claim agent fetches its version with `GET /api/configurations/{version}` (`get_configuration`), which holds the instructions, model and effort and no scores.
  - Its graph and tools are unchanged. Only where the system prompt and the model come from changes.
  - A claim carried on after a sign-off uses its run's version. `uv run -m agent CLM-1001` uses the current one.
- **The approval limit as a setting:** `record_decision` stores the limit in force on the claim (a new `approval_limit` column), and `pay_claim` checks against that. A new limit then applies only to decisions recorded after it.
- **The diff:** `backend/diff.py` builds one diff with `difflib`, as the lab's `show_changed_lines` does, returned as lines marked added, removed or unchanged. It serves both versions and recipes.

### 3. The judge

- **`backend/judge.py`** holds Jev (`typesafe/jev-1.13`), the lab's rubric and three questions, and the one call to OpenRouter's Decisions endpoint through the `openrouter` package:
  - `timeout_ms=10_000` and the SDK's retries turned off.
  - `server_url` from the environment, read once in that module: `JUDGE_URL`, defaulting to `https://openrouter.ai`. I'll confirm in Phase 3 the exact base the SDK expects.
- **The state** is the handler's decision, reason and reference beside the agent's decision, reason and section.
- **The answer:**
  - The grade is Jev's `score`.
  - The letter is the level with the highest probability, never the score rounded.
  - `same_grounds` and `same_section` are kept as probabilities and shown as yes or no at 0.5.
  - The judge's cost comes from `usage.cost` in its response.
- **When it runs:** `finish_run` grades an evaluation's claims in parallel with a thread pool, before marking the run finished, so it stays under 20 seconds. That is well inside the agent's 30 s wait.
  - A claim the agent didn't decide gets an F (0) without a call.
  - A claim whose call failed or timed out is "not graded" and left out of the average.
  - With `MODEL_NAME` set, the judge isn't called and every claim is not graded.
- **Where grades are kept:** a new `grades` table (`claim_id`, `run_id`, `grade`, `letter`, `same_grounds`, `same_section`, `cost`). The judge's cost stays apart from the claim agent's.
- **On the dashboard:**
  - The scoreboard's measures add `grade`, the average of graded claims, or none.
  - The scoreboard gets a Grade column.
  - An evaluation's page shows each claim's letter, score, same grounds and same section.
- **Tests and end-to-end:** tests swap the module's one call for a stub. The end-to-end tests point `JUDGE_URL` at a judge stand-in, a small handler added to `e2e/auth-standin.mjs`'s server under its own path, so one process stands in for both outside services.

### 4. The improver

**Backend: `backend/improvement.py`**

- A `rounds` table:
  - who started it and when
  - its stage
  - its thread id
  - the recipe version it followed
  - a snapshot of the settings when it started
  - the version tried
  - the improver's reason
  - held-out scores before and after
  - the verdict and why
  - the proposal waiting, if any
  - a log of each approval or rejection, with who, when and the reason
  - finished or stopped, and when
- **Stages:** first evaluations (n of 3), improver working, change waiting for approval, evaluations (n of 3), verdict, recipe waiting for approval, finished, stopped.
- **Costs:** `runs` gets a `round_id`, and `usage` gets a `round_id` for the improver's own calls. A round's cost is its improver calls, plus the claim agents' and the judge's costs on its evaluations.
- **A version's scores** are the averages of the whole-set evaluations that rounds ran on it, per set. The scoreboard's own evaluations don't count.
- **The rule** is the lab's `compare` and `keep_or_roll_back`, applied by the backend to the average of the new version's held-out runs against the current version's held-out scores:
  - Cost and time are compared as fractions of the old value, and accuracy and the grade as differences.
  - A version with no grade, whose evaluations were stopped, or that the round couldn't afford, is rolled back.
  - A kept version becomes current.
- **The improver's view, `GET /api/rounds/{id}/results`:** the lab's `read_results`:
  - the current version
  - its scores on both sets
  - from its latest evaluation-set run: the wrong claims and the five right ones with the lowest grades, each with the handler's decision and reason beside the agent's, and the judge's grade and two checks
  - the earlier rounds
  - the objectives, noise, tolerance and rule
  - what's left of the round's limit
  - the models allowed

  From the held-out set it has the scores only.
- **The estimate:** an evaluation's claims, times the highest cost per claim seen so far for its model. A model with no runs yet uses the current model's, scaled by the larger of the price ratios. The backend refuses an evaluation over what's left of the limit.
- **Stopping:** a stopped round refuses everything recorded for it (409). Before each claim, the dispatcher asks the backend whether the run may start another, which is refused once the round is stopped or has spent its limit. An evaluation that skipped claims finishes as "stopped".

**Agent: `agent/improver.py`, a sixth part**

- **The agent** is the lab's `make_improver`: `create_agent` on GPT-6 Luna at medium effort, with:
  - `parallel_tool_calls=False` in its model settings
  - `ModelCallLimitMiddleware` capping its model calls per round, at the claim agent's 30
  - `HumanInTheLoopMiddleware` on `propose_change` and `propose_recipe`
  - a middleware ahead of it that sends a proposal outside the models allowed straight back to the improver with the reason, so no handler sees it
  - a `PostgresSaver` of its own on the checkpointer's pool, with `durability="sync"`, and a new thread id per round
  - in memory without `DATABASE_URL`
- **Its instructions** are written as goals around the recipe. They say:
  - what the claim agent works from: its instructions with the policy wording and the claims manual, the claim, the policy and the customer's earlier claims, and its tools for searching and reading sections and working out payouts
  - that a change never names a claim
- **Its four tools** keep the lab's names and reach the backend through `agent/improver_api.py`:
  - `read_results`
  - `propose_change`, which on approval saves the new version with the approving handler
  - `run_evaluation`, which:
    - checks the estimate
    - runs the new version once on the evaluation set and twice on the held-out set, through the dispatcher, in a fresh `contextvars.Context` as the harness does, with the round's claim agents at once
    - asks the backend for the verdict
  - `propose_recipe`
- **The service's new routes** are called only by the backend:
  - `POST /api/rounds`: start, with the handler.
  - `POST /api/rounds/{id}/review`: approve or reject, with the handler and a reason. The service records the review with the backend, then resumes the improver with `Command(resume={"decisions": [...]})`. A rejection's message carries the reason.
  - `POST /api/rounds/{id}/stop`.
- **A round's first stretch** runs the first evaluations if the current version lacks one on the evaluation set and two on the held-out set, then the improver.
- **The one-run rule:**
  - The service's lock is held by a round's stretch of work, and its evaluations run inside that stretch, so they are never refused because of it.
  - A refusal names what's running, for example "A dispatch is running" or "Round 2 is running".
  - While a round waits for a handler, the lock is free.
  - An approval refused while a dispatch runs records nothing.
- **A restart** stops a round that was working. A round waiting for approval keeps waiting.
- **Langfuse:** the improver's traces go in a session named after the round, and the claims of its evaluations are tagged `round-<id>` as well as `run-<id>`.

**The backend's side of a handler's action:** start, stop, approve and reject go from the dashboard to the backend (`Senior`). The backend passes them to the service with the handler, as it does a start, and passes on its refusal. It records nothing of its own. The service records each decision before it resumes the improver.

### 5. The dashboard

- **New pages:**
  - **Configuration** replaces Instructions. It shows the current version, every version with its held-out scores, who proposed and approved it and why, and a diff against the version before.
  - **Improvement** shows:
    - start and stop
    - the current round's stage as it happens
    - a proposal waiting for approval, with the instructions diff and the model and effort before and after, plus Approve and Reject with a reason
    - the rounds, newest first, with scores before and after, the verdict and the cost
    - an SVG chart of held-out accuracy and grade for each version tried
    - the recipe's versions with the same diff view
  - **Settings** has a form for a senior handler and a read-only view, with the reason, for anyone else. It also lists the models allowed and has the appearance switch (light, dark, system), kept in `localStorage` and set as a `data-theme` attribute alongside `prefers-color-scheme`.
- **Shared parts:**
  - `PageHeader`: a title and a line on what the page is for.
  - `DiffView`.
  - `ConfirmDialog`: a native `<dialog>`, before any action that changes the agent or a setting.
  - `StatusPill`: generalizing `RunStatus`.
  - Loading, empty and error states that say what to do next.
- **The existing pages** get the same header, spacing, aligned tables with right-aligned numbers and units, and matching buttons. Nothing about how they work changes.
- **What a handler without rights sees:** a page that says what they can't do and why, for example on a held payout: "Only a handler who can approve payouts over $1,000 can sign off."

## API

New or changed operations. Each has an `operation_id`, a one-line docstring and no optional inputs.

| Route | operation_id | Who |
|---|---|---|
| `GET /api/me` | `get_signed_in_handler` | signed in |
| `POST /api/claims/{id}/signoff` | `sign_off` (no body) | senior |
| `POST /api/dispatches`, `POST /api/evaluations` | as now | signed in |
| `GET /api/configurations` | `list_configurations` (versions with held-out scores and diffs) | open read |
| `GET /api/claims/{id}/configuration` | `get_claim_configuration` (the claim's version, no scores) | open read |
| `GET /api/settings`, `PUT /api/settings` | `get_settings`, `change_settings` | read open, change senior |
| `GET /api/improvement` | `get_improvement` (current round, rounds, chart, recipes) | open read |
| `POST /api/rounds`, `POST /api/rounds/{id}/stop`, `POST /api/rounds/{id}/review` | `start_round`, `stop_round`, `review_proposal` | senior |
| `GET /api/rounds/{id}/results` | `read_results` | the improver |
| `PUT /api/rounds/{id}/stage`, `POST .../proposal`, `.../reviews`, `.../versions`, `.../recipes`, `.../usage`, `.../evaluations`, `.../verdict` | the service's records | the service |
| `GET /api/runs/{id}/next` | `may_start_claim` | the dispatcher |

## Commands

No new commands. `npm run dev`, `npm run seed` and `npm run check` work as now. The dev script for the dashboard picks up `.env` from the repo root through `envDir`.

## Phases

### Phase 1: handlers sign in

- [x] `data/handlers.json`: Marcus and Priya can't approve over the limit; seeding keeps each email
- [x] `backend/auth.py` with `SignedIn` and `Senior`; `GET /api/me`; the dispatch, evaluation and sign-off routes check the handler; a sign-off records the signed-in handler
- [x] Tests: every handler action refused with no token, a bad token, a token signed by another key, an expired one and an unknown email (401); a sign-off over the limit refused for Marcus (403); a sign-off records Dana from her token. Tokens are signed in the tests with a key of their own, and the JWKS client is pointed at it
- [x] Dashboard: the sign-in form, the session, the header with name and Sign out, and the token on every request; the sign-off uses the signed-in handler, and Marcus sees why he can't sign off
- [x] Vitest: the sign-in form, sign out, and the sign-off shown or explained by role
- [x] `e2e/auth-standin.mjs`; every spec signs in; `npm run check` green with `.env` moved aside
- [x] Live, once your setup is done: with `npm run dev`, signing in as Dana through the Playwright MCP server shows her name in the header, and `curl -X POST /api/dispatches` with no token gets 401. Done on 26 December with real Supabase tokens through the API (there's no Playwright MCP server in this session): all three handlers sign in, `/api/me` gives Dana as a Senior Claims Handler who can approve over the limit, a dispatch with no token gets 401, and Marcus gets 403 changing a setting or starting a round. You sign in on the dashboard yourself for the rounds

### Phase 2: the configuration's versions and the Settings page

- [x] Tables `configurations`, `recipes`, `settings` and `current`, seeded with version 1, recipe 1 and the first settings; `data/improvement.json` and `data/models.json`; `MODEL_NAME` read only in `backend/configuration.py`
- [x] Runs record their version; the claim agent builds its prompt and model from its run's version through `get_claim_configuration` (`GET /api/claims/{id}/configuration`: its run's version, or the current one), in place of a `get_configuration` by version, since the claim knows its run
- [x] The approval limit is a setting, stored on each decision
- [x] Tests:
  - a dispatch and an evaluation record their version
  - the claim agent works with a version's instructions and model on a stub model
  - a new approval limit applies to the next decision and not to one already recorded
  - a settings change by Marcus is refused (403), and by Dana is recorded with who and when
  - with `MODEL_NAME` set, it is the only model allowed, at `default` and price 0
- [x] The Configuration page replaces Instructions; the Settings page with the form, the read-only view, the models allowed and the appearance switch; the confirmation dialog before a change; Vitest for each
- [x] End-to-end: change a setting as Dana and see it, and switch the theme

### Phase 3: the judge

- [x] `answers` gains `reason` and `reference` from `data/evals/`; `backend/judge.py` with one call; the `grades` table; grading in parallel in `finish_run` for evaluations
- [x] Tests on a stub judge:
  - the letter is the most likely level even when the score rounds otherwise
  - an undecided claim gets F with no call
  - a claim the judge failed on is not graded and left out of the average
  - the judge's cost is recorded apart from the claim agent's
  - finishing with a slow judge stays under 20 s, because the calls run in parallel
  - with `MODEL_NAME` set, no call is made
- [x] The scoreboard's Grade column and the evaluation page's grade, letter and two checks; Vitest; the end-to-end judge stand-in
- [x] One live check of the call's shape: grade the lab's four CLM-1001 rationales (cell 14) through `backend/judge.py` and see the same order of grades as the lab. Done: handler's reason B (1.75), a different claim's F (0.00), vague C (0.81), clearer than the handler A (2.28), the lab's order, for $0.00011 with the origin `https://openrouter.ai` as `server_url`

### Phase 4: the improver, backend and agent

- [x] `backend/improvement.py`: rounds, the view, version scores from rounds' whole-set evaluations only, the estimate, the rule (in `backend/rule.py`), stopping, and the spending limit checked before each claim. As built:
  - the service's records sit under `/api/improver/rounds/{id}/...`, apart from the handlers' `/api/rounds/...`
  - the improver's own calls go in a `round_usage` table rather than a `round_id` on `usage`, which is keyed by claim
  - the spending check answers go or no-go rather than refusing with a 409, so rolling the version back isn't undone with the refusal
- [x] `agent/improver.py` and `agent/improver_api.py`; the service's round routes; the lock held for a round's stretch; a restart stops a working round and keeps a waiting one, through the same `POST /api/runs/stop` the service already calls at start. The lock's refusal says "A dispatch, evaluation or round is already running" rather than naming which
- [x] The Configuration page shows each version's held-out scores
- [x] Tests on a stub model, with the improver scripted through its tool calls (`backend/tests/test_improvement.py`, `agent/tests/test_improver.py`):
  - a version kept, and one rolled back, by the rule, with measures worked out by hand (cost and time as fractions, accuracy and grade as differences); a version with no grade rolled back
  - a version's scores count only the whole-set evaluations its rounds ran
  - the improver's view holds nothing from the held-out set but its scores
  - a proposal changes nothing until approved; a rejection's reason reaches the improver; a proposal outside the models allowed goes back to the improver without an interrupt; an approval refused while a dispatch runs records nothing
  - an evaluation refused over the round's limit; one cut short by the limit shows as stopped and its version is rolled back
  - a stopped round leaves the current version as it was; a round keeps its settings when they change
  - the claim agent still can't reach the scores or the handlers' decisions
  - a round in which the improver proposes nothing finishes with no version tried
- [x] The improver's traces in one Langfuse session per round, and its claims tagged with the round (unit test on the config, as for runs)

### Phase 5: the Improvement page

- [x] Start and stop with confirmation; the stage as it happens; a proposal with its diff and model and effort before and after; Approve, and Reject with a reason; a non-senior handler sees why they can't
- [x] The rounds newest first with scores before and after, verdict and cost; the SVG chart; the recipe's versions with the diff
- [x] Vitest for each state: no round, first evaluations 2 of 3, waiting for approval, finished, stopped
- [x] End-to-end: the test plays a round out through the API as the service would, records a proposal, and Dana approves it on the page; the agent stand-in records the approval with Dana's handler id. The stand-in also records the start of a round, which the test checks first

### Phase 6: the look of the whole dashboard, the live runs and the documents

- [x] `PageHeader`, navigation that shows where you are, aligned tables, matching buttons, and loading, empty and error states on every page, in both modes, on a laptop screen. Nothing on the existing pages changes how it works, and the existing tests still pass
- [x] Screenshots of every page in light and dark mode. A fresh subagent reviews them once, as a senior product designer would, against `docs/BRAND.md` and point 8, and I fix what it finds. Fixed: the header aligned with the page, the current page underlined, every field themed alike with numbers in mono, removed diff lines without a strike-through, statuses as pills everywhere (a finished run in Cerulean), numbers right-aligned in every table, a first version shown as plain text rather than all added. The running run keeps its pulsing green, as you asked for in the swarm build
- [x] `npm run check` green with `.env` moved aside
- [ ] Live, after one `npm run seed`, with `npm run dev` and the default model. **You start the rounds and the dispatch from the dashboard**, as you asked; I check each step through the Playwright MCP server and the API:
  - [x] Signed in as Dana, two rounds from the Improvement page: reject the first proposal with a reason, then approve the next and the rest. Each round shows as it happens; afterwards the rounds show scores before and after, verdict and cost; the Configuration page shows the versions and diffs; each round's improver traces are in one Langfuse session. Done on 26 December, checked through the API, as there's no Playwright MCP server in this session; you watched the pages. Round 1: version 2 rolled back, recipe 2 approved, $0.180. Round 2: version 3 rolled back, the first recipe rejected for running its steps into one line, recipe 3 approved, $0.091. Both rolled back with "no measure improved by more than its noise". Langfuse has the sessions `round-1` and `round-2` with the improver's traces. The round found two faults, both fixed: a proposal reached the handler without its reason, and the chart showed a version before its verdict
  - [x] How far version 1's two held-out runs differed on each measure, beside the noise and tolerance. Runs 3 and 4: accuracy 92% and 88% (4 points, one claim, against a noise of 10), grade 1.531 and 1.478 (0.053, against 0.15), cost $0.0011 both, time 90 s both. Version 3's two runs differed more: 96% and 92%, grade 1.651 and 1.504 (0.147, nearly the whole noise). The noise settings look right
  - [ ] A dispatch on the current version; Marcus can't sign off a held payout or change the settings; Dana signs it off and it's paid. Done so far: dispatch 1 on version 1 at 5 claim agents worked all 25 claims in 4 minutes 24 seconds; Dana signed off CLM-1008 and it was paid 11 seconds later; Marcus gets 403 changing a setting through the API. Left: Marcus on a held payout's page (CLM-1011 or CLM-1003)
  - [x] What the live checks spent, which should be under $1. $0.30: the dispatch $0.029, nine evaluations $0.258 for the claim agents and $0.007 for the judge, the improver $0.006
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md` (including the stale queue-agent and default-model lines), `docs/PROCESS.md`, `docs/STATUS.md` and `data/README.md` updated

## Risks to raise

- **OpenRouter's 20 requests a minute.** A round runs up to six evaluations of 25 claims, with 3 to 4 model calls each. At the setting's 25 agents at once it will hit 429s, as the swarm's live run did. Claims that run out of retries stay in progress, and the round's evaluation then finishes with fewer claims. For the live rounds, I suggest Dana sets "claim agents at once" to 5 on the Settings page first. That is a setting change, so it is recorded. A round then takes about 15 to 20 minutes of evaluations, and two rounds take under an hour.
- **The Decisions endpoint is in alpha.** If its shape differs from the lab's, only `backend/judge.py` changes. Phase 3's one live call shows this early.
- **The stand-ins** must match the shapes supabase-js and the `openrouter` SDK expect. If supabase-js needs more than the token endpoint, such as `/auth/v1/user`, the stand-in grows to match.

## Cost

Phases 1 to 5 call no model, apart from Phase 3's one judge check at about $0.0001. Phase 6's live rounds and dispatch should come to under $1 on GPT-6 Luna, as the brief expects. I'll report the actual figure.
