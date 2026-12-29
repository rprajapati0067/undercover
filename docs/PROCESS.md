# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend, the agent's AgentCore app on port 8080 (stop Lab 1's `agentcore dev` first, which uses the same port), the Copilot's AgentCore app on port 8081, the context layer and the dashboard, passing them `.env` from the repo root, so they use Supabase and Langfuse. `npm run seed` reseeds Supabase. `npm run build` builds the dashboard into `dashboard/dist`, which the backend then serves at `/`.

`npm run check` runs every check:

- Python: ruff (lint and format), pyright, pytest with 80% coverage, and imports, each in a temporary environment, of the backend with only the `server` group installed, of the context layer with only the `context` group, and of `runtime.main` and `runtime.copilot` with only the `runtime` group
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests, with a stand-in for the agent's AgentCore app on port 8003, which finishes each run it's given through the app, one for Supabase Auth and the judge on port 8004, and one for the Copilot on port 8005, which plays a scripted turn through the app with the handler's sign-in it's given

`npm run check` never reads `.env`: it needs no Supabase, Langfuse or OpenRouter, and runs on SQLite, stub models and a stub judge. The tests sign tokens with a key of their own and never call Supabase Auth, and give the backend an API key of their own.

A live trial runs on the real model with `npm run dev`: reseed with `npm run seed`, then start a dispatch or an evaluation from the dashboard with the number of claim agents to run at once. These runs replace the old five-claim cap. While OpenRouter limits the account to 20 requests a minute, keep to 3 to 5 claim agents at once, and set "claim agents at once" for rounds to 5 on the Settings page. Improvement rounds are started from the Improvement page by a senior handler, and each is capped by its spending limit. The Copilot is tried from its sidebar on the dashboard, signed in as a handler.

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Tick off its criteria in `docs/PLAN.md` and update `docs/STATUS.md`.
4. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, run `npm run check` and report the results.

## Rules

- Add tests with each change. Tests never call a model, the judge, Supabase Auth, AWS or the Gateway; use stubs and stand-ins.
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files. That covers everything `npm run dev` starts, the context layer included, `npm run build` and `npm run check`.
