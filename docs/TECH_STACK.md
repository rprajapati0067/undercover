# Tech stack

- `backend/`: FastAPI and SQLite. It enforces the claim lifecycle, the sign-off on payouts over $1,000, the cap on a run and the check for missed claims, and serves the policy wording and the claims manual by section. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: LangChain's `create_agent` on OpenRouter, with no other agent framework. A queue agent runs the queue with a to-do list and hands each claim to a claim agent, a subagent built fresh for each claim with one entry point that takes a claim id and a thread id. Both reach claims, documents and their instructions only through the backend's API. LangChain middleware records each step on the claim, passes the backend's refusals back to the model, retries model errors and timeouts, and limits the model calls on a claim. It uses `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
