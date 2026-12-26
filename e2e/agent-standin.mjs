// A stand-in for the agent's service in the end-to-end tests: it records each
// resume, each start of a dispatch, evaluation or round, and each review.
import { createServer } from "node:http";

const resumed = [];
const started = [];
const reviewed = [];

const send = (response, status, body) => {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
};

const read = async (request) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  return JSON.parse(text);
};

createServer(async (request, response) => {
  const url = request.url ?? "";
  const match = /^\/api\/claims\/([^/]+)\/resume$/.exec(url);
  const review = /^\/api\/rounds\/(\d+)\/review$/.exec(url);
  if (request.method === "POST" && review) {
    reviewed.push({ round_id: Number(review[1]), ...(await read(request)) });
    send(response, 202, { status: "accepted" });
  } else if (request.method === "POST" && match) {
    resumed.push(match[1]);
    send(response, 202, { status: "accepted" });
  } else if (
    request.method === "POST" &&
    ["/api/dispatches", "/api/evaluations", "/api/rounds"].includes(url)
  ) {
    started.push({ path: url, body: await read(request) });
    send(response, 202, { status: "accepted" });
  } else if (url === "/api/resumed") {
    send(response, 200, resumed);
  } else if (url === "/api/reviewed") {
    send(response, 200, reviewed);
  } else if (url === "/api/started") {
    send(response, 200, started);
  } else if (url === "/api/health") {
    send(response, 200, { status: "ok" });
  } else {
    send(response, 404, { detail: "Not found" });
  }
}).listen(8003, "127.0.0.1");
