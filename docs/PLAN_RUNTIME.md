# Plan: sending claims back and the agent on AgentCore Runtime

The brief is `docs/RUNTIME.md`. This plan follows `docs/PROCESS.md`: four phases, one for each of the brief's steps and in their order, each with criteria to tick off here, an update to `docs/STATUS.md` and a commit. The live checks come last, after reseeding once. Nothing in this plan creates anything on AWS.

## The brief's sidenote

> SIDENOTE: For consistency with the course, please read `labs/week3day4_lab2.ipynb`, which deploys the agent on AgentCore Runtime and points the app at it, without running it. Where the notebook and this document differ, follow this document. The pause in step 1 was in the course's build for self-improvement, before the security build took it out: `git show week2day5-end:agent/harness.py` has its `wait_for_sign_off` node, and `git show week2day5-end:agent/service.py` its `resume_claim` route. Lab 1's `agentcore dev` also serves on port 8080, so stop it before `npm run dev`. Include this sidenote in your plan too.

I've read the notebook without running it. It deploys the agent as the runtime `undercover_default_agent`, sends each payload in a new Runtime session, gives the app's role `InvokeAgentRuntime` on the runtime, and sets `UNDERCOVER_AGENT_RUNTIME` on the app. Nothing in it changes this plan.

Our build never lost the pause: the claim graph's `signoff` node still waits with `interrupt()`, and the agent's service still has its `resume_claim` route (`/api/claims/{id}/resume`). So I don't need Ed's `week2day5-end` files. Step 1 changes what's already there rather than bringing it back.

## Where things are in our build

The brief's notes describe the course's build. In ours:

| The brief's note | Ours |
|---|---|
| `agent/harness.py`, the claim graph | `agent/main.py` (`graph`, `carry_on`, `work_claim`) |
| `agent/api.py` | `agent/backend_api.py` |
| `backend/main.py`'s `record_decision`, `sign_off_claim`, `hold_payment` | `backend/claims.py`: `record_decision`, `sign_off`, `hold_for_signoff` |
| `backend/database.py`, `backend/dependencies.py` | `backend/db.py` (`get_db` commits when the request ends) |
| the decisions table | a claim's decision is kept on its row in `claims` |
| `SignOffForm.tsx` in `DecisionPanel.tsx` | `SignOff` and `Decision` in `dashboard/src/ClaimPage.tsx` |
| `e2e/agent_stand_in.ts` | `e2e/agent-standin.mjs` |
| `agent/tests/test_service.py` and others that import the service | `agent/tests/test_service.py`, `test_improver.py`, `test_dispatcher.py`; `backend/tests/test_agent_service.py` |
| `backend/round_state.py`, `backend/models.py` | `backend/improvement.py` |

Two of the brief's findings are already handled in ours:

- **Prepared statements:** the checkpoint pool already has `prepare_threshold=None` (`agent/checkpoint.py`). Step 3, item 8 needs only a test that pins it.
- **The decision "can't be changed afterwards":** `backend/instructions/claim.md` doesn't say this, so the send back needs no change there. Phase 2 checks the instructions for anything else that says the same.

What's still open from earlier builds:

- **The context layer's live runs.** `docs/PLAN_CONTEXT.md`'s live runs haven't run yet (the database was reseeded for them on 27 December). See question 2.
- **The staged move.** Lab 1 moved `runtime/` and `agentcore/` to the root of the repo, and the move is staged but not committed. Phase 1 commits it as it is.

## Phase 1: the approval comes back (Step 1)

**What it builds.** The graph pauses on every approval that waits for a sign-off, and only there. A sign-off resumes it and ends the work, with the claim saved to memory at the end. The agent refuses to resume a claim that isn't paused. A sign-off can't race a send back.

**How, and why.**

- **Where the pause happens.** It stays in the `signoff` node, reached from `outcome` (a payout over the limit) and from `pay` (a payment the Gateway refused).
- **Evaluation copies don't pause.** The graph knows when it's working a copy, as it already does for memory, and a copy's approval that waits for sign-off goes straight to the end of the work. That replaces today's workaround, where `outcome()` deletes a copy's paused thread afterwards.
- **Memory moves to the end of the work.** Today `remember` runs before the pause, so a claim is saved before anyone signs it off. It becomes the last node: `outcome → pay | signoff | remember`, `pay → signoff | remember`, `signoff → remember`, `remember → END`. A claim is then saved once, after its final outcome.
- **Nothing runs before `interrupt()`.** LangGraph runs an interrupted node again from the top on a resume, so the step that records the sign-off comes after it.
- **`resume_claim` refuses a claim that isn't paused.** A claim is paused when its thread has an interrupt waiting (`get_state(...).interrupts`). The agent answers at once that it has taken the claim, or refuses with the reason, and works in the background outside any run. A resume uses the current version of the configuration, so `GET /api/claims/{id}/configuration` gets a flag to ask for the current version rather than the run's. A resume never waits for a dispatch and isn't counted against one.
- **The sign-off becomes a conditional update.** It changes the claim only while its status is `awaiting_signoff`, and checks the row count, as `finish_run` does. That way a sign-off and Phase 2's send back at the same moment can't both happen. It still answers with the updated claim whatever happens to the call to the agent, and logs a warning when that call fails. `docs/STATUS.md` lists the unsaved memory among the known gaps.
- **The Lab 1 move.** The staged move of `runtime/` and `agentcore/` is committed with this phase.

