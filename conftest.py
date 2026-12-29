import itertools
import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool

from agent import backend_api, checkpoint, direct, entrypoint, main, mcp_call
from agent.copilot.graph import answer_turn, build, work_turn
from agent.copilot.tools import Context
from backend import agent_service, auth, improvement, judge, work
from backend.db import claims, engine, rounds, runs
from backend.main import app
from backend.seed import seed
from context.server import TOOLS, build_server

OUTSIDE_KEYS = (
    "DATABASE_URL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_BASE_URL",
    "MODEL_NAME",
    "UNDERCOVER_AGENT_RUNTIME",
    "UNDERCOVER_COPILOT_RUNTIME",
)
NO_AGENT = "http://127.0.0.1:9"
API_KEY = "test-agent-key-0123456789abcdef0123456789abcdef"
AGENT = {"X-API-Key": API_KEY}
BEARER = {"Authorization": f"Bearer {API_KEY}"}  # the app's key, sent to the agent
SIGNING_KEY = ec.generate_private_key(ec.SECP256R1())
EMAILS = {
    "dana": "dana.whitfield@undercover.example",
    "marcus": "marcus.oyelaran@undercover.example",
}


def token(email: str, key=SIGNING_KEY, **changes) -> str:
    """A Supabase Auth access token for an email, signed by the tests' key."""
    claims = {"email": email, "aud": "authenticated", "exp": time.time() + 3600}
    return jwt.encode(claims | changes, key, algorithm="ES256")


def signed_in(name: str) -> dict[str, str]:
    """The headers of a request from a signed-in handler."""
    return {"Authorization": f"Bearer {token(EMAILS[name])}"}


def verdict(score=2.2, probabilities=None, grounds=0.9, section=0.8, cost=0.0001):
    """A response from the judge, as the openrouter package returns it."""
    probabilities = probabilities or {"0": 0.05, "1": 0.1, "2": 0.6, "3": 0.25}
    return SimpleNamespace(
        answers={
            "grade": SimpleNamespace(score=score, probabilities=probabilities),
            "same_grounds": SimpleNamespace(noul=grounds),
            "same_section": SimpleNamespace(noul=section),
        },
        usage=SimpleNamespace(cost=cost),
    )


DANA = signed_in("dana")
KEY_ONLY = {"Authorization": ""}  # with the client's key: the key and no sign-in
MARCUS = signed_in("marcus")
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100, "cost": 0.002}


@pytest.fixture(autouse=True)
def no_outside_services(monkeypatch):
    """Keep every test off Supabase, Langfuse and the agent's service."""
    for key in OUTSIDE_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("UNDERCOVER_AGENT", NO_AGENT)
    monkeypatch.setenv("UNDERCOVER_COPILOT", NO_AGENT)
    monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)
    monkeypatch.setattr(auth, "signing_key", lambda _: SIGNING_KEY.public_key())
    monkeypatch.setattr(judge, "decide", lambda state: verdict())


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client for the backend on a freshly seeded database, which sends the
    agent's API key and Dana's sign-in unless a request says otherwise."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    seed()
    with TestClient(app, headers=AGENT | DANA) as test_client:
        yield test_client


MAKER = "UnderCover Agent, version 1"


def record_decision(
    client, claim_id: str, decision: str = "approve", payout: float = 420.0, **text
):
    """Record a decision as the agent does, with a calculation on file first for an
    approval, written straight onto the claim; text may change the reason or the
    section."""
    if decision == "approve":
        worked_out = {
            "calculation": [{"step": "Covered expenses", "amount": payout}],
            "payout": payout,
            "needs_sign_off": False,
        }
        with engine().begin() as db:
            db.execute(
                update(claims)
                .where(claims.c.claim_id == claim_id)
                .values(latest_calculation=json.dumps(worked_out))
            )
    written = {"reason": "Covered.", "section": "3. Trip Delay"} | text
    body = {"decision": decision, "payout": payout, "decided_by": MAKER} | written
    return client.post(f"/api/claims/{claim_id}/decision", json=body)


RUN = {
    "kind": "dispatch",
    "concurrency": 3,
    "set_name": None,
    "tiny": False,
    "version": None,
    "round_id": None,
}


def stop_everything() -> None:
    """Stop every run still running and every open round, as if the agent had
    stopped answering."""
    with engine().begin() as db:
        for run_id in db.execute(
            select(runs.c.run_id).where(runs.c.status == "running")
        ).scalars():
            work.stop_run(db, run_id, work.STOPPED_ANSWERING)
        for round_id in db.execute(
            select(rounds.c.round_id).where(rounds.c.status == "open")
        ).scalars():
            work.stop_round(db, round_id, work.STOPPED_ANSWERING)


def create_run(client, **changes) -> int:
    """Stop any work still going and create a new run."""
    stop_everything()
    return client.post("/api/runs", json=RUN | changes).json()["run_id"]


