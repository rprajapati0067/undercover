// A stand-in for the agent's service in the end-to-end tests: it records each resume.
import { createServer } from "node:http";

const resumed = [];

const send = (response, status, body) => {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
};

createServer((request, response) => {
  const match = /^\/api\/claims\/([^/]+)\/resume$/.exec(request.url ?? "");
  if (request.method === "POST" && match) {
    resumed.push(match[1]);
    send(response, 202, { status: "accepted" });
  } else if (request.url === "/api/resumed") {
    send(response, 200, resumed);
  } else if (request.url === "/api/health") {
    send(response, 200, { status: "ok" });
  } else {
    send(response, 404, { detail: "Not found" });
  }
}).listen(8003, "127.0.0.1");