**Done when:**

- [x] Tests with stand-ins: an approval over the limit pauses with its place saved on the thread; a payment the Gateway refused pauses; an evaluation's copy with an approval over the limit ends its work and doesn't pause; a resume after a sign-off ends the work and saves the claim to a stand-in memory once; `resume_claim` refuses a claim that isn't paused, with the reason
- [x] A test: a sign-off on a claim that's no longer waiting for one (the send back's conditional update in Phase 2 uses the same guard) gets a 409, and the claim is paid once
- [x] A test: `GET /api/claims/{id}/configuration` gives the current version when asked
- [ ] (With the live runs) With `npm run dev` running: a claim over the limit pauses, and signing it off on the dashboard pays it and ends the agent's work, with no interrupt left on its thread (checked in Supabase's checkpoint tables)
- [x] `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 2: sign off or send back (Step 2)

**What it builds.** A senior handler can send a waiting approval back with a note. The agent takes the claim once, decides again with the note in mind, and the claim page shows every decision that was sent back.

**How, and why.**

- **The data:**
  - A new claim status, `sent_back`.
  - A new table, `sent_back_decisions`. Each row keeps the decision that was sent back, whole (decision, payout, reason, section, calculation, who decided and when, manual version), with the note, who sent it back and when. A table rather than columns, because a claim can be sent back more than once.
  - A claim gains `resume_heard_at`, the last time the app heard from an agent resuming it.
- **`send_back_claim`** (`POST /api/claims/{id}/sendback`, a senior handler, `{"note": ...}` of 1 to 1,000 characters):
  - It refuses an evaluation's copy, and a claim that isn't waiting for sign-off, with a 409. The check is a conditional update on the status, the same guard as the sign-off.
  - It saves the decision to the new table, clears the claim's current decision and latest calculation, records the note as a step of a new kind, `note`, and sets the status to `sent_back`.
  - It commits, then asks the agent to resume the claim, and answers with the updated claim whatever happens to that call.
- **`take_sent_back_claim`** (`POST /api/claims/{id}/take`, the agent's key only):
  - It moves a claim from `sent_back` to `in_progress` with a conditional update, so only the first caller gets it. The others get a 409.
  - Both the agent's resume and a dispatch take a claim this way.
- **A resume holds its claim.** While a resume works, it tells the app every minute (`POST /api/claims/{id}/heard`). A dispatch's list of claims (`to_work`) includes `sent_back` claims beside the waiting ones, and leaves out a claim in progress whose resume the app heard from in the last five minutes. That replaces the agent's in-memory `resuming` set, which can't work across Runtime sessions.
- **Resuming with the note.** `carry_on` resumes a paused thread with the handler's answer, read from the app's record:
  - A claim that's signed off gets the sign-off answer.
  - A claim that was taken from `sent_back` gets the latest note.
  - So a dispatch that takes a sent-back claim whose thread is still paused resumes it with the note.
- **Deciding again.** After a send back, the `signoff` node clears the graph's decision, payout and status, so nothing can pay the old decision. It resets the model-call count to its full allowance, and sends the work back to `agent` with a message from the handler. The new decision goes through every usual check: an approval needs its calculation, a payout over the limit waits for sign-off again, and one within the limit is paid.
- **The note's message lives in the agent's code** (`agent/main.py`), not in its instructions, so a new version from the improver can't drop it. It names the handler who sent the decision back. It says to treat the note as a senior handler's review, checked against the wording and the manual like everything else, and to refer the claim to a handler, with the reason, when the wording doesn't support what the note asks.
- **The dashboard:**
  - The status label is "Sent back", with a card on the queue.
  - On a claim waiting for sign-off, a senior handler sees Sign off and Send back. Send back opens a required note, up to 1,000 characters.
  - The claim page shows each sent-back decision beside the current one, with its note, who sent it back and when, and the note among the steps.
  - A claim that's sent back with no agent working on it says it waits for the next dispatch.
  - Brand colours and plain words, as elsewhere.

**Done when:**

- [x] Tests: the send back's refusals (a copy, a claim not waiting for sign-off, a missing or too-long note, a handler who can't sign off over the limit); a sign-off and a send back at the same moment, of which only one goes through; the decision kept whole with its note; a sent-back claim taken once when a resume and a dispatch both ask
- [x] Tests: a dispatch started during a resume leaves the resumed claim alone; a resume the app hasn't heard from for five minutes no longer holds its claim; a send back the agent never received is worked by the next dispatch, which resumes the paused thread with the note
- [x] Tests with stub models: a new decision within the limit is paid; a new decision over the limit waits for sign-off again and pauses again; a claim sent back twice keeps both decisions; the model's call count starts again after a send back
- [x] Vitest: the Send back form (a required note and its limit), the Sent back status, the sent-back decisions panel, and the note among the steps
- [x] End-to-end: a senior handler sends a claim back with a note, and the claim page shows the decision that was sent back and the note
- [ ] (With the live runs) With `npm run dev` running and the real model: a claim sent back with a note is decided again by the agent, and its page shows both decisions and the note. Checked with a Playwright script in the scratchpad and its screenshots, as for CONTEXT, since no Playwright MCP server is connected in this session
- [x] `docs/SPEC.md` describes the send back; `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 3: the agent as an AgentCore app (Step 3)

