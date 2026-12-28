# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. We need to run pykit and ruff sanity check on code quality after we make changes.
8. How the agent reaches the backend: its bookkeeping (a claim's start, steps, usage and failures, the security check, runs, versions and the improver) always goes straight to the app with `call()` in `agent/backend_api.py` and the API key. The model's tools and the payment take one of two routes, one module each, with the same `call_tool(target, operation, arguments)`: `agent/direct.py` (the app over HTTP with the key, and the context layer over MCP) and `agent/gateway.py` (everything as the AgentCore Gateway's MCP tools, signed for AWS). `agent/mcp_call.py` is the one way to call an MCP tool. The tools themselves are in `agent/tools.py`.
9. The agent is an AgentCore app with one entrypoint (`agent/entrypoint.py`). A new operation is a Pydantic model with every input required, added to the payload's union and to `OPERATIONS`; it answers at once and does its work through `in_background()`, never at import. The agent imports nothing from `backend/`, and anything new it imports goes in the `runtime` group. The app creates the work and keeps one at a time with `claim_the_slot()` in `backend/work.py`, then asks the agent with `ask()` in `backend/agent_service.py`, which undoes what the agent didn't take; the agent works by id and never creates, records or stops work but its own.
