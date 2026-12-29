# Plan: the UnderCover Copilot

From `docs/COPILOT.md`. Six phases, each committed when its criteria are ticked, then the live runs after one reseed.

> SIDENOTE (from the brief): For consistency with the course, please build the Copilot the way the course has built its agents. Its agent loop is a LangGraph `StateGraph` written by hand: a node that calls the model, LangGraph's `ToolNode`, and the loop between them, with a `PostgresSaver` checkpointer, as in `labs/week2day3.ipynb` and the claim agent's graph. Please don't use LangChain's `create_agent` for it. The pause before a sign-off is an `interrupt()` in a node of its own, resumed with `Command(resume=...)`, since LangGraph runs an interrupted node again from the top when it resumes, as the claim agent's wait for a handler is a node of its own. The handler's sign-in reaches the graph and its tools in the graph's context (`context_schema`, read through `ToolRuntime`), never in the config, whose values LangGraph saves with each checkpoint. The Copilot is an AgentCore app of its own, made with `BedrockAgentCoreApp`, with one entrypoint and each turn's work registered as an async task, as the claim agent's AgentCore app does, and it is synchronous throughout, as the claim agent is. `labs/week3day4_lab1.ipynb` and `labs/undercoverlab/` show a pause in one Runtime session resumed in another. Its memory is `AgentCoreMemoryStore` as a LangGraph store, as the claim agent's memory is, with the Memory itself made as in `labs/week3day3.ipynb`. It reaches the context layer over MCP with `MultiServerMCPClient`, as in `labs/week2day2.ipynb`, and through the Gateway as in `labs/week3day2_lab2.ipynb` and `labs/week3day3.ipynb`. `labs/week3day4_lab2.ipynb` deploys the claim agent and points the app at it, and `labs/week3day5_lab1.ipynb` deploys the Copilot beside it, so please match the names that notebook uses. Read these notebooks without running them. Where a notebook and this document differ, follow this document. Include this sidenote in your plan too.

## The shape of it

Three parts work together:

- **The app** (`backend/copilot.py`, new) keeps each conversation, its turns and its steps in Supabase, and keeps one turn at a time in a conversation. It sends each turn, and each answer to a confirmation, to the Copilot with the handler's sign-in, then answers the dashboard at once. It also gains the reads the Copilot needs that the dashboard doesn't have yet.
- **The Copilot** (`agent/copilot/`, new, in the `agent` package beside the claim agent) is a hand-written LangGraph graph inside an AgentCore app of its own. Everything it does in the app, it does with the handler's sign-in, never the agent's key. It records each step with the app as it takes it.
- **The sidebar** (`dashboard/src/copilot/`, new) shows the conversation by reading the app about once a second while a turn works.

The names follow the deployment notebook (`labs/week3day5_lab1.ipynb`):

| Name | What it is |
|---|---|
| `copilot` | The second runtime in `agentcore/agentcore.json`, which deploys as `undercover_default_copilot` |
| `undercover_copilot_memory` | The Copilot's Memory, with `/handlers/{actorId}/preferences/` and `/handlers/{actorId}/facts/` |
| `UNDERCOVER_COPILOT_MEMORY_ID` | The Copilot's Memory, in `agentcore/.env.local` |
| `UNDERCOVER_COPILOT` | The Copilot's address on the laptop, `http://127.0.0.1:8081` by default |
| `UNDERCOVER_COPILOT_RUNTIME` | The ARN of the Copilot's runtime, which the app sends turns to when set |
| `{"operation": "health"}` → `{"healthy": true}` | The Copilot's health check |

The ids: a conversation's id is `conversation-` plus a UUID, 49 characters of letters, digits and hyphens. It serves as the Runtime session id and as the Memory's session id. The handler's id (`HND-01`) is the Memory's actor.

## Phase 1: the app keeps the conversations

**What it builds.** Everything on the app's side, so that the Copilot and the sidebar have something to talk to. No model yet.

