"""The Copilot's conversations, as the app keeps them: each handler's own, a turn at a
time, with the steps the sidebar shows. The app sends each turn, and each answer to
a confirmation, to the Copilot with the handler's sign-in, which it never saves."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, insert, select, update

from backend import agent_service
from backend.agent_service import COPILOT
from backend.auth import SignedIn, SignIn
from backend.configuration import NO_EFFORT, model_name
from backend.db import (
    Db,
    copilot_conversations,
    copilot_steps,
    copilot_turns,
    instant,
)

router = APIRouter(prefix="/api/copilot")
MODEL = "openai/gpt-6-luna"
EFFORT = "low"
STOPPED_AFTER = timedelta(minutes=20)
ANSWER_LENGTH = 2000  # what came back, as a card keeps it
QUESTION_LENGTH = 4000
BUSY = "The Copilot is still working on your last message"
WAITING = "Answer the confirmation first"
Kind = Literal["claims", "customers", "context", "work", "memory", "action"]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=QUESTION_LENGTH)


class Answer(BaseModel):
    answer: Literal["sign_off", "cancel"]


class NewStep(BaseModel):
    tool: str
    kind: Kind
    main_input: str
    asked: str


class FinishedStep(BaseModel):
    state: Literal["done", "refused", "failed"]
    answer: str
    source: dict[str, Any] | None
    seconds: float


class Ended(BaseModel):
    answer: str
    model_calls: int
    cost: float


class Card(BaseModel):
    claim_id: str
    customer: str
    amount: float
    reason: str


class Paused(BaseModel):
    card: Card


class Failed(BaseModel):
    reason: str = Field(min_length=1)


def the_model() -> dict[str, str]:
    """The Copilot's model, which the app names: GPT-6 Luna at low effort, or the
    one model in MODEL_NAME."""
    name = model_name()
    if name:
        return {"model": name, "reasoning_effort": NO_EFFORT}
    return {"model": MODEL, "reasoning_effort": EFFORT}


def stopped(turn: dict[str, Any]) -> bool:
    """Whether a working turn has gone 20 minutes since it started, or since its
    confirmation was answered; a turn waiting for an answer is never stopped."""
    if turn["status"] != "working":
        return False
    since = turn["answered_at"] or turn["started_at"]
    return datetime.now(UTC) - datetime.fromisoformat(since) > STOPPED_AFTER


def loads(text: str | None) -> Any:
    """JSON text as data, or None."""
    return json.loads(text) if text else None


def step_view(row: dict[str, Any]) -> dict[str, Any]:
    """A step as the sidebar shows it."""
    return dict(row) | {"source": loads(row["source"])}


def turn_view(db: Connection, row: dict[str, Any]) -> dict[str, Any]:
    """A turn with its steps, and its status as it stands now."""
    found = (
        select(copilot_steps)
        .where(copilot_steps.c.turn_id == row["turn_id"])
        .order_by(copilot_steps.c.step_id)
    )
    return dict(row) | {
        "status": "stopped" if stopped(row) else row["status"],
        "card": loads(row["card"]),
        "steps": [step_view(dict(s)) for s in db.execute(found).mappings()],
    }


def turns_of(db: Connection, conversation_id: str) -> list[dict[str, Any]]:
    """A conversation's turns, oldest first, as rows."""
    found = (
        select(copilot_turns)
        .where(copilot_turns.c.conversation_id == conversation_id)
        .order_by(copilot_turns.c.turn_id)
    )
    return [dict(row) for row in db.execute(found).mappings()]


def own_conversation(
    db: Connection, conversation_id: str, handler: dict[str, Any]
) -> dict[str, Any]:
    """A conversation of the handler's own, or 404 for anyone else's."""
    found = select(copilot_conversations).where(
        copilot_conversations.c.conversation_id == conversation_id,
        copilot_conversations.c.handler_id == handler["handler_id"],
    )
    row = db.execute(found).mappings().first()
    if row is None:
        raise HTTPException(404, f"No conversation {conversation_id}")
    return dict(row)