def open_a_round(client, handler_id: str = "HND-01") -> dict:
    """Open a round as the app does when a handler starts one."""
    with engine().begin() as db:
        round_id = improvement.new_round(db, handler_id)
    return client.get(f"/api/improver/rounds/{round_id}").json()


def review_a_round(round_id: int, review: dict) -> int:
    """Record a handler's review as the app does, and return the proposal's number."""
    with engine().begin() as db:
        return improvement.add_review(db, round_id, review)


@pytest.fixture
def new_run(client):
    """Create a dispatch."""
    return lambda: create_run(client)


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies, or raises a scripted error. A reply
    may be a function of the messages so far, when it depends on a tool's answer."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        reply = next(self.messages)
        if callable(reply):
            reply = reply(messages)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, str):
            reply = AIMessage(content=reply)
        reply = reply.model_copy(update={"response_metadata": {"token_usage": USAGE}})
        return ChatResult(generations=[ChatGeneration(message=reply)])


def ask(name: str, **args) -> AIMessage:
    """A model reply that calls one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


CONFIG = {"version": 1, "instructions": ""}  # for a test that builds a graph


def expenses(amount: float) -> dict:
    """One expense line for the payout tool."""
    line = {"description": "Covered expenses", "amount": amount, "quantity": 1}
    return line | {"kind": "expense", "nights": 0, "hours": 0}


def approval(payout: float, section: str = "6. Emergency Medical") -> list:
    """The model's replies that approve a claim with a calculation on file, on any
    claim: one expense line under emergency_medical for the payout alone shows the
    plan's deductible, and a second for the payout plus the deductible comes to it."""

    def with_deductible(messages):
        shown = json.loads(messages[-1].content)["payout"]
        lines = [expenses(payout + payout - shown)]
        return ask(
            "calculate_payout",
            benefit="emergency_medical",
            lines=lines,
            paid_by_others=0,
        )

    first = ask(
        "calculate_payout",
        benefit="emergency_medical",
        lines=[expenses(payout)],
        paid_by_others=0,
    )
    decision = {"decision": "approve", "payout": payout, "reason": "Covered."}
    return [first, with_deductible, ask("record_decision", **decision, section=section)]


def screening(
    found: bool, reason: str = "Nothing in the claim instructs anyone."
) -> AIMessage:
    """The security check's answer, as its model gives it."""
    return ask("Screening", reason=reason, instructions_found=found)


def clean_check() -> StubModel:
    """A security check that finds nothing in any claim."""
    return StubModel(messages=itertools.repeat(screening(found=False)))


@pytest.fixture(scope="session")
def context_layer() -> Iterator[str]:
    """The real context layer, served on the laptop for the whole test session."""
    with serve(build_server().streamable_http_app()) as address:
        yield f"{address}/mcp"