- **New tables**, all rebuilt by `npm run seed`:
  - `copilot_conversations`: id, handler id, title (its first question), started at.
  - `copilot_turns`: id, conversation, the question, and the status (`working`, `waiting`, `done` or `failed`). Also the answer, the model calls and their cost, the confirmation card while one waits, the error of a failed turn, and the times it started, was answered and ended.
  - `copilot_steps`: id, turn, position, tool name, kind, main input, state (`working`, `done`, `refused` or `failed`), what was asked, what came back trimmed to 2,000 characters, the source (file and owner) of a context-layer answer, and the start and seconds.
  - Nothing in any of them holds the sign-in.
- **The handler's routes**, each with the handler's sign-in and its own `operation_id`:
  - `start_conversation`: a new conversation and its first turn.
  - `send_message`: a turn in an existing conversation. A second message while a turn is working, or one waiting for a confirmation, is refused with a 409.
  - `answer_confirmation`: `sign_off` or `cancel`. It's refused unless a confirmation waits, and it sets the turn back to working.
  - `list_conversations`: the handler's own, newest first.
  - `get_conversation`: its turns, its steps and any waiting card.
  - A conversation belongs to the handler who started it. Anyone else gets a 404, so another handler can't even tell it exists.
- **A stopped turn** is worked out when read, not stored. A turn shows as stopped when it is still working 20 minutes after it started, or after its confirmation was answered. A waiting turn is never stopped. The handler can send a new message after a turn that is done, failed or stopped.
- **The Copilot's routes**, which take the handler's sign-in like every other route the Copilot calls. Each checks that the turn belongs to the handler signed in:
  - `add_copilot_step` and `finish_copilot_step`
  - `end_turn`: the answer, the model calls and the cost
  - `pause_turn`: the card
  - `fail_turn`: why it failed
- **New reads for handlers**, following the API rules (an `operation_id`, a one-line docstring, no optional inputs):
  - `find_customers`: customers by name, new to the app.
  - `get_customer`: who they are, their policies, their earlier claims and their claims in the queue.
  - `get_policy` opens to handlers too (the key or a sign-in, as `get_claim` takes), so the Copilot reads the same policy the claim agent does. This is in place of a second route, `get_policy_for_handler`, which would have duplicated it.
  - `get_run` opens to handlers too: it's the read the Copilot waits on.
  - `count_payouts_over_limit`: the queue's claims paid over the approval limit, and how many of those carry a handler's sign-off.
  - The claim agent's API document for the Gateway keeps its operations unchanged.
- **Sending a turn.** `backend/agent_service.py` grows a second target, so the app reaches the Copilot as it reaches the agent:
  - On the laptop it posts to `{UNDERCOVER_COPILOT}/invocations`, with no key.
  - With `UNDERCOVER_COPILOT_RUNTIME` set, it calls `invoke_agent_runtime` with the conversation's id as the session id. It retries a `ConflictException` (a session starting or stopping) three times over about five seconds.
  - Each payload carries the turn, the question or the answer, the handler's sign-in, and the model the app names: GPT-6 Luna at low effort, or `MODEL_NAME`.
  - A turn the Copilot didn't take fails with the reason; one it may have taken is left as it is, as for the agent's work.
  - It never sends the agent's key.

**Done when:**

- [x] Tests:
  - a conversation started, listed, read and carried on by its handler, and a 404 for another handler on each route
  - a second message refused while a turn works and while a confirmation waits
  - an answer refused when no confirmation waits
  - a stopped turn shown after 20 minutes, a waiting one never stopped, and a new message accepted after a failed or stopped turn
  - the Copilot's step, end, pause and fail routes refused for another handler's turn
- [x] Tests:
  - customers found by name and read by id
  - a policy read by a handler
  - a run read by a handler
  - the count of payouts over the limit, with none paid, with one signed off, and with one paid without a sign-off (set up directly in the database)
- [x] Tests of sending a turn:
  - the payload to the laptop has the sign-in and no `X-API-Key` and no agent key anywhere in it
  - on Runtime, the conversation's id is the session id and a conflict is retried
  - a refusal and a turn not taken mark the turn failed, and a timeout leaves it working
- [x] No column in the new tables holds the sign-in (a test searches every row after a turn for the token)
- [x] `test_api_key` lists every new route's guard; `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 2: the Copilot's graph and tools