**What it builds.** The agent's FastAPI service becomes an AgentCore app with one entrypoint, `agent/entrypoint.py`, which serves the same way on the laptop and on Runtime. The app calls it over `/invocations` on the laptop, or through boto3 when `UNDERCOVER_AGENT_RUNTIME` is set.

**How, and why.**

- **One entrypoint.** `app = BedrockAgentCoreApp()` with one `@app.entrypoint`. Each payload is checked against a Pydantic model chosen by its `operation`, with every input required. An unknown operation, or an input missing or wrong, gets a 400 that says what's wrong.
- **The operations** are the service's by their operation ids: `health`, `start_dispatch`, `start_evaluation`, `start_round`, `review_proposal` and `resume_claim`. Phase 4 swaps the four starters for `work_run`, `work_round` and `carry_round_on`. Each answers `{"accepted": true}`, or `{"refused": "<reason>"}` where the service answers with a 409 today.
- **Work on its own thread, as an async task.** Each operation registers its work with `app.add_async_task` before answering, runs it on a thread of its own, and completes the task in a `finally`. The AgentCore app's own `/ping` then says `HealthyBusy` while work is going, and a Runtime session lasts as long as its work. FastAPI's `BackgroundTasks` goes, along with `agent/service.py`.
- **Getting ready on the first request, not at import.** On Runtime's V2, every session starts from one snapshot, so nothing may happen at import time. On the first request in a process, under a lock, the agent gets ready:
  1. On Runtime only, it reseeds `random`, and fetches each credential from AgentCore Identity with `requires_api_key` into the setting it names (`AGENTCORE_CREDENTIAL_<NAME>_NAME` → `<NAME>`).
  2. It checks it has the agent's key.
  3. It opens the checkpoint pool.
  4. It marks left-over runs and rounds stopped, as the service does at start today. Phase 4 takes this step out.

  The health check gets ready too. If getting ready fails, the request answers with the error and the next request tries again.
- **The key.** Off Runtime, every request except the health check needs `Authorization: Bearer <UNDERCOVER_API_KEY>`, or gets a 401, so the agent can run on a host of its own. On Runtime, AWS checks the caller before the request arrives, so the agent asks for no key.
- **The app's two routes to the agent**, in `backend/agent_service.py`:
  - **On the laptop:** it posts the payload to `{UNDERCOVER_AGENT}/invocations`, by default `http://127.0.0.1:8080`, with the key and a 10-second timeout.
  - **On Runtime:** when `UNDERCOVER_AGENT_RUNTIME` is set, it calls `invoke_agent_runtime` in the app's own region. Each call has a new session id of at least 33 characters, one attempt with no retries, 5 seconds to connect and 20 to read.
  - **When it fails,** the app treats the work in one of two ways:
    - Not taken: the request never connected, the agent gave an error answer, or the agent refused.
    - Maybe taken: anything after the request was sent, such as a read timeout or an answer cut off. The app then changes nothing.

    A refusal reaches the handler as today's 409 does. A maybe-taken call tells the handler to reload the page to see whether it went through.
