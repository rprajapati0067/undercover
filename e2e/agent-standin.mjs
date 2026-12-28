// A stand-in for the agent's AgentCore app in the end-to-end tests. It answers
// /invocations as the agent does, refusing a request without the agent's key, and
// records each payload by its operation: resumes, work and reviews. It finishes each
// run it's given at once, through the app, so the next start isn't refused; a spec
// plays a round out itself.
import { createServer } from "node:http";

const key = process.env.UNDERCOVER_API_KEY ?? "";
const app = process.env.UNDERCOVER_API ?? "";
const resumed = [];
const started = [];
const reviewed = [];
const WORK = ["work_run", "work_round"];

const send = (response, status, body) => {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
};

const read = async (request) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  return JSON.parse(text);
};

const record = (payload) => {
  if (payload.operation === "resume_claim") resumed.push(payload.claim_id);
  else if (payload.operation === "carry_round_on") reviewed.push(payload);
  else if (WORK.includes(payload.operation)) started.push(payload);
};

const finish = async (payload) => {
  if (payload.operation !== "work_run") return;
  await fetch(`${app}/api/runs/${String(payload.run_id)}/finish`, {
    method: "POST",
    headers: { "X-API-Key": key },
  });
};

createServer(async (request, response) => {
  const url = request.url ?? "";
  if (request.method === "POST" && url === "/invocations") {
    if (request.headers.authorization !== `Bearer ${key}`) {
      send(response, 401, { error: "The agent's key is missing or wrong" });
      return;
    }
    const payload = await read(request);
    record(payload);
    send(response, 200, { accepted: true });
    setTimeout(() => void finish(payload), 100); // once the app has its answer
  } else if (url === "/ping") {
    send(response, 200, { status: "Healthy" });
  } else if (url === "/api/resumed") {
    send(response, 200, resumed);
  } else if (url === "/api/reviewed") {
    send(response, 200, reviewed);
  } else if (url === "/api/started") {
    send(response, 200, started);
  } else {
    send(response, 404, { error: "Not found" });
  }
}).listen(8003, "127.0.0.1");