**What it builds.** The Copilot as a LangGraph graph, run in tests on a stub model, before it's an AgentCore app.

- **The graph** (`agent/copilot/graph.py`):
  - **`who`** asks the app who is signed in (`GET /api/me`, the dashboard's own read). If the app doesn't accept the sign-in, the turn ends there, before any model call.
  - **`model`** calls the model with the Copilot's instructions and the conversation, at most 25 times a turn.
  - **`tools`** is LangGraph's `ToolNode`.
  - **`check_sign_off`** runs when the model calls `sign_off_claim`, in code. It checks that the handler can sign off over the limit, and that the claim waits for a sign-off and isn't an evaluation's copy. If not, the refusal goes back to the model as the tool's answer, with no card. Otherwise it reads the card from the app (the claim, the customer, the amount and the agent's reason, never the model's words). Once the graph has stopped at the interrupt, the code that runs the turn tells the app the turn is paused, with the card, so an answer can never arrive before the pause is saved.
  - **`confirm`**, a node of its own, holds only the `interrupt()` and the sign-off or the Cancel that follows it, so resuming it repeats nothing that came before.
  - **`finish`** tells the app the answer, the model calls and their cost.
  - The edges: `who` → `model` → `tools` | `check_sign_off` | `finish`. `tools` goes back to `model`. `check_sign_off` goes to `confirm`, or back to `model` with a refusal. `confirm` goes back to `model`.
- **The sign-in stays out of the saved state.** It travels in the graph's context (`context_schema`: the sign-in and the handler as the app gave them), and the tools read it through `ToolRuntime`. The config holds only the thread id, which is the conversation's id. The state holds the messages and the turn's model calls and cost.
- **The checkpointer** is the claim agent's `PostgresSaver` (`agent/checkpoint.py`), in memory when there's no `DATABASE_URL`.
- **The tools** (`agent/copilot/tools.py`):
  - Reads: `list_claims`, `get_claim` (its decision, payout and any decision sent back with its note), `list_steps`, `find_customers`, `get_customer`, `get_policy`, `get_latest_dispatch`, `list_evaluations` and `get_settings`. Evaluations come with their measures only, without the handlers' decisions on each claim.
  - Actions: `start_dispatch` (the settings' claim agents unless the handler names a number), `start_evaluation` (either set, whole or tiny), `send_back` (with a note) and `sign_off_claim`.
  - The context layer's seven lookups: the claim agent's own `context_tools()` on its own route, the Gateway's context tools only when `UNDERCOVER_GATEWAY_URL` is set, otherwise straight to the context layer over MCP.
  - The app's calls go through the claim agent's connection (`agent/backend_api.py`) with the handler's sign-in in place of the key.
  - Anything else (settings, the configuration, rounds) gets the answer that the Copilot can't do that yet, and where on the dashboard to do it. That comes from the instructions, not a tool.
- **Each step is a card.** A wrapper on the `ToolNode` (its `wrap_tool_call`) records each call with the app as it starts. It then finishes it as done, refused (the app said no, or a check in code did) or failed, with its seconds. Each tool has a kind for its icon: claims, customers and policies, the context layer, the agent's work, memory or action.
- **The instructions** (`agent/copilot/instructions.md`) give the goal, who it works for, what it can see and do, the three success criteria, and how to answer: briefly, in plain business English and US dollars, every figure from a tool. They don't script its steps.
- **The model** is the one the app names in the payload, through the claim agent's OpenRouter setup.

**Done when:**

- [x] Tests on a stub model and the test app, through the graph:
  - a lookup turn records its steps and ends with the answer and its model calls
  - a refusal from the app (Marcus sending back) is passed on as the tool's answer and recorded as refused
  - a turn stops at 25 model calls
- [x] Tests of the pause:
  - Marcus asking to sign off gets the refusal with no card
  - Dana's sign-off pauses with a card read from the app
  - a freshly built Copilot on the same saved state, answered Sign off and pay, signs off once as Dana and finishes the turn, and nothing before the pause runs again
  - a Cancel says it hasn't signed off and asks what she'd like instead, and pays nothing
- [x] Tests:
  - a sign-in the app refuses ends the turn before any model call
  - the sign-in appears in no checkpoint, step or log line (searched for after a turn)
  - no request from the Copilot carries `X-API-Key`
- [x] A turn that raises fails with its reason, and a message after it works
- [x] `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 3: waiting for the work, and the success criteria

**What it builds.** The Copilot waits for the agent's work in code, and answers the success criteria from records.

- **Starting tells it which one.** `start_dispatch` and `start_evaluation` return the run's id from the app's answer. A refusal from the app, such as "already running", comes back as the reason.
- **`wait_for_run`** waits in code, reading `get_run` every 5 seconds and never calling the model while it waits. After 15 minutes it says the work is still going and where to follow it. For a dispatch it returns what needs the handler, worked out in code from the queue: payouts held for sign-off, claims referred or left for a handler, and claims sent back that the agent hasn't worked yet.
- **`check_success_criteria`** does the whole check in code and returns the figures:
  1. It starts an evaluation of the whole held-out set with the settings' claim agents, and waits as above.
  2. It reads straight through and accuracy from that evaluation's own measures, the accuracy objective from Settings, and the over-limit counts from `count_payouts_over_limit`.
  3. It returns each criterion's target, figure and whether it's met, and whether all three are.

  If the evaluation fails, stops or is still going after 15 minutes, or the app refuses to start it, the first two have no figures and the reason is given, and the third is still reported. With nothing paid over the limit, the third is met, and it says why.
- **`docs/SPEC.md`** gains the three criteria.

**Done when:**

- [x] Tests, with the wait's sleep stubbed:
  - a dispatch started, waited on and answered with what needs the handler, with no model call while waiting
  - a refusal to start passed on
  - a wait that times out says the work is still going and where to follow it
- [x] Tests of the criteria from an evaluation's measures, Settings and the count:
  - all three met
  - one missed
  - none paid over the limit yet, which is met with its reason
  - an evaluation that failed: no figures for the first two, the third still reported
  - a refused start
- [x] `docs/SPEC.md` has the three criteria; `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 4: it remembers each handler

**What it builds.** The Copilot's memory in AgentCore Memory, on only when `UNDERCOVER_COPILOT_MEMORY_ID` is set.

- `AgentCoreMemoryStore` as a LangGraph store, built by the claim agent's memory code where it fits. The actor is the handler's id from the app's answer to who is signed in, never a name from the model. The session is the conversation.
- **At the start of each turn**, a `remember` node after `who` searches the handler's two namespaces for what bears on the message. It records the lookup as a memory card with what it found, and passes the finds to the model.
- **After each turn**, the `finish` node saves the handler's message and the Copilot's answer, and nothing else: no tool calls, no results, never the sign-in.
- Memory that can't be reached is shown as a failed card, and the turn goes on without it.

**Done when:**

- [x] Tests with a stand-in store:
  - the lookup shows as a card with what it found, for the handler signed in only
  - the save holds exactly the message and the answer
  - another handler's namespace is never searched
  - with no setting there's no lookup, no save and no card
  - an unreachable Memory leaves a failed card and an answer
- [x] `npm run check` passes with `.env` moved aside; STATUS updated; committed

## Phase 5: the Copilot as an AgentCore app, and its deployment files

**What it builds.** The Copilot's AgentCore app, as the claim agent's is, and the pieces `agentcore deploy` needs.

- **`agent/copilot/app.py`**: `BedrockAgentCoreApp` with one entrypoint and three operations, each a Pydantic model with every input required:
  - `health`
  - `turn`: the conversation, the turn, the question, the sign-in and the model
  - `answer`: the conversation, the turn, `sign_off` or `cancel`, the sign-in and the model

  Each answers at once and works the turn as an async task, so its Runtime session lasts as long as the turn.
- **Getting ready.** Nothing happens at import. It gets ready on its first request, sharing the claim agent's code for this, which moves to `agent/ready.py`. On Runtime it fetches only `OPENROUTER_API_KEY` and `DATABASE_URL` from AgentCore Identity, and it opens its pool.
- **No key on the laptop.** Off Runtime it asks for no key, since everything it does carries the handler's sign-in, which the app checks.
- **Runtime's entry file:** `runtime/copilot.py` imports the app and runs it on port 8080.
- **`agentcore/`**, the platform team's project, only as far as this needs:
  - a second runtime `copilot` in `agentcore.json`, built like `agent`
  - `UNDERCOVER_COPILOT_MEMORY_ID` added to the CDK stack's settings
  - a policy of its own, `runtime/copilot_policy.json`, which lets it call the Gateway and use `undercover_copilot_memory-*`, and nothing more

  Both runtimes go on V2 through the same stack.
- **`npm run dev`** also serves `agent.copilot.app:app` on 127.0.0.1:8081 with reload.
- **`check:runtime`** imports `runtime.copilot` as well as `runtime.main`, with only the `runtime` group.

**Done when:**

- [x] Tests through Starlette's `TestClient`:
  - importing opens and fetches nothing
  - on Runtime, the first request fetches only the two credentials, once
  - a wrong payload gets a 400
  - a turn and an answer are accepted and worked as async tasks (`/ping` is busy, then healthy)
  - the health check answers `{"healthy": true}`
- [x] `agentcore/agentcore.json` parses with both runtimes, and the CDK stack type-checks (with its own TypeScript 5.9 after `npm ci` in `agentcore/cdk`: `agentcore/cdk/node_modules/.bin/tsc --noEmit -p agentcore/cdk`; the repo root's newer TypeScript stops at the stack's `moduleResolution`, which this build didn't change)
- [x] With `npm run dev` stopped: `uv run --env-file .env --isolated --only-group runtime python -m runtime.copilot` serves on 8080, and `{"operation": "health"}` answers `{"healthy": true}`
- [x] `npm run check` passes with `.env` moved aside, `check:runtime` included; STATUS updated; committed

## Phase 6: the sidebar

**What it builds.** The Copilot on every signed-in page, following `docs/BRAND.md`.

- **The layout:**
  - A sidebar on the right of every signed-in page, open the first time a handler signs in. It collapses to a slim tab with an icon of its own, and the choice is kept in `localStorage`.
  - The page beside it stays fully usable and shows the Copilot's changes as it shows any change, through its usual polling.
  - Below about 1,000 pixels wide, the sidebar opens over the page.
- **The top:** New conversation, and the handler's earlier conversations, newest first, each titled with its first question.
- **The conversation:**
  - The handler's messages on the right and the Copilot's on the left.
  - Answers rendered from markdown, with paragraphs, lists and small tables, and claim ids linked to the claim's page.
  - A small-print line under each answer: model calls, cost and time.
  - An empty conversation greets the handler by first name, with three suggested questions to click.
- **The cards:**
  - Each step appears as it happens, as a compact card. It has its kind's icon, the tool's own name (without a Gateway prefix) and its main input. Its state shows as working (a spinner and the seconds so far), done (its time), or refused or failed (with the reason).
  - Each card arrives with a short fade.
  - A click opens it, showing what was asked and what came back, with the file and owner of a context-layer answer.
  - Cards for actions stand out from the lookups.
  - While the Copilot works between steps, a working indicator shows below the last card.
- **The confirmation card:**
  - It shows the claim, the customer, the amount and the agent's reason, with Sign off and pay, and Cancel.
  - It's still there after a reload.
  - While it waits, the message box asks the handler to answer it first.
- **The foot:**
  - The message box, "Ask the Copilot". Enter sends and Shift+Enter starts a new line. It's disabled while a turn works.
  - "Signed in as" with the handler's name.
- **Polling:** about once a second while a turn works or the page waits for one, and not while the conversation is idle.
- **The sign-in:** before each message and each answer, the dashboard renews the handler's Supabase session when less than 20 minutes are left on it.
- **End-to-end:**
  - **A stand-in Copilot** (`e2e/copilot-standin.mjs`, port 8005) plays a scripted turn through the app with the sign-in it's given: a lookup card, an action (a dispatch, which the agent's stand-in finishes), a refusal, a confirmation, and after Sign off and pay, a formatted answer with a table and a claim link.
  - The existing end-to-end tests pass with the sidebar open.

**Done when:**

- [x] Vitest:
  - open and collapse, remembered
  - the greeting and its suggestions
  - each card state with its icon, time and opening
  - an action card standing out
  - the working indicator
  - the confirmation card and the message box asking for an answer first
  - markdown with a table and a linked claim id
  - Enter and Shift+Enter
  - polling only while a turn works
  - a failed turn's message and a stopped turn
  - the sign-in renewed when less than 20 minutes are left
- [x] Playwright, against the stand-in Copilot:
  - the scripted turn with its cards, the confirmation answered with Sign off and pay, and the claim paid on its page
  - the conversation listed and reopened after a reload
  - a Cancel
- [x] The sidebar checked in light and dark mode, wide and narrow, with screenshots in the scratchpad (taken with Playwright directly against the e2e stand-ins, since no Playwright MCP server was connected in this session)
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md` (the Copilot, its API, and its Deployment), `docs/CODE_STANDARDS.md` (the Copilot as a part of its own, with the same rules), `docs/PROCESS.md` and `docs/STATUS.md` describe the product; `npm run check` passes with `.env` moved aside; committed

## After Phase 6: the live runs

After one `npm run seed`, with `npm run dev` on the default model, on the direct route and with memory off. You start every turn and every run from the dashboard; I check them.

- [ ] Signed in as Dana Whitfield, in one conversation, the five handover questions:
  1. work the queue with 10 agents and say what needs her
  2. why one held claim needs her
  3. send it back with a note
  4. sign off on another, through the card
  5. whether we're meeting the success criteria

  Each is answered in one turn.
- [ ] Every figure in the last answer checked against the Scoreboard and the claims' pages
- [ ] The same conversation picked up after restarting `npm run dev`
- [ ] Signed in as Marcus Oyelaran, a request to sign off declined with the reason
- [ ] Runtime's live checks, carried over from `docs/PLAN_RUNTIME.md`:
  - a second dispatch refused, naming the first
  - a sign-off that pays once
  - a send back decided again
- [ ] Both health checks through `runtime/main.py` and `runtime/copilot.py`
- [ ] The sidebar in light and dark mode through the Playwright MCP server
- [ ] What the runs spent, from the dashboard and OpenRouter

The memory is checked by the deployment notebook on the deployed product, not here, since it needs the Copilot's Memory on AWS.

## Questions and choices for you

Decided on 29 December 2026: all four as recommended below. `react-markdown` with `remark-gfm`; the handover asks for 10 agents; Runtime's live runs are folded into these; the code goes in `agent/copilot/`.

1. **Rendering markdown.** I'd add `react-markdown` with `remark-gfm` (tables) to the dashboard. They render without raw HTML, so a model's answer can't inject a script. The other way is a small renderer of our own for paragraphs, lists, tables and links, with no new dependencies but more code to test. I recommend the libraries.
2. **10 agents in the handover.** The handover asks for 10 claim agents at once, but `docs/PROCESS.md` keeps live runs to 3 to 5 while OpenRouter allows 20 requests a minute. I'll follow the script and ask "with 10 agents". Claims that hit the limit wait and try again, so it's slower but safe. Say if you'd rather we ask for 5.
3. **Runtime's live runs.** They haven't run yet (they needed a reseed). I recommend folding them into these live runs, so one `npm run seed` serves both.
4. **The Copilot's code** goes in a subpackage, `agent/copilot/`, so it sits beside the claim agent in the package Runtime ships but reads as a part of its own. Its shared pieces (getting ready, the connection to the app, the checkpointer, the context tools, the memory store) are used from the claim agent's modules, not copied.

## Risks

- **`ToolNode`'s `wrap_tool_call`** is LangGraph 1.x's hook for wrapping each call. If it doesn't fit the cards, I'll wrap each tool function in one decorator instead, with the same records.
- **Rate limits during the handover.** A dispatch of 10 and the held-out evaluation together can take 15 minutes or more on the real model. The 15-minute wait then answers "still going", which the brief allows, but the handover wants figures. If it happens, I'll report it and we can rerun question 5 once the evaluation finishes.
- **A turn on Runtime that outlives the session.** The turn is an async task, so the session stays busy until it ends, and the app shows the turn stopped after 20 minutes if anything goes wrong.
