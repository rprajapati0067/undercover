# Plan: the context layer, memory and the Gateway for the claim agent

The plan for `docs/CONTEXT.md`. It follows `docs/PROCESS.md`, but is written and ticked off here, as the brief asks. The earlier plans stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week3day3.ipynb`, which deploys the app and the context layer, creates the Gateway and the memory, and runs the agent against them, without running it. Where the notebook and this document differ, follow this document. Include this sidenote in your plan too.

## Starting point

The security changes are built (`docs/PLAN_SECURE.md`, `docs/STATUS.md`):

- The claim agent is a hand-written graph in `agent/main.py`: `check`, `agent`, `tools`, `outcome`, `signoff` and `pay`. Its five tools (`get_claim`, `list_sections`, `read_section`, `calculate_payout`, `record_decision`) are defined in `claim_tools()`, and every call goes straight to the app through `call()` in `agent/backend_api.py`, with the API key.
- `call()` always uses `http://localhost:8000`; nothing reads `UNDERCOVER_API`.
- The app serves the documents itself: `backend/documents.py` reads `data/policy_wording.md` and `data/claims_manual.md` when it's imported, and has `list_sections`, `read_section` and `search_documents`. The plans are seeded from `data/plans.json` into the `records` table.
- The agent's API document has eight operations, including `search_documents` and `read_section`.
- A decision is four columns on the claim (`decision`, `payout`, `reason`, `section`), with the approval limit in force. It has no calculation, no maker, no time of its own and no manual version.
- A step is a kind (`check`, `tool`, `read`, `reply`, `error`) and a line of text. The claim page has a Sections read panel.
- `backend/main.py` imports `backend/seed.py`, to seed on first start under `npm run dev`.

Where the brief's notes and our build don't line up, I follow the brief's intent:

- **`agent/tools.py`, `agent/harness.py`, `agent/api.py`, `agent/connection.py`.** Ours has none of them. The graph and its tools are in `agent/main.py`, and the client is `agent/backend_api.py`. I move the model's tools into a new `agent/tools.py`, and add one module for each route (below), so `agent/main.py` keeps the graph.
- **The step kinds "in `agent/api.py`".** Ours are in `NewStep` in `backend/claims.py` and in `dashboard/src/api.ts`; the agent sends plain strings.
- **`backend/database.py`, `backend/models.py`, `backend/agent_api.py`.** Ours are `backend/seed.py` and `backend/db.py`, `Decision` in `backend/claims.py`, and `AGENT_OPERATIONS` in `backend/main.py`.
- **"The claim agent's instructions still end with the contents of both documents."** Ours never did: our agent isn't given the documents whole and looks up the sections it needs. I keep that. The documents table holds each document's text and version, and the manual's version goes on each decision.
- **`list_sections` goes.** The brief moves searching and reading the documents into the context layer and lists its tools exactly, without a list of sections. So the app's `list_sections` goes too, as nothing would call it. The agent finds sections with `search_documents`, and reads the ones its instructions name by number.
- **`read_section`'s inputs match the course's build:** `document` is `policy_wording` or `claims_manual`, and `number` is an integer, so the notebook's cell 58 (`document="claims_manual", number=14`) works as it is. The plan first kept the earlier inputs (`wording` or `manual`, the number as text), as the brief says ("with the same inputs"); on 28 December you chose to match the notebook instead.
- **`UNDERCOVER_API`.** The notebook runs the agent on the laptop against the app on Lambda by setting `UNDERCOVER_API`. Ours ignores it, so `call()` learns to read it as each request is sent, with `http://127.0.0.1:8000` when it isn't set. Without this, Part 5 of the notebook would talk to the laptop's backend.
- **"The kind of run decides" whether there's a memory tool.** Our claim agent learns its run's kind from the claim: an evaluation's copy has an `evaluation_id`. It decides when the claim's graph is built, as the brief asks.

## Design in brief

### 1. Tools from the Gateway

The model gets the same tools with the same names and inputs on both routes. The routes differ only in how a call travels:

| | Direct route (no `UNDERCOVER_GATEWAY_URL`) | Gateway route (`UNDERCOVER_GATEWAY_URL` set) |
|---|---|---|
| The app's six operations | HTTP to `UNDERCOVER_API` with the API key, as today | MCP tools `undercover-app___<operation>` on the Gateway |
| The context layer's tools | MCP at `UNDERCOVER_CONTEXT` or `http://127.0.0.1:8006/mcp`, unsigned | MCP tools `undercover-context___<tool>` on the Gateway |
| Signing | none (the app takes the key) | AWS Signature Version 4 for `bedrock-agentcore`, with the AWS CLI's credentials and region |