- **`npm run dev`** serves `agent.entrypoint:app` with uvicorn on 127.0.0.1:8080, with reload, in place of the service on 8002. Following the sidenote, Lab 1's `agentcore dev` must be stopped first.
- **Dependencies and checks:**
  - `bedrock-agentcore` joins the project's dependencies, at the version uv resolves (the brief's notes used 1.24).
  - A `runtime` group lists exactly what the agent imports on Runtime: `bedrock-agentcore`, LangGraph, LangChain's OpenAI package, the Postgres checkpointer and pool, `httpx`, `mcp`, `boto3`, `langgraph-checkpoint-aws`, and `langfuse`, which `agent/tracing.py` imports.
  - `boto3` joins the `server` group.
  - `check:runtime` imports `runtime.main` with only that group installed, in a temporary environment, as `check:server` and `check:context` do.
  - Ruff and pyright cover `runtime/`. It passes them already, and I won't change it.
- **Tests:**
  - The end-to-end stand-in moves to `/invocations` and `/ping`.
  - Pytest and the end-to-end backend blank `UNDERCOVER_AGENT_RUNTIME`, so no test calls AWS.
  - The stand-ins for Runtime and Identity are monkeypatched boto3 and `requires_api_key`.

**Done when:**

- [x] Tests through Starlette's `TestClient`, with stand-ins for the work and for Identity:
  - importing `agent.entrypoint` opens nothing and fetches nothing
  - on Runtime, the first request fetches each credential into its setting once, and later requests fetch nothing
  - each operation accepts work, and each refuses as the service did
  - a payload with an input missing, or an unknown operation, gets a 400
  - `/ping` is `HealthyBusy` while work is going, and `Healthy` once it has finished, and once it has failed
  - a request without the key gets a 401 off Runtime, and goes through on Runtime
  - the health check without the key answers `{"healthy": true}`
  - getting ready that fails answers the error, and the next request tries again
- [x] Tests of the app's two routes, with stand-ins: the key on the laptop route, and a new session id of at least 33 characters on the Runtime route. On both: the payload sent; an acceptance; a refusal passed on as a 409; a failed connection; an error answer; and a timeout or an answer cut off that changes nothing
- [x] A test that the checkpoint pool has prepared statements off
- [x] `npm run check` passes with `.env` moved aside, including `check:runtime`
- [x] With `npm run dev` stopped: `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` serves on port 8080, and `{"operation": "health"}` posted to its `/invocations` with the key answers `{"healthy": true}`
- [ ] (With the live runs) With `npm run dev` running: a sign-off on the dashboard still pays the claim and ends the agent's work through `/invocations`
- [x] `docs/TECH_STACK.md` (the agent and its Deployment section), `docs/PROCESS.md` and `docs/CODE_STANDARDS.md` describe the AgentCore app; STATUS updated; committed

## Phase 4: the app keeps one run at a time (Step 4)

**What it builds.** The app, not the agent, keeps one dispatch, evaluation or working round going at a time. On Runtime each session is a process of its own, so only the app can see all the work. The app creates runs and rounds and records reviews, then asks the agent to work them by id.

**How, and why.**

- **The check, and its lock.** Starting work runs in a short transaction of its own (`engine.begin()`, one connection), committed before the app calls the agent.
  1. It first updates one row in a new one-row table, `work_lock`. In Postgres, that update makes a second request at the same moment wait until the first commits. In SQLite, writes are already one at a time.
  2. Then it checks for a running dispatch or evaluation, or an open round that isn't waiting for a review. If it finds one, it refuses with a 409 that names it, worded as the agent's refusal is today.
  3. Work the app hasn't heard about for five minutes doesn't count. It's marked stopped with the reason "The agent stopped answering", and the new work goes ahead.

  I chose a locked row over a check followed by an insert, because the brief's note is right that a plain check doesn't stop two starts at Postgres's default isolation.
