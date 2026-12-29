"""The Copilot's memory of each handler, with a stand-in for AgentCore Memory."""

from datetime import UTC, datetime
from typing import Any, override

from botocore.exceptions import ClientError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.store.base import SearchItem
from langgraph.store.memory import InMemoryStore

from agent.copilot import memory as copilot_memory
from conftest import DANA, MARCUS, StubModel, ask

TOKEN = DANA["Authorization"].removeprefix("Bearer ")


class Memory(InMemoryStore):
    """A stand-in for the Copilot's AgentCore Memory: it gives the notes it holds for
    each namespace, records each search and save, or can't be reached."""

    def __init__(self, notes=None, away=False):
        super().__init__()
        self.notes, self.away = notes or {}, away
        self.searched, self.saved = [], []

    def unreachable(self, operation):
        error = {"Error": {"Code": "AccessDeniedException", "Message": "No access"}}
        return ClientError(error, operation)  # type: ignore[arg-type]

    @override
    def search(
        self,
        namespace_prefix: tuple[str, ...],
        /,
        *,
        query: str | None = None,
        filter: dict[str, Any] | None = None,
        limit: int = 10,
        offset: int = 0,
        refresh_ttl: bool | None = None,
    ) -> list[SearchItem]:
        self.searched.append((namespace_prefix, query, limit))
        if self.away:
            raise self.unreachable("RetrieveMemoryRecords")
        now = datetime.now(UTC)
        return [
            SearchItem(namespace_prefix, f"note-{n}", {"content": note}, now, now)
            for n, note in enumerate(self.notes.get(namespace_prefix, []))
        ]

    def put(self, namespace, key, value, *_, **__):
        if self.away:
            raise self.unreachable("CreateEvent")
        self.saved.append((namespace, key, value["message"]))


def model(*replies):
    return StubModel(messages=iter(replies))


def system_text(messages):
    return next(m for m in messages if isinstance(m, SystemMessage)).text


def handler_id(client, who):
    return client.get("/api/me", headers=who).json()["handler_id"]


def test_the_lookup_is_a_card_with_what_it_found_for_the_handler_only(copilot):
    copilot.store = Memory(
        {
            ("handlers", "HND-01", "preferences"): ["Dana likes answers as tables."],
            ("handlers", "HND-01", "facts"): ["Dana is watching CLM-1012."],
            ("handlers", "HND-02", "facts"): ["Someone else's note."],
        }
    )

    def answers(messages):
        system = system_text(messages)
        assert "Dana likes answers as tables." in system
        assert "Dana is watching CLM-1012." in system
        assert "Someone else's note." not in system
        return "Here's a table."

    payload = copilot.ask(model(answers), "What's waiting?")
    [turn] = copilot.turns(payload["conversation_id"])
    [card] = turn["steps"]
    assert (card["tool"], card["kind"], card["state"]) == ("recall", "memory", "done")
    assert card["main_input"] == "What's waiting?"
    assert "Dana likes answers as tables." in card["answer"]
    assert [s[0] for s in copilot.store.searched] == [
        ("handlers", "HND-01", "preferences"),
        ("handlers", "HND-01", "facts"),
    ]
    assert {s[1] for s in copilot.store.searched} == {"What's waiting?"}


def test_another_handlers_namespace_is_never_searched(copilot):
    copilot.store = Memory()
    marcus = handler_id(copilot.client, MARCUS)
    copilot.ask(model("Hello."), "Hi", who=MARCUS)
    assert copilot.store.searched
    assert all(s[0][:2] == ("handlers", marcus) for s in copilot.store.searched)


def test_the_save_holds_exactly_the_message_and_the_answer(copilot):
    copilot.store = Memory()
    replies = model(ask("get_settings"), "The limit is $1,000.00.")
    payload = copilot.ask(replies, "What's the limit?")
    session = ("HND-01", payload["conversation_id"])
    assert copilot.store.saved == [
        (session, "message", HumanMessage("What's the limit?")),
        (session, "answer", AIMessage("The limit is $1,000.00.")),
    ]
    assert TOKEN not in str(copilot.store.saved)


def test_with_no_setting_there_is_no_lookup_no_save_and_no_card(copilot, monkeypatch):
    monkeypatch.delenv(copilot_memory.SETTING, raising=False)
    assert copilot_memory.store() is None
    payload = copilot.ask(model("Hello."), "Hi")
    [turn] = copilot.turns(payload["conversation_id"])
    assert (turn["status"], turn["steps"]) == ("done", [])


def test_the_setting_names_the_copilots_own_memory(monkeypatch):
    built = {}

    def memory_store(memory_id, region_name):
        built.update(memory_id=memory_id)
        return "the store"

    monkeypatch.setattr("agent.memory.AgentCoreMemoryStore", memory_store)
    monkeypatch.setenv(copilot_memory.SETTING, "undercover_copilot_memory-abc")
    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", "undercover_memory-xyz")
    assert copilot_memory.store() == "the store"
    assert built == {"memory_id": "undercover_copilot_memory-abc"}


def test_an_unreachable_memory_leaves_a_failed_card_and_an_answer(copilot):
    copilot.store = Memory(away=True)

    def answers(messages):
        assert "What you remember" not in system_text(messages)
        return "Hello."

    payload = copilot.ask(model(answers), "Hi")
    [turn] = copilot.turns(payload["conversation_id"])
    assert (turn["status"], turn["answer"]) == ("done", "Hello.")
    [card] = turn["steps"]
    assert (card["tool"], card["state"]) == ("recall", "failed")
    assert card["answer"].startswith("Memory can't be reached")
