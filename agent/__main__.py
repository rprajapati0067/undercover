"""Run the UnderCover Agent: uv run -m agent [CLAIM_ID] [--cap N]."""

import argparse

from agent.queue_agent import run_one, run_queue

parser = argparse.ArgumentParser(prog="uv run -m agent")
parser.add_argument("claim_id", nargs="?", help="work only this claim")
parser.add_argument("--cap", type=int, default=0, help="work at most this many claims")
args = parser.parse_args()
print(run_one(args.claim_id) if args.claim_id else run_queue(args.cap))
