// A stand-in for the agent's AgentCore app in the end-to-end tests. It answers
// /invocations as the agent does, refusing a request without the agent's key, and
// records each payload by its operation: resumes, starts and reviews.
import { createServer } from "node:http";

const key = process.env.UNDERCOVER_API_KEY ?? "";
const resumed = [];
const started = [];
const reviewed = [];
const STARTS = ["start_dispatch", "start_evaluation", "start_round"];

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
  else if (payload.operation === "review_proposal") reviewed.push(payload);
  else if (STARTS.includes(payload.operation)) started.push(payload);
};

createServer(async (request, response) => {
  const url = request.url ?? "";
  if (request.method === "POST" && url === "/invocations") {
    if (request.headers.authorization !== `Bearer ${key}`) {
      send(response, 401, { error: "The agent's key is missing or wrong" });
      return;
    }
    record(await read(request));
    send(response, 200, { accepted: true });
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
