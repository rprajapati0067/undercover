// Stand-ins for the two outside services in the end-to-end tests. Supabase Auth:
// it signs in our three handlers with one password, signing tokens with a key of
// its own, and serves the public key the backend checks them with. The judge:
// OpenRouter's Decisions endpoint, which grades every claim a B with both checks.
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { createServer } from "node:http";

export const PASSWORD = "e2e-password";
const EMAILS = [
  "dana.whitfield@undercover.example",
  "marcus.oyelaran@undercover.example",
  "priya.raman@undercover.example",
];

const { publicKey, privateKey } = generateKeyPairSync("ec", {
  namedCurve: "P-256",
});
const kid = createHash("sha256")
  .update(publicKey.export({ format: "der", type: "spki" }))
  .digest("hex")
  .slice(0, 16);
const jwks = {
  keys: [
    { ...publicKey.export({ format: "jwk" }), kid, alg: "ES256", use: "sig" },
  ],
};

const base64url = (value) => Buffer.from(value).toString("base64url");

const token = (email) => {
  const now = Math.floor(Date.now() / 1000);
  const header = base64url(JSON.stringify({ alg: "ES256", typ: "JWT", kid }));
  const claims = base64url(
    JSON.stringify({
      email,
      aud: "authenticated",
      role: "authenticated",
      sub: email,
      iat: now,
      exp: now + 3600,
    }),
  );
  const signature = sign("sha256", Buffer.from(`${header}.${claims}`), {
    key: privateKey,
    dsaEncoding: "ieee-p1363",
  });
  return `${header}.${claims}.${base64url(signature)}`;
};

const session = (email) => {
  const now = Math.floor(Date.now() / 1000);
  return {
    access_token: token(email),
    token_type: "bearer",
    expires_in: 3600,
    expires_at: now + 3600,
    refresh_token: `refresh-${email}`,
    user: {
      id: email,
      aud: "authenticated",
      role: "authenticated",
      email,
      app_metadata: {},
      user_metadata: {},
      created_at: new Date().toISOString(),
    },
  };
};

const send = (request, response, status, body) => {
  response.writeHead(status, {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": request.headers.origin ?? "*",
    "Access-Control-Allow-Headers":
      request.headers["access-control-request-headers"] ?? "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  });
  response.end(JSON.stringify(body));
};

const read = async (request) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  return text ? JSON.parse(text) : {};
};

createServer(async (request, response) => {
  const url = new URL(request.url ?? "/", "http://127.0.0.1");
  if (request.method === "OPTIONS") return send(request, response, 204, {});
  if (url.pathname === "/auth/v1/.well-known/jwks.json")
    return send(request, response, 200, jwks);
  if (url.pathname === "/auth/v1/token" && request.method === "POST") {
    const body = await read(request);
    if (EMAILS.includes(body.email) && body.password === PASSWORD)
      return send(request, response, 200, session(body.email));
    return send(request, response, 400, {
      error: "invalid_grant",
      error_description: "Invalid login credentials",
    });
  }
  if (url.pathname === "/api/alpha/decisions" && request.method === "POST") {
    await read(request);
    return send(request, response, 200, {
      model: "typesafe/jev-1.13",
      answers: {
        grade: {
          type: "score",
          score: 2.1,
          probabilities: { 0: 0.05, 1: 0.15, 2: 0.6, 3: 0.2 },
        },
        same_grounds: { type: "noul", noul: 0.8 },
        same_section: { type: "noul", noul: 0.7 },
      },
      usage: { input_tokens: 200, output_tokens: 3, cost: 0.00002 },
    });
  }
  if (url.pathname === "/auth/v1/logout")
    return send(request, response, 204, {});
  if (url.pathname === "/health")
    return send(request, response, 200, { status: "ok" });
  return send(request, response, 404, { error: "not found" });
}).listen(8004, "127.0.0.1");