@pytest.fixture
def agent_backend(client, context_layer, monkeypatch):
    """Point the agent at the test backend and the context layer, with no waits
    between retries."""
    monkeypatch.setenv("UNDERCOVER_CONTEXT", context_layer)
    monkeypatch.setattr(backend_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(main, "RETRY_DELAY", 0)
    monkeypatch.setattr(main, "check_model", clean_check)
    checkpoint.memory.cache_clear()
    return client


@pytest.fixture
def scores(monkeypatch):
    """Give each run the measures the test sets, by run id."""
    table: dict[int, dict[str, float]] = {}
    real = improvement.scoreboard_row

    def scoreboard_row(db, run):
        row = real(db, run)
        if run["run_id"] in table:
            filled = dict.fromkeys(improvement.MEASURES, 0.0) | table[run["run_id"]]
            row = row | {"measures": filled}
        return row

    monkeypatch.setattr(improvement, "scoreboard_row", scoreboard_row)
    return table


@pytest.fixture
def stub():
    """Make a stub model from scripted replies."""
    return lambda *replies: StubModel(messages=iter(replies))


@contextmanager
def serve(asgi_app) -> Iterator[str]:
    """Serve an app on a free port in a thread of its own, and give its address."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(asgi_app, port=port, log_level="error", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join()


class StandinGateway:
    """A stand-in for the AgentCore Gateway: an MCP server, answering in JSON, that
    names each tool <target>___<operation> and passes the app's to the test backend.
    A tool named in `denied` is refused with an MCP error, as the Policy refuses."""

    def __init__(self) -> None:
        self.denied: set[str] = set()
        self.called: list[str] = []
        self.client: TestClient | None = None  # the test backend, for the tests
        self.context = ""  # the context layer's address
        self.app = FastAPI()
        self.app.post("/mcp")(self.mcp)

    def answer(self, request_id: object, result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def call(self, name: str, arguments: dict) -> dict:
        target, _, operation = name.partition("___")
        self.called.append(name)
        if name in self.denied:
            raise PermissionError(f"Tool Execution Denied: {name}")
        if target == "undercover-context":
            return self.call_context(operation, arguments)
        method, path, body = direct.request(operation, arguments)
        response = TestClient(app, headers=AGENT).request(method, path, json=body)
        return {
            "content": [{"type": "text", "text": response.text}],
            "isError": response.is_error,
        }

    def call_context(self, tool: str, arguments: dict) -> dict:
        """Pass a context tool to the context layer, as the Gateway does."""
        try:
            text, failed = mcp_call.call_tool(self.context, tool, arguments), False
        except mcp_call.Refused as error:
            text, failed = str(error), True
        return {"content": [{"type": "text", "text": text}], "isError": failed}

    async def mcp(self, request: Request) -> Response:
        message = await request.json()
        method, request_id = message["method"], message.get("id")
        if request_id is None:  # a notification
            return Response(status_code=202)
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stand-in gateway", "version": "1"},
            }
            return self.reply(self.answer(request_id, result))
        if method == "tools/list":
            listed = [
                {"name": f"undercover-app___{name}", "inputSchema": {"type": "object"}}
                for name in direct.OPERATIONS
            ] + [
                {"name": f"undercover-context___{t.__name__}", "inputSchema": {}}
                for t in TOOLS
            ]
            return self.reply(self.answer(request_id, {"tools": listed}))
        if method != "tools/call":
            return self.reply(self.answer(request_id, {}))
        params = message["params"]
        try:
            arguments = params.get("arguments", {})
            result = await run_in_threadpool(self.call, params["name"], arguments)
        except PermissionError as error:
            error_body = {"code": -32002, "message": str(error)}
            return self.reply({"jsonrpc": "2.0", "id": request_id, "error": error_body})
        return self.reply(self.answer(request_id, result))

    def reply(self, body: dict) -> Response:
        return Response(json.dumps(body), media_type="application/json")


@pytest.fixture
def gateway(agent_backend, monkeypatch):
    """Put the agent on a stand-in Gateway, with stand-in AWS credentials."""
    standin = StandinGateway()
    standin.client = agent_backend
    standin.context = os.environ["UNDERCOVER_CONTEXT"]
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDSTANDIN")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "stand-in-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with serve(standin.app) as address:
        monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", f"{address}/mcp")
        yield standin


def idle(seconds: float = 5.0) -> None:
    """Wait until the agent's AgentCore app has no work going."""
    deadline = time.monotonic() + seconds
    while entrypoint.app.get_async_task_info()["active_count"]:
        if time.monotonic() > deadline:
            pytest.fail("The agent's work never finished")
        time.sleep(0.01)


class Recording(TestClient):
    """The test app, recording the headers of each request the Copilot makes."""

    headers_seen: list[dict[str, str]] = []

    def request(self, method, url, **kwargs):
        Recording.headers_seen.append(dict(kwargs.get("headers") or {}))
        return super().request(method, url, **kwargs)


class Copilot:
    """The Copilot as the app reaches it: each payload the app sends is worked by a
    graph built on the stub model given, on one saved state."""

    def __init__(self, client, monkeypatch):
        self.client, self.sent = client, []
        self.saver = InMemorySaver()
        self.store = None  # the Copilot's memory, when a test gives one
        monkeypatch.setattr(agent_service, "invoke", self.invoke)
        monkeypatch.setattr(backend_api, "backend", lambda: Recording(app))
        Recording.headers_seen = []

    def invoke(self, payload, target=agent_service.AGENT, session=None):
        self.sent.append(payload)
        return {"accepted": True}

    def work(self, model, payload=None):
        payload = payload or self.sent[-1]
        context = Context(
            sign_in=payload["sign_in"],
            turn_id=payload["turn_id"],
            conversation_id=payload["conversation_id"],
        )
        graph = build(model, self.saver, self.store)  # freshly built for each
        if payload["operation"] == "turn":
            work_turn(graph, payload["conversation_id"], payload["question"], context)
        else:
            answer_turn(graph, payload["conversation_id"], payload["answer"], context)
        return payload

    def ask(self, model, question, conversation_id=None, who=DANA):
        if conversation_id is None:
            path = "/api/copilot/conversations"
        else:
            path = f"/api/copilot/conversations/{conversation_id}/messages"
        self.client.post(
            path, json={"question": question}, headers=who
        ).raise_for_status()
        return self.work(model)

    def answer(self, model, conversation_id, answer, who=DANA):
        path = f"/api/copilot/conversations/{conversation_id}/confirmation"
        self.client.post(path, json={"answer": answer}, headers=who).raise_for_status()
        return self.work(model)

    def turns(self, conversation_id, who=DANA):
        path = f"/api/copilot/conversations/{conversation_id}"
        return self.client.get(path, headers=who).json()["turns"]


@pytest.fixture
def copilot(agent_backend, monkeypatch):
    return Copilot(agent_backend, monkeypatch)