def own_turn(db: Connection, turn_id: int, handler: dict[str, Any]) -> dict[str, Any]:
    """A turn in one of the handler's conversations, or 404."""
    row = (
        db.execute(select(copilot_turns).where(copilot_turns.c.turn_id == turn_id))
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, f"No turn {turn_id}")
    own_conversation(db, row["conversation_id"], handler)
    return dict(row)


def working_turn(db: Connection, turn_id: int, handler: dict[str, Any]) -> None:
    """Check the turn is the handler's and still working, or refuse with a 409."""
    if own_turn(db, turn_id, handler)["status"] != "working":
        raise HTTPException(409, f"Turn {turn_id} isn't working")


def change_turn(db: Connection, turn_id: int, **values: Any) -> None:
    """Update a turn's columns."""
    db.execute(
        update(copilot_turns).where(copilot_turns.c.turn_id == turn_id).values(**values)
    )


def conversation_view(db: Connection, row: dict[str, Any]) -> dict[str, Any]:
    """A conversation with its turns and their steps."""
    return row | {
        "turns": [turn_view(db, t) for t in turns_of(db, row["conversation_id"])]
    }


def ask_copilot(
    db: Connection, conversation_id: str, payload: dict[str, Any], undo: Any
) -> None:
    """Send the Copilot a turn or an answer, in the conversation's Runtime session,
    once the request has committed it; what it doesn't take is undone."""
    db.commit()
    agent_service.ask(
        db,
        payload | {"conversation_id": conversation_id} | the_model(),
        undo,
        target=COPILOT,
        session=conversation_id,
    )


def new_turn(
    db: Connection, conversation_id: str, question: str, sign_in: str
) -> dict[str, Any]:
    """Record a turn, send it to the Copilot, and return the conversation."""
    turn_id = db.execute(
        insert(copilot_turns)
        .values(conversation_id=conversation_id, question=question)
        .returning(copilot_turns.c.turn_id)
    ).scalar_one()

    def fail(reason: str) -> None:
        change_turn(db, turn_id, status="failed", error=reason, ended_at=instant())

    payload = {
        "operation": "turn",
        "turn_id": turn_id,
        "question": question,
        "sign_in": sign_in,
    }
    ask_copilot(db, conversation_id, payload, fail)
    return {"conversation_id": conversation_id, "turn_id": turn_id}


@router.post("/conversations", operation_id="start_conversation", status_code=202)
def start_conversation(
    body: Question, handler: SignedIn, sign_in: SignIn, db: Db
) -> dict[str, Any]:
    """Start a conversation with the Copilot with its first question."""
    conversation_id = f"conversation-{uuid.uuid4()}"  # 49 characters
    db.execute(
        insert(copilot_conversations).values(
            conversation_id=conversation_id,
            handler_id=handler["handler_id"],
            title=body.question[:120],
        )
    )
    return new_turn(db, conversation_id, body.question, sign_in)


@router.post(
    "/conversations/{conversation_id}/messages",
    operation_id="send_message",
    status_code=202,
)
def send_message(
    conversation_id: str, body: Question, handler: SignedIn, sign_in: SignIn, db: Db
) -> dict[str, Any]:
    """Ask the Copilot the next question, once it has finished the last one."""
    own_conversation(db, conversation_id, handler)
    turns = turns_of(db, conversation_id)
    if turns and turns[-1]["status"] == "waiting":
        raise HTTPException(409, WAITING)
    if turns and turns[-1]["status"] == "working" and not stopped(turns[-1]):
        raise HTTPException(409, BUSY)
    return new_turn(db, conversation_id, body.question, sign_in)


