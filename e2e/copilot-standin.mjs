// A stand-in for the Copilot's AgentCore app in the end-to-end tests. It answers
// /invocations at once, as the Copilot does, then plays a scripted turn through the
// app with the handler's sign-in it was given: a lookup, an action (a dispatch, which
// the agent's stand-in finishes), a refusal and a confirmation for the claim named in
// the question; an answer to the confirmation signs off and pays, or doesn't, and
// ends the turn with a formatted answer. It never sends the agent's key.
import { createServer } from "node:http";

const app = process.env.UNDERCOVER_API ?? "";
const PAUSE_MS = 300; // between steps, so each card arrives as it happens
const claims = new Map(); // the claim each turn is about, by turn
const payloads = [];

const send = (response, status, body) => {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
};

const read = async (request) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  return JSON.parse(text);
};

const pause = () => new Promise((resolve) => setTimeout(resolve, PAUSE_MS));

// Call the app as the handler; give back its status and its answer
async function call(signIn, method, path, body) {
  const response = await fetch(`${app}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${signIn}`,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return { ok: response.ok, answer: await response.json() };
}

// One tool call as a card: started, then done or refused with what came back
async function step(payload, tool, kind, mainInput, work) {
  const { sign_in: signIn, turn_id: turnId } = payload;
  const started = Date.now();
  const { answer: card } = await call(
    signIn,
    "POST",
    `/api/copilot/turns/${String(turnId)}/steps`,
    { tool, kind, main_input: mainInput, asked: JSON.stringify({ mainInput }) },
  );
  await pause();
  const { ok, answer } = await work();
  await call(
    signIn,
    "POST",
    `/api/copilot/steps/${String(card.step_id)}/finish`,
    {
      state: ok ? "done" : "refused",
      answer: ok ? JSON.stringify(answer) : String(answer.detail),
      source: null,
      seconds: (Date.now() - started) / 1000,
    },
  );
  return answer;
}

async function playTurn(payload) {
  const signIn = payload.sign_in;
  const claimId = /CLM-\d+/.exec(payload.question)?.[0] ?? "CLM-1010";
  claims.set(payload.turn_id, claimId);
  const claim = await step(payload, "get_claim", "claims", claimId, () =>
    call(signIn, "GET", `/api/claims/${claimId}`),
  );
  await step(payload, "start_dispatch", "action", "2", () =>
    call(signIn, "POST", "/api/dispatches", { concurrency: 2 }),
  );
  await step(payload, "send_back", "action", "CLM-1012", () =>
    call(signIn, "POST", "/api/claims/CLM-1012/sendback", {
      note: "Look again",
    }),
  );
  await pause();
  await call(
    signIn,
    "POST",
    `/api/copilot/turns/${String(payload.turn_id)}/pause`,
    {
      card: {
        claim_id: claimId,
        customer: claim.customer.name,
        amount: claim.payout,
        reason: claim.reason,
      },
    },
  );
}

const dollars = (amount) =>
  amount.toLocaleString("en-US", { style: "currency", currency: "USD" });

async function playAnswer(payload) {
  const signIn = payload.sign_in;
  const claimId = claims.get(payload.turn_id);
  let text = `I haven't signed off ${claimId}. What would you like instead?`;
  if (payload.answer === "sign_off") {
    const paid = await step(payload, "sign_off_claim", "action", claimId, () =>
      call(signIn, "POST", `/api/claims/${claimId}/signoff`),
    );
    text = [
      `Signed off and paid ${claimId}.`,
      "",
      "| Claim | Paid | Signed off by |",
      "|---|---|---|",
      `| ${claimId} | ${dollars(paid.payout)} | ${paid.signed_off_by} |`,
    ].join("\n");
  }
  await call(
    signIn,
    "POST",
    `/api/copilot/turns/${String(payload.turn_id)}/end`,
    {
      answer: text,
      model_calls: 4,
      cost: 0.0042,
    },
  );
}

createServer(async (request, response) => {
  const url = request.url ?? "";
  if (request.method === "POST" && url === "/invocations") {
    const payload = await read(request);
    const keyed =
      "x-api-key" in request.headers || "authorization" in request.headers;
    payloads.push({ ...payload, sign_in: "(kept out)", keyed });
    send(response, 200, { accepted: true });
    const play = payload.operation === "answer" ? playAnswer : playTurn;
    if (payload.operation !== "health")
      setTimeout(() => void play(payload), 100);
  } else if (url === "/ping") {
    send(response, 200, { status: "Healthy" });
  } else if (url === "/api/payloads") {
    send(response, 200, payloads);
  } else {
    send(response, 404, { error: "Not found" });
  }
}).listen(8005, "127.0.0.1");
