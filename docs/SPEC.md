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

A handler starts a dispatch from the dashboard and chooses how many claim agents work at once, from 1 to 25. The dispatch works the waiting claims in the order they came in, each with a claim agent of its own, and the team can watch each claim's decision, payout, cost and time as it goes. The agent can also be run on named claims from the command line. Only one dispatch or evaluation runs at a time.

When the agent approves a claim, the system pays it. When the payout needs a handler's sign-off, the agent stops and waits, keeping everything it has worked out, and the claim shows as waiting for sign-off. As soon as a handler signs off on the dashboard, the agent picks the claim up from where it stopped and pays it; between the sign-off and the payment the claim shows as in progress. If the agent isn't running at that moment, it picks the claim up the next time a dispatch runs. The payment records who signed off and when. For now a handler can only sign off; rejecting a held payout comes later.

If a dispatch is stopped partway, by a crash or a restart, the next dispatch carries on each claim it left in progress from where it got to, and that doesn't count as a new attempt. When the model provider is busy, a claim agent waits and tries again; a claim it still can't finish stays in progress for the next dispatch. A claim that fails with an error goes back in the queue to be tried again from the start, and a claim that fails twice is left for a handler. One bad claim never stops the dispatch, and no claim is decided or paid twice.

To check the agent, a handler starts an evaluation from the dashboard: the agent works copies of a labelled set's claims (the evaluation set, or the held-out set, whole or just its five tiny claims), and they are scored against our handlers' decisions. Copies are never paid or signed off, and the queue is left as it is.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, decided or left for a handler, and a count of each.
- The current dispatch: its status, how many claim agents ran at once, each of its claims with the decision, payout, status, model cost and time, and its model cost, run time and the claims' working time.
- The scoreboard: each evaluation with its set, claim agents, model and status, and its decision accuracy, accuracy, cost of mistakes, straight-through rate, cost and time per claim and run time; and for each evaluation, its claims with our handler's decision beside the agent's and the misses marked.
- Each claim in full, with the agent's decision and its reasons, and the sections of the wording and the manual it read.
- What the agent is doing on a claim while it works, step by step.
- The claim agent's configuration: its instructions, model and reasoning effort, in versions, each with who proposed and approved it and why, its held-out scores and what it changed from the version before.
- Improvement: the improver's rounds as they happen, a proposed change or recipe with what it changes for a senior handler to approve or reject with a reason, each round's held-out scores before and after with its verdict and cost, a chart of the versions tried, and the improver's recipe in versions.
- The settings: the approval limit, our business objectives, the noise and tolerance of our rule, each round's spending limit and claim agents at once, and the models allowed. Every handler can see them; only a handler who can approve payouts over the limit changes them.
- Each handler's name and role once they sign in.

## Rules

- A payout over the approval limit ($1,000 to start, a setting) needs a sign-off by a handler who can approve payouts over the limit. The agent can approve such a claim, but the payment waits until that handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Handlers sign in. Every action is taken as the signed-in handler. Starting, stopping or reviewing an improvement round and changing a setting need a handler who can approve payouts over the limit.
- A new version of the claim agent becomes current only after a senior handler approves the change and it passes our rule on the held-out claims, which the improver never sees: it meets the business objectives, at least one measure improves by more than its noise, and none gets worse by more than its tolerance. A round never spends more than its spending limit.
- Decisions follow the policy wording, and the claims manual where the wording leaves something open.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No real payments.
- No messages to customers.