- **The app creates, then asks.**
  - A dispatch or an evaluation creates its run, then `{"operation": "work_run", "run_id": ...}`.
  - A round is created (today's `create_round` logic), then `{"operation": "work_round", "round_id": ...}`.
  - A review is recorded (today's `record_review` logic), then `{"operation": "carry_round_on", "round_id": ..., "proposal_id": ...}`.
  - A proposal's id is its number in the round, so the agent can tell which review to read back.
- **When the agent didn't take the work** (Phase 3's not taken), the app undoes it. The run is marked stopped with the reason, a new round is stopped, and a review is taken off, so the proposal waits for a review again. When the agent maybe took it, the app changes nothing.
- **The agent works by id, and stops only its own work.**
  - It refuses a run that isn't running, or a round that isn't open.
  - It no longer creates runs or rounds, apart from the evaluations a round makes as it goes. The app's check lets a round's own evaluation start.
  - It no longer records reviews: `carry_round_on` reads the review and its reason from the app.
  - It no longer stops anything when it gets ready.
  - When its work fails, it stops only that run or round, by id, and stopping a round also stops its running evaluation.
  - Its in-process lock goes.
- **Heartbeats.** While it works a run, a round or a resumed claim, the agent tells the app every minute, from a small ticker thread beside the work: `POST /api/runs/{id}/heard`, `/api/improver/rounds/{id}/heard`, or the claim's from Phase 2. A round's heartbeat covers the evaluation it's running. Quiet time counts from the later of when the app started the work and the agent's last word.
- **New columns:** runs gain `stop_reason` and `heard_at`; rounds gain `heard_at`, and keep their stopped state with a reason. The dashboard shows a run's or a round's reason for stopping.
- **The end-to-end stand-in** gets the app's address and the agent's key, so it can finish or stop the run it's given. Otherwise every later start would get a 409.

**Done when:**

- [x] Tests: a second start refused while a dispatch, an evaluation or a working round is going, with a 409 that names it; a round waiting for review doesn't block a dispatch; two starts at the same moment, of which one goes through (on SQLite in the tests, with the lock's update checked); a start after the work went quiet for five minutes, which marks it stopped with "The agent stopped answering" and goes ahead
- [x] Tests: a start the agent didn't take leaves the run stopped with its reason, a new round stopped, and a review taken off so the proposal waits again; a timeout leaves the work going; a failed run stops only itself; a failed round stops itself and its evaluation; a resume runs beside a dispatch
- [x] Tests: the agent refuses `work_run` on a run that isn't running and `work_round` on a round that isn't open; `carry_round_on` reads the review from the app; the ticker tells the app every minute (with a short interval in the test)
- [x] The end-to-end tests pass with the app creating runs, rounds and reviews
- [ ] (With the live runs) With `npm run dev` running: a dispatch from the dashboard works the queue, and starting another while it runs is refused on the dashboard with the message naming the running dispatch
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` and `docs/STATUS.md` describe the product as it now is; `npm run check` passes with `.env` moved aside; committed

## After Phase 4: the live runs

After one `npm run seed`, with `npm run dev` on the default model, on the direct route and with memory off. You start every run, and I check them.

- [ ] You start a dispatch from the dashboard (question 1 asks how many claim agents at once), and it works the queue, CLM-1901 included
- [ ] Signed in as Dana: you send one claim over the limit back with a note, and the agent decides it again; you sign off another, and it's paid once
- [ ] You start an evaluation of the evaluation set's five tiny claims
- [ ] I check the two claims' pages with a Playwright script in the scratchpad and its screenshots: the decision that was sent back with its note beside the new one, and the sign-off
- [ ] The agent answers its health check through `runtime/main.py` on the laptop (Phase 3's check, run again)
- [ ] What the runs spent, from the dashboard and OpenRouter

## Questions and choices for you

1. **How many claim agents for the live dispatch.** The brief says 25. OpenRouter limited this account to 20 requests a minute, so earlier dispatches ran at 5. I recommend 5, as for CONTEXT.
2. **CONTEXT's live runs, still to do.** I'd fold them into this plan's live runs, as we did with SECURE's. The dispatch, the tiny evaluation and the claim pages cover the same ground, and CONTEXT's checks of CLM-1005's and CLM-1006's pages are added. The alternative is to run them first, on today's build, before Phase 1.
3. **Names I've chosen** that the brief leaves open: the status `sent_back` ("Sent back" on the dashboard), the step kind `note`, the routes `/sendback`, `/take` and `/heard`, and the table `work_lock`. Say if you'd like others.

## Risks

- **Two starts at the same moment** are the subtle part. The locked row is the brief's own pattern, but SQLite in the tests can't show Postgres's waiting. I test the logic on SQLite and check the real thing live, with two quick starts during the live runs.
- **`bedrock-agentcore` may not match the brief's notes** (1.24). If its API differs, I'll follow the package and say so.
- **Port 8080** is also where Lab 1's `agentcore dev` serves. `npm run dev` will fail to start the agent if that's still running.
- **AgentCore Memory is refused on your AWS account** (the `CreateMemory` error from Week 3 Day 3). It doesn't affect this build, but the notebook's Part 1 creates the Memory before it deploys the agent, so that cell will fail until AWS support enables it.

## Cost

About $0.05 on OpenRouter: a dispatch of the queue (about $0.03 at 5 claim agents), one claim decided again (under $0.01) and the tiny evaluation (about $0.01). Nothing on AWS: this build deploys nothing, and every test uses stand-ins.
