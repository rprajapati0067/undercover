# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history, and the sections of the policy wording and the claims manual it needs
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

## Working the queue

One run of the agent works the whole queue: it chooses the order, plans its work as a to-do list and keeps the list up to date, hands each claim to a fresh helper that works that one claim and reports back in a line, and finishes with a short summary for the handlers. A run can be capped at a number of claims, with the rest left waiting, and the agent can also be run on one named claim.

When the agent approves a claim, the system pays it. When the payout needs a handler's sign-off, the agent stops and waits, keeping everything it has worked out, and the claim shows as waiting for sign-off. As soon as a handler signs off on the dashboard, the agent picks the claim up from where it stopped and pays it; between the sign-off and the payment the claim shows as in progress. If the agent isn't running at that moment, it picks the claim up the next time it runs. The payment records who signed off and when. For now a handler can only sign off; rejecting a held payout comes later.

If the agent is stopped partway through a claim, by a crash, a restart or Ctrl-C, it carries on with that claim from where it got to the next time it runs, and that doesn't count as a new attempt. A queue run that was stopped is finished by the next run. A claim that fails with an error goes back in the queue to be tried again from the start, and a claim that fails twice is left for a handler. One bad claim never stops the run or leaves a claim stuck in progress, and no claim is decided or paid twice. Before it finishes, the agent checks that it has not missed a waiting claim within its cap.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, decided or left for a handler.
- The to-do list for the current run, with each item to do, in progress, done or left for a handler, and the run's summary.
- Each claim in full, with the agent's decision and its reasons, and the sections of the wording and the manual it read.
- What the agent is doing on a claim while it works, step by step.
- The agent's instructions for running the queue and for working a claim, read only.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording, and the claims manual where the wording leaves something open.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.