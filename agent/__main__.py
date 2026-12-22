"""Run the UnderCover Agent: uv run -m agent [CLAIM_ID ...] [--cap N]."""

import argparse

from dotenv import load_dotenv

load_dotenv(override=True)

from agent import tracing  # noqa: E402
from agent.queue_agent import carry_on_stopped, run_claims, run_queue  # noqa: E402

parser = argparse.ArgumentParser(prog="uv run -m agent")
parser.add_argument("claim_ids", nargs="*", help="work only these claims, in one run")
parser.add_argument("--cap", type=int, default=0, help="work at most this many claims")
args = parser.parse_args()
for line in carry_on_stopped():
    print(line)
print(run_claims(args.claim_ids) if args.claim_ids else run_queue(args.cap))
tracing.flush()