@router.post(
    "/conversations/{conversation_id}/confirmation",
    operation_id="answer_confirmation",
    status_code=202,
)
def answer_confirmation(
    conversation_id: str, body: Answer, handler: SignedIn, sign_in: SignIn, db: Db
) -> dict[str, Any]:
    """Sign off and pay, or cancel, where the Copilot waits for a confirmation."""
    own_conversation(db, conversation_id, handler)
    turns = turns_of(db, conversation_id)
    if not turns or turns[-1]["status"] != "waiting":
        raise HTTPException(409, "Nothing is waiting for a confirmation")
    turn_id = turns[-1]["turn_id"]
    change_turn(
        db, turn_id, status="working", confirmed=body.answer, answered_at=instant()
    )

    def wait_again(_: str) -> None:
        change_turn(db, turn_id, status="waiting", confirmed=None, answered_at=None)

    payload = {
        "operation": "answer",
        "turn_id": turn_id,
        "answer": body.answer,
        "sign_in": sign_in,
    }
    ask_copilot(db, conversation_id, payload, wait_again)
    return {"conversation_id": conversation_id, "turn_id": turn_id}


@router.get("/conversations", operation_id="list_conversations")
def list_conversations(handler: SignedIn, db: Db) -> list[dict[str, Any]]:
    """List the handler's own conversations, newest first."""
    found = (
        select(copilot_conversations)
        .where(copilot_conversations.c.handler_id == handler["handler_id"])
        .order_by(copilot_conversations.c.started_at.desc())
    )
    return [dict(row) for row in db.execute(found).mappings()]


@router.get("/conversations/{conversation_id}", operation_id="get_conversation")
def get_conversation(conversation_id: str, handler: SignedIn, db: Db) -> dict[str, Any]:
    """Get one of the handler's conversations with its turns and their steps."""
    return conversation_view(db, own_conversation(db, conversation_id, handler))


# What the Copilot records, with the handler's sign-in


@router.post("/turns/{turn_id}/steps", operation_id="add_copilot_step")
def add_copilot_step(
    turn_id: int, body: NewStep, handler: SignedIn, db: Db
) -> dict[str, int]:
    """Record a step the Copilot has started, for the sidebar."""
    working_turn(db, turn_id, handler)
    step_id = db.execute(
        insert(copilot_steps)
        .values(turn_id=turn_id, **body.model_dump())
        .returning(copilot_steps.c.step_id)
    ).scalar_one()
    return {"step_id": step_id}


@router.post("/steps/{step_id}/finish", operation_id="finish_copilot_step")
def finish_copilot_step(
    step_id: int, body: FinishedStep, handler: SignedIn, db: Db
) -> dict[str, str]:
    """Record how a step ended: done, refused or failed, with what came back."""
    row = db.execute(
        select(copilot_steps.c.turn_id).where(copilot_steps.c.step_id == step_id)
    ).scalar()
    if row is None:
        raise HTTPException(404, f"No step {step_id}")
    own_turn(db, row, handler)
    db.execute(
        update(copilot_steps)
        .where(copilot_steps.c.step_id == step_id)
        .values(
            state=body.state,
            answer=body.answer[:ANSWER_LENGTH],
            source=json.dumps(body.source) if body.source else None,
            seconds=body.seconds,
        )
    )
    return {"status": "recorded"}


@router.post("/turns/{turn_id}/end", operation_id="end_turn")
def end_turn(turn_id: int, body: Ended, handler: SignedIn, db: Db) -> dict[str, str]:
    """Record the Copilot's answer to a turn, with its model calls and their cost."""
    working_turn(db, turn_id, handler)
    change_turn(db, turn_id, status="done", ended_at=instant(), **body.model_dump())
    return {"status": "recorded"}


@router.post("/turns/{turn_id}/pause", operation_id="pause_turn")
def pause_turn(turn_id: int, body: Paused, handler: SignedIn, db: Db) -> dict[str, str]:
    """Record that a turn waits for the handler to confirm a sign-off."""
    working_turn(db, turn_id, handler)
    change_turn(
        db,
        turn_id,
        status="waiting",
        card=json.dumps(body.card.model_dump()),
        confirmed=None,
        answered_at=None,
    )
    return {"status": "recorded"}


@router.post("/turns/{turn_id}/fail", operation_id="fail_turn")
def fail_turn(turn_id: int, body: Failed, handler: SignedIn, db: Db) -> dict[str, str]:
    """Record that a turn failed, with why."""
    working_turn(db, turn_id, handler)
    change_turn(db, turn_id, status="failed", error=body.reason, ended_at=instant())
    return {"status": "recorded"}