- **New modules**, one for each route, as the brief asks `docs/CODE_STANDARDS.md` to say:
  - `agent/mcp_call.py`: one synchronous call to an MCP tool. It opens a streamable HTTP session for the call, as the Gateway is stateless (about 0.75 seconds a call). It runs on a fresh event loop of its own and closes it, never touching the thread's own loop, because Mangum, in the app's and context layer's Lambda tests, needs the main thread's loop (the trap `conftest.py` notes). A result marked as an error raises `Refused` with its text; an `McpError` (the Gateway's Policy, "Tool Execution Denied") raises `GatewayRefused`.
  - `agent/direct.py`: the direct route. A small table maps each of the app's six operations to its method and path (`get_claim` is `GET /api/claims/{claim_id}`), and puts the rest of the inputs in the body. Context tools go through `mcp_call` to the local context layer.
  - `agent/gateway.py`: the Gateway route. `SigV4Auth`, an `httpx.Auth` like the notebook's, signs each request. A tool's Gateway name is `<target>___<operation>`.
  - Both expose the same `call_tool(target, operation, arguments) -> str`.
- **The model's tools** (`agent/tools.py`) are thin layers over a route. They fill in what the agent already knows: the claim's id, its policy and its customer, read once when the graph is built. So `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` take no id from the model, and the model can only act on its own claim and read its own customer (manual section 11). `record_decision` fills in the claim and the maker (step 3), and recording it still ends the agent's work through the graph's state.
- **The model's tools from step 1:**
  - from the app: `get_claim`, `get_policy`, `get_claim_history`, `calculate_payout` and `record_decision`
  - from the context layer (step 2): `lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules`, `search_reference_data`, `search_documents` and `read_section`
  - `search_memory` (step 4), only when memory is on and the claim isn't an evaluation's copy
- **The payment** is the graph's, not the model's. It goes through the same route, so on the Gateway the Policy sees it.
- **Everything else stays direct** with the key: starting a claim, its steps, its model calls and working time, failures, the security check's read of the claim and its referral, runs, versions and the improver. None of it is in the agent's API document.
- **One text for the claim.** `get_claim` gives the model the app's answer as JSON text in one fixed form on both routes: the Gateway's text is parsed and written out again the same way. The security check reads that same text, through the direct read, instead of only the `claim` part it reads today.
- **Refusals:**
  - The app or the context layer refusing: the model gets "Refused: <reason>", on both routes, as today. It's never an answer that looks like a success.
  - The Gateway refusing a tool: the call is recorded as a `refusal` step marked as the Gateway's, and the model gets "Refused by the Gateway: <reason>". The claim's work goes on.
  - The Gateway refusing the payment: a `refusal` step, then a new app operation, `hold_for_signoff` (`POST /api/claims/{id}/hold`, agent's key only, not on the Gateway). It moves only an approved, unpaid claim in progress to waiting for sign-off, and marks the claim as held by the Gateway. The graph then waits at `signoff` as for an approval over the limit, and the handler's sign-off pays it. The sign-off panel then says the Gateway refused the payment, rather than that the payout is over the approval limit. This only happens when the approval limit setting is raised above the Policy's $1,000.
- **Reading the settings late.** `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT` and `UNDERCOVER_MEMORY_ID` are read when a claim's graph is built, so the command line, which loads `.env` after its imports, sees them.
- **Still synchronous, still on Windows:** the bridge uses only a plain event loop of its own, which works with Windows' default loop.

### 2. The context layer

- **A package of its own, `context/`,** beside data governance's seven files, which I don't change: `context/__init__.py`, `context/server.py`, `context/__main__.py` and `context/tests/`.
- **`context/server.py`** reads the seven files once, at import:
  - each file's `source` (its system, owner and review date): the top of a YAML file, or a document's front matter
  - the two documents split at `^## (\d+)\. (.+)$` into sections tagged with their document, number and title. The front matter is the document's source and version, never part of a section
- **Its seven tools,** each read-only, with a one-line docstring and no optional inputs:

  | Tool | Answers with |
  |---|---|
  | `lookup_term(term)` | The term's definition and its wording sections, whatever its case. An unknown term gets the list of terms the glossary defines |
  | `describe_fields(record)` | The data dictionary's fields for `claim`, `policy` or `previous_claim` |
  | `get_plan(plan)` | One plan's limits, waiting periods and deductible, the benefits the deductible applies to, and the add-ons, for `economy`, `premium` or `first` |
  | `get_claim_rules()` | The claim rules |
  | `search_reference_data(query)` | The facts that hold every word of the query, whatever its case, each with its topic |
  | `search_documents(query)` | As the app's operation does today: the sections holding every word, with an excerpt |
  | `read_section(document, number)` | As the app's operation does today. A section that doesn't exist is refused |

  Every answer names its file and that file's source; a search of the documents names each section's file.
- **`build_server()`** makes a FastMCP server, stateless, with JSON responses.
  - On the laptop, `uv run -m context` serves one at `http://127.0.0.1:8006/mcp` with uvicorn, and `npm run dev` starts it as a fourth part.
  - On Lambda, `context.server.handler` builds a fresh server for each request, `Mangum(build_server().streamable_http_app(), lifespan="auto")`, since FastMCP's session manager runs only once. There, DNS rebinding protection is off, because the Function URL's host isn't 127.0.0.1 and its IAM auth guards it. It needs no environment variables and writes no files.
- **A `context` dependency group** in `pyproject.toml` with only what the server needs on Lambda (`mcp`, `mangum`, `pyyaml`). `npm run check` gains `check:context`, which imports `context.server` with only that group, in a temporary environment, like `check:server`. Ruff, pyright, pytest and coverage take in `context/`.
- **The app reads `context/` only while seeding:**
  - The plans go from `context/plans.yaml` into the `records` table, in the same shape as today, so the payout rules don't change.
  - The two documents go into a new `documents` table, with their text, source and version from the front matter.
  - The product stops reading `data/plans.json`, `data/policy_wording.md` and `data/claims_manual.md`, which stay in `data/`. The approval limit still comes from `data/company.json`.
  - `pyyaml` joins the project's dependencies and the `server` group, because `backend.main` imports `backend.seed`.
- **The app's documents go.** `search_documents`, `read_section` and `list_sections` leave the app, so `backend/documents.py` goes too. The agent's API document then has the brief's six operations: `get_claim`, `get_policy`, `get_claim_history`, `calculate_payout`, `record_decision` and `pay_claim`.

### 3. A complete decision record

- **The calculation is kept.** `calculate_payout` stores its result on the claim as the latest calculation of the current attempt. Starting a claim clears it, so a new attempt starts with none.
- **`record_decision` takes `decided_by`**, which the agent fills in and the model never sees:
  - "UnderCover Agent, version <n>" for the claim agent, from the version it's working on
  - "Security check" for the check's referrals, which sit outside the versions
- **Refusals that name section 14**, each a 422 in a message of our own, since Pydantic's messages don't name it and FastAPI's validation `detail` is a list. The request's checks come before the claim is read, so any claim gets the same answer:
  - a blank reason, section or maker
  - an approval that pays nothing
  - a decline or a referral that pays something

  Then the new check: an approval needs a calculation on file for this attempt, and a payout equal to it.
- **The record** gains `calculation` (the lines and payout `calculate_payout` gave, for an approval; none otherwise), `decided_by`, `decided_at` and `manual_version` (from the documents table), named as `context/data_dictionary.yaml` names them. A sign-off still adds who and when.
- **One helper for each test suite** records a matching calculation first and sends the maker, rather than changing every test's payouts:
  - **Backend tests** write the calculation straight onto the claim.
  - **Agent tests and end-to-end tests** use the brief's recipe: one `expense` line under `emergency_medical`. A first calculation of the payout alone shows the plan's deductible; a second, of the payout plus the deductible, comes to the payout, which is then recorded.

### 4. Memory of each customer

- **`agent/memory.py`.** When `UNDERCOVER_MEMORY_ID` is set, the graph gets an `AgentCoreMemoryStore` from `langgraph-checkpoint-aws`, a new dependency, in the AWS CLI's region. The checkpoints stay in Supabase.
- **A `remember` node** after `outcome` saves two events, with the customer as the actor and the claim as the session:
  - the claim (its summary, the benefit claimed, the incident's date and place, and the items) as the customer's message
  - the decision, payout, section and reason as the agent's

  It's in code, every time, never the model's choice. As a node of its own, it runs once even when work carries on after a restart. It saves nothing for a claim the check referred, which ends before it, nor for an evaluation's copy. The story and the documents stay on the claim.
- **`search_memory(query)`** searches only under `/customers/<this claim's customer>`, returns each memory's text, and leaves out the summary of the claim being worked. It's there only with memory on and on a claim that isn't an evaluation's copy, so the scores never depend on memory.
- **When AgentCore can't be reached,** a save logs a warning and the decision stands; a search gives the model the error as a refusal.
- **The instructions** in `backend/instructions/claim.md` name what the agent now has: the context layer's definitions, plans, rules, reference data and documents, and its memory of the customer. They stay written as goals. The claim history in our records still decides repeat claims (manual section 9). The improver's sentence listing the claim agent's tools, in `agent/improver.py`, names the new ones.

### 5. Every step on the claim page

- **New step kinds:** `lookup` (in place of `read`), `memory_search`, `memory_save` and `refusal`, beside `check`, `tool`, `reply` and `error`. They're in `NewStep` in the app and in `dashboard/src/api.ts`.
- **A lookup's source.** A step gains a `source` field, which is empty except on a lookup: what was looked up, its file, and the file's system, owner and review date. The dashboard groups lookups by file from it. It's a required input that may be empty, as `run_id` is on usage, so no input is optional.
- **Each tool call is named as the model saw it on the direct route,** and by its Gateway name (`undercover-context___lookup_term`) on the Gateway route. The agent maps the model's names to the Gateway's there.
- **The claim page**, in the brand's look and the dashboard's plain words:
  - every step as it happens, with lookups saying what and where from, and memory searches and saves with what they found or saved
  - refusals standing out in Coral, labelled as the Gateway's when they are, including the section 14 refusal and the agent's next try
  - a **Context used** panel in place of Sections read: everything looked up in the context layer, once each, grouped by file, with each file's source
  - the **decision panel** with the whole record: the maker, when, the manual's version, and the calculation line by line

### Deployment

`docs/TECH_STACK.md`'s Deployment section gets the context layer's package and handler, the app's package without `context/` (it reads `context/` only while seeding), and the agent's settings: `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT`, `UNDERCOVER_MEMORY_ID`, and the AWS CLI's credentials and region whenever the Gateway or the memory is in use. Nothing in this build creates anything on AWS.

## Phases

Five phases, one for each step of the brief, each committed when its criteria pass. The live runs come last, after one reseed, as the brief asks.

### Phase 1: tools from the Gateway

- [x] `call()` reads `UNDERCOVER_API` as each request is sent, and falls back to `http://127.0.0.1:8000`
- [x] `agent/mcp_call.py`, `agent/direct.py` and `agent/gateway.py` exist, and the model's tools are in `agent/tools.py`, filling in the claim, policy and customer
- [x] Tests on the direct route: the model's tools reach the app, and an app refusal reaches the model as "Refused: <reason>"
- [x] Tests on the Gateway route, through a stand-in Gateway (an MCP server on the laptop that names its tools `<target>___<operation>`):
  - the same tools, with the same names and inputs, as the direct route
  - the payment goes through it
  - an app refusal reaches the model as a refusal
  - a Gateway refusal of a tool is recorded on the claim as the Gateway's, and the work goes on
  - a payment the Gateway refuses leaves the claim waiting for sign-off, and a handler's sign-off then pays it once
- [x] A test signs a request with stand-in AWS credentials and checks the signature header is there, without calling AWS
- [x] `hold_for_signoff` moves only an approved, unpaid claim in progress, needs the agent's key, and isn't in the agent's API document
- [x] The security check and `get_claim` read the same text
- [x] A test builds a graph after setting `UNDERCOVER_GATEWAY_URL`, and it takes the Gateway route
- [x] `docs/CODE_STANDARDS.md` says how the agent reaches the backend, the Gateway and the context layer, with one module for each route
- [x] `npm run check` passes with `.env` moved aside

### Phase 2: the context layer

- [x] `context/server.py` with its seven tools, each with a one-line docstring and no optional inputs; `uv run -m context` serves them at `http://127.0.0.1:8006/mcp`, and `npm run dev` starts it
- [x] Tests call each tool against the real files, including an unknown term, a section that doesn't exist, and a search that finds nothing, and each answer names its file and source
- [x] A test calls `context.server.handler` twice in one process with Function URL events and a Function URL's host: first listing the tools, then calling one. Both succeed
- [x] The `context` group exists, and `npm run check` imports `context.server` with only that group
- [x] Seeding loads the plans from `context/plans.yaml` (the payout tests pass unchanged) and the two documents into the `documents` table with their versions; nothing reads the three `data/` files any more
- [x] `search_documents`, `read_section` and `list_sections` have left the app, and the agent's API document has exactly the six operations
- [x] With `npm run dev` running, the agent's context tools answer on the direct route
- [x] `npm run check` passes with `.env` moved aside

### Phase 3: a complete decision record

- [x] `calculate_payout` keeps the latest calculation of the claim's attempt, and starting a claim clears it
- [x] Tests for each refusal, each naming section 14: a blank reason, section or maker; an approval paying nothing; a decline or a referral paying something; an approval with no calculation; an approval whose payout differs from its calculation
- [x] Tests for a complete approval with its calculation, a decline, a referral by the security check, and the maker and the manual's version on each record
- [x] The agent fills in `decided_by`, and the model's `record_decision` tool has no such input
- [x] Each suite's helper records a calculation first; the existing tests keep their payouts
- [x] `npm run check` passes with `.env` moved aside

### Phase 4: memory of each customer

- [x] `langgraph-checkpoint-aws` is a dependency, and `agent/memory.py` builds the store from `UNDERCOVER_MEMORY_ID` in the AWS CLI's region
- [x] Tests with a stand-in store:
  - after a decision, two events are saved: the claim's details as the customer's, and the decision as the agent's
  - nothing is saved for a claim the check referred, or for an evaluation's copy
  - a search stays under the claim's customer and leaves out this claim's own summary
  - with memory off, there's no `search_memory` tool, nor on an evaluation's copy
  - a store that can't be reached leaves the decision standing and gives the model a refusal
- [x] `backend/instructions/claim.md` and the improver's sentence name the new tools
- [x] With `npm run dev` running and no `UNDERCOVER_MEMORY_ID`, the agent's graph has no memory tool
- [x] `npm run check` passes with `.env` moved aside

### Phase 5: every step on the claim page

- [x] The app and `dashboard/src/api.ts` know the new step kinds, and a step carries its lookup's source
- [x] Vitest covers each kind of step, the Context used panel grouped by file with sources, a refusal labelled as the Gateway's, and the decision panel with its calculation
- [x] The end-to-end tests pass with the new decision record and panels
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md` (with its Deployment section), `docs/PROCESS.md`, `docs/CODE_STANDARDS.md`, `docs/STATUS.md` and `data/README.md` describe the product as it now is
- [x] `npm run check` passes with `.env` moved aside

### After Phase 5: the live runs

After one `npm run seed`, with `npm run dev` on the default model, on the direct route and with memory off. You start the runs; I check them.

- [ ] You run `uv run -m agent CLM-1005`, then `uv run -m agent CLM-1006`. Each is decided with a complete record: maker, time, manual version, and a calculation for an approval
- [ ] You start a dispatch from the dashboard, which works the rest of the queue as before, CLM-1901 included
- [ ] You start an evaluation of the evaluation set's tiny five
- [ ] Signed in as Dana, CLM-1005's and CLM-1006's pages show the tool calls, the lookups with where each came from, the Context used panel, and the decision with its calculation. No Playwright MCP server is connected in this session, so I check the pages with a Playwright script in the scratchpad and its screenshots, as for SECURE
- [ ] What the runs spent

## Questions and choices for you

- **The dispatch at N=25.** The brief asks for 25 claim agents at once, but OpenRouter limits this account to 20 requests a minute (`docs/PROCESS.md`). I'd run it at 5, as before.
- **SECURE's live checks are still open:** CLM-1001 from the command line, the dispatch, the tiny evaluation, and Marcus then Dana on a held payout. They need a fresh queue too. I'd fold them into this plan's live runs, after its one reseed, rather than run them first and reseed twice. The dispatch above refers CLM-1901, and a held payout from it serves the sign-off check.
- **`read_section`'s inputs.** Decided on 28 December: `policy_wording` or `claims_manual`, and the number as an integer, as the notebook calls it.

## Risks to raise

- **The agent changes how it reads.** It loses `list_sections` and gains seven context tools and the section 14 check. It may make more model calls on each claim, closer to our cap of 30, and decide some claims differently. The tiny evaluation shows whether accuracy moves.
- **The security check reads more.** It now reads the whole `get_claim` text, policy and history included, not only the claim. That costs a little more and might change what it flags; the dispatch and the tiny five show it.
- **A new dependency.** `langgraph-checkpoint-aws` has to agree with our LangGraph version. If `uv add` can't resolve it, I stop and ask rather than pin around it.
- **The Gateway route is only tested with stand-ins here.** The real Gateway is in the notebook, after this build. The stand-in follows what the brief's notes say the real one does.
- **The reseed clears the queue's decisions and today's runs.** Nothing from IMPROVE or SECURE remains to lose that STATUS doesn't record.

## Cost

Only the live runs call models; nothing here touches AWS:

- 26 claims in the dispatch, with more tool calls each than before: about $0.04, with their security checks under a cent
- the tiny evaluation and its judge: about $0.01
- CLM-1005 and CLM-1006 from the command line: under a cent

About $0.06 in all.
