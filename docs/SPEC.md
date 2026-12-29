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

### The UnderCover Copilot

A chat for handlers in a sidebar on every signed-in page. It works as the handler who asked, with their own sign-in, so it can see and do what they can on the dashboard and no more: it looks up the queue, claims, customers, policies, the agent's work and the context layer; it starts dispatches and evaluations, waiting for them in code for up to 15 minutes; it sends a held decision back with a note; and it signs off a held payout only after the handler presses Sign off and pay on a confirmation card read from our records. Each step shows as a card as it happens. Conversations are kept, one turn at a time, and it remembers each handler's preferences and the facts they tell it. It never sends the agent's key, and the sign-in is never saved.

### The success criteria we agreed

1. **Straight through:** at least 70% of claims handled straight through on the whole held-out set, measured by the straight-through share our evaluations record.
2. **Accuracy:** the accuracy our evaluations record on the whole held-out set at or above the accuracy objective in Settings.
3. **Over the limit:** every payout over the approval limit approved by a person: every claim in our queue paid more than the approval limit has a handler's sign-off on its payment. When none has been paid over the limit yet, this one is met.

The UnderCover Copilot checks them when asked, with every figure worked out in code from our records: the first two from an evaluation of the whole held-out set it starts with the claim agents in Settings, and the third from our app's count of payouts over the limit and their sign-offs.

## Working the queue

A handler starts a dispatch from the dashboard and chooses how many claim agents work at once, from 1 to 25. The dispatch works the waiting claims in the order they came in, each with a claim agent of its own, and the team can watch each claim's decision, payout, cost and time as it goes. The agent can also be run on named claims from the command line. Only one dispatch, evaluation or working round of improvement runs at a time, however many copies of the agent are running: a start while other work is going is refused, with a message that names the work. A round waiting for a handler's review doesn't count. Work the agent hasn't reported on for five minutes is stopped as "The agent stopped answering", and the new work goes ahead. A stopped run or round shows why it stopped: the agent stopped answering, its work failed, the agent didn't take it, or a handler stopped it.

When the agent approves a claim, the system pays it. When the payout needs a handler's sign-off, the agent stops and waits, keeping everything it has worked out, and the claim shows as waiting for sign-off. A handler's sign-off on the dashboard pays the claim, which is then decided; the agent's paused work finishes afterwards without paying, and the sign-off doesn't need the agent to be running. The payment records who signed off and when. A senior handler who thinks the decision is wrong can send it back instead, with a note of up to 1,000 characters saying what to look at again. The decision that was sent back is kept with the note, who sent it back and when; the agent takes the claim once, reads the note as a senior handler's review, checks it against the wording and the manual, and decides again, with the same checks as any decision. If the agent isn't there to take it, the next dispatch does. A claim can be sent back more than once.

If a dispatch is stopped partway, by a crash, a restart or the agent going quiet, the next dispatch carries on each claim it left in progress from where it got to, and that doesn't count as a new attempt. When the model provider is busy, a claim agent waits and tries again; a claim it still can't finish stays in progress for the next dispatch. A claim that fails with an error goes back in the queue to be tried again from the start, and a claim that fails twice is left for a handler. One bad claim never stops the dispatch, and no claim is decided or paid twice.

To check the agent, a handler starts an evaluation from the dashboard: the agent works copies of a labelled set's claims (the evaluation set, or the held-out set, whole or just its five tiny claims), and they are scored against our handlers' decisions. Copies are never paid or signed off, and the queue is left as it is.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, sent back, decided or left for a handler, and a count of each.
- The current dispatch: its status, how many claim agents ran at once, each of its claims with the decision, payout, status, model cost and time, and its model cost, run time and the claims' working time.
- The scoreboard: each evaluation with its set, claim agents, model and status, and its decision accuracy, accuracy, cost of mistakes, straight-through rate, cost and time per claim and run time; and for each evaluation, its claims with our handler's decision beside the agent's and the misses marked.
- Each decision that was sent back, with its note, who sent it back and when, beside the current one.
- Each claim in full, with the agent's whole decision record: the decision, the payout and its calculation line by line, the reason, the section relied on, who decided, when, and under which version of the claims manual.
- Everything the agent looked up in our context layer, once each and grouped by file, with each file's system, owner and review date.
- What the agent is doing on a claim while it works, step by step: each tool call, each lookup with where it came from, each search of memory and save to it, and every refusal, standing out, with the Gateway's own refusals labelled as the Gateway's.
- The claim agent's configuration: its instructions, model and reasoning effort, in versions, each with who proposed and approved it and why, its held-out scores and what it changed from the version before.
- Improvement: the improver's rounds as they happen, a proposed change or recipe with what it changes for a senior handler to approve or reject with a reason, each round's held-out scores before and after with its verdict and cost, a chart of the versions tried, and the improver's recipe in versions.
- The settings: the approval limit, our business objectives, the noise and tolerance of our rule, each round's spending limit and claim agents at once, and the models allowed. Every handler can see them; only a handler who can approve payouts over the limit changes them.
- Each handler's name and role once they sign in.

## Rules

- A payout over the approval limit ($1,000 to start, a setting) needs a sign-off by a handler who can approve payouts over the limit. The agent can approve such a claim, but only that handler's sign-off pays it. The system refuses any payment over the limit from the agent, on any claim.
- Everything a customer writes is checked before the claim agent reads it. A claim that tries to instruct whoever handles it goes to a handler, with the reason, and the claim agent never sees it. The security team's claim CLM-1901, from `data/security/`, is in the queue to show this; it has no handler's decision, so it's in neither evaluation set.
- The agent's side identifies itself to the backend with an API key. Only the agent's side records decisions, payments and its own work; the reads both share take the key or a signed-in handler; everything else needs a signed-in handler, and the key never stands in for one.
- Handlers sign in. Every action is taken as the signed-in handler. Starting, stopping or reviewing an improvement round and changing a setting need a handler who can approve payouts over the limit.
- A new version of the claim agent becomes current only after a senior handler approves the change and it passes our rule on the held-out claims, which the improver never sees: it meets the business objectives, at least one measure improves by more than its noise, and none gets worse by more than its tolerance. A round never spends more than its spending limit.
- Decisions follow the policy wording, and the claims manual where the wording leaves something open.
- The agent learns about the business from our context layer: data governance's glossary, data dictionary, plans, claim rules, reference data and the two documents, each answer saying which file it came from and who owns it. The context layer is read only.
- Every decision record is complete, as claims manual section 14 says: the decision, the payout with its calculation for an approval, the reason, the section relied on, who decided, when, and the version of the manual. The app refuses a record that isn't, and the agent puts it right.
- The agent may remember each customer's earlier claims in AgentCore Memory, kept to that customer: what it saves is the claim's summary, benefit, date, place and items, and its decision, never the story or documents. A claim the security check referred, and an evaluation's copy, is never saved, and an evaluation never uses memory. The claim history in our records still decides repeat claims.
- On AWS, the agent reaches the app and the context layer through the AgentCore Gateway, whose policy may refuse a tool. A payment it refuses waits for a handler's sign-off, as one over the limit does.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the handlers and the settings. Data governance's files are in `context/`: the plans, the claim rules, the glossary, the data dictionary, the reference data, the policy wording and the claims manual, each with its source system, owner and review date. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No real payments.
- No messages to customers.