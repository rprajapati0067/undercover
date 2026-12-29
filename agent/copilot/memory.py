"""The Copilot's memory of each handler, in AgentCore Memory of its own when
UNDERCOVER_COPILOT_MEMORY_ID is set: the handler is the actor, never a name from the
model, and the conversation the session. It keeps each turn's message and answer,
and nothing else; AgentCore turns them into each handler's preferences and facts."""

import logging

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.base import BaseStore

from agent import memory

SETTING = "UNDERCOVER_COPILOT_MEMORY_ID"
NAMESPACES = ("preferences", "facts")  # /handlers/{actorId}/<this>/
FOUND = 5  # notes a search returns at most from each
UNREACHABLE = memory.UNREACHABLE
log = logging.getLogger(__name__)


def store() -> BaseStore | None:
    """The Copilot's memory, or none when its setting isn't there."""
    return memory.store(SETTING)


def recall(notes: BaseStore, handler_id: str, message: str) -> list[str]:
    """What the memory holds about this handler that bears on their message, from
    their own two namespaces only; raises when the memory can't be reached."""
    found: list[str] = []
    for kind in NAMESPACES:
        items = notes.search(("handlers", handler_id, kind), query=message, limit=FOUND)
        found += [str(item.value["content"]) for item in items]
    return found


def keep(
    notes: BaseStore, handler_id: str, conversation_id: str, message: str, answer: str
) -> bool:
    """Save a turn's message and answer as two events, and nothing else; False when
    the memory can't be reached."""
    session = (handler_id, conversation_id)
    try:
        notes.put(session, "message", {"message": HumanMessage(message)})
        notes.put(session, "answer", {"message": AIMessage(answer)})
    except UNREACHABLE as error:
        log.warning("Couldn't save a turn to the Copilot's memory: %s", error)
        return False
    return True
