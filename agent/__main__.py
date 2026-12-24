"""Work named claims with the UnderCover Agent: uv run -m agent CLAIM_ID [...]."""

import argparse

from dotenv import load_dotenv

load_dotenv(override=True)

from agent import tracing  # noqa: E402
from agent.main import work_claim  # noqa: E402

parser = argparse.ArgumentParser(prog="uv run -m agent")
parser.add_argument("claim_ids", nargs="+", help="the claims to work, one by one")
args = parser.parse_args()
for claim_id in args.claim_ids:
    print(work_claim(claim_id, None), flush=True)
tracing.flush()
