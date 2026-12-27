"""The improver: an agent that improves the claim agent's configuration a round at a
time, following its recipe, with a handler approving each proposal, as in the lab."""

import contextvars
import json
import os
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    hook_config,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from langchain_openai import ChatOpenAI
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import SecretStr

from agent import improver_api as api
from agent import tracing
from agent.backend_api import call
from agent.checkpoint import improver_checkpointer
from agent.dispatcher import dispatch
from agent.main import OPENROUTER_BASE_URL

IMPROVER_MODEL = "openai/gpt-6-luna"
IMPROVER_EFFORT = "medium"
MODEL_TIMEOUT = 300
MODEL_CALLS = 30  # in a round, as the claim agent's are for a claim
SET_SIZE = 25  # claims in each labelled set
TRIED_EVALUATIONS = ["evaluation", "held_out", "held_out"]
PROPOSALS = {"propose_change": "change", "propose_recipe": "recipe"}
NEEDS = {  # what each proposal must give before a handler sees it
    "propose_change": ("instructions", "model", "reasoning_effort", "reason"),
    "propose_recipe": ("recipe", "reason"),
}
START = "Please carry out one round of your recipe."


def instructions(recipe: str) -> str:
    """The improver's instructions: our goals, around the recipe it follows."""
    return f"""You improve the configuration of UnderCover's claim agent, an AI agent \
that decides travel insurance claims for UnderCover Travel Insurance.

Your goal is a new version of the configuration that decides more claims the way \
our handlers do and explains them as well as they do, without costing or taking \
more than our tolerance allows, and never below our business objectives. Code, \
not you, keeps or rolls back each version, by our rule on the held-out claims.

The claim agent works from its instructions, the claim, the customer's policy and \
the customer's earlier claims. It has tools for the context layer: to look up the \
terms the wording defines, the meaning of each field, the plans, the claim rules and \
outside facts such as storms and strikes, and to search and read the sections of the \
policy wording and the claims manual, which it reads as it needs them. It has a tool \
that works out the payout with our payout rules, and a decision record must be \
complete, as claims manual section 14 says. Outside evaluations it can also search \
its memory of the customer's earlier claims. The configuration is its \
instructions, its model and its reasoning effort.

A change states rules that hold for any claim. It never names a claim, a customer \
or an amount from one claim, since the held-out claims, which you never see, \
decide whether it's kept. Each proposal goes to one of our handlers, who may \
reject it with a reason: act on that reason.

Follow your recipe, one step at a time.

# Your recipe

{recipe}
"""


def model(name: str | None) -> ChatOpenAI:
    """GPT-6 Luna at medium effort, or MODEL_NAME's model with none, with one tool
    call at a time, so a reply never holds two proposals."""
    return ChatOpenAI(
        model=name or IMPROVER_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else IMPROVER_EFFORT,
        timeout=MODEL_TIMEOUT,
        max_retries=2,
        model_kwargs={"parallel_tool_calls": False},
    )


def evaluate(
    round_id: int,
    version: int,
    set_names: list[str],
    stage: str,
    claims_llm: BaseChatModel | None = None,
) -> None:
    """Run a round's whole-set evaluations of a version, one after another."""
    n = api.get_round(round_id)["settings"]["claim_agents"]
    for done, set_name in enumerate(set_names, start=1):
        if api.get_round(round_id)["status"] != "open":
            return
        api.set_stage(round_id, stage, f"{done} of {len(set_names)}")
        run_id = api.create_evaluation(round_id, version, set_name, n)
        tracing.round_of_run[run_id] = round_id
        dispatch(run_id, n, claims_llm)


def round_tools(round_id: int, claims_llm: BaseChatModel | None) -> list[BaseTool]:
    """The lab's four tools, for one round."""

    @tool
    def read_results() -> str:
        """Read the current version of the claim agent's configuration, its scores, its mistakes and weakest explanations on the evaluation set, the earlier rounds, the objectives, the budget and the models allowed."""  # noqa: E501
        return json.dumps(api.read_results(round_id), indent=2)

    @tool(parse_docstring=True)
    def propose_change(
        instructions: str, model: str, reasoning_effort: str, reason: str
    ) -> str:
        """Propose a new version of the claim agent's configuration. A human reviews it before it's saved.

        Args:
            instructions: The claim agent's complete instructions
            model: One of the models allowed
            reasoning_effort: A reasoning level allowed for that model
            reason: Why this change should improve the scores
        """  # noqa: E501
        change = {
            "instructions": instructions,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "reason": reason,
        }
        version = api.save_version(round_id, change)
        return f"Saved as version {version}. Run the evaluation next."

    @tool
    def run_evaluation() -> str:
        """Run the newest version once on the evaluation set and twice on the held-out set, then keep it or roll it back."""  # noqa: E501
        row = api.get_round(round_id)
        version = row["version_tried"]
        if version is None or row["kept"] is not None:
            return "There's no new version to evaluate. Propose a change first."
        claims = SET_SIZE * len(TRIED_EVALUATIONS)
        refusal = api.plan_evaluations(round_id, version, claims)
        if refusal:
            return f"{refusal}. Version {version} is rolled back."
        evaluate(round_id, version, TRIED_EVALUATIONS, "evaluations", claims_llm)
        if api.get_round(round_id)["status"] != "open":
            return "The round was stopped."
        verdict = api.decide(round_id)
        scores = {k: verdict[k] for k in ("held_out_before", "held_out_after")}
        scores["evaluation_after"] = verdict["evaluation_after"]
        return (
            f"{verdict['verdict'].capitalize()} version {version}: {verdict['why']}. "
            f"Version {verdict['current_version']} is now the current version.\n"
            f"{json.dumps(scores, indent=2)}"
        )

    @tool(parse_docstring=True)
    def propose_recipe(recipe: str, reason: str) -> str:
        """Propose a new version of your recipe for improving the claim agent. A human reviews it before it's saved.

        Args:
            recipe: The complete new recipe
            reason: What this round showed, and why the new recipe should lead to better changes
        """  # noqa: E501
        version = api.save_recipe(round_id, {"recipe": recipe, "reason": reason})
        return f"Saved as recipe version {version}."

    return [read_results, propose_change, run_evaluation, propose_recipe]


class RoundGuard(AgentMiddleware):
    """Keeps the improver inside its round: it stops when the round is stopped,
    records the cost of each model call, and sends a proposal that leaves
    something out, or is outside the models allowed, straight back, so no handler
    sees it."""

    def __init__(self, round_id: int) -> None:
        super().__init__()
        self.round_id = round_id

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """End the improver's work once its round is no longer open."""
        if api.get_round(self.round_id)["status"] != "open":
            return {"jump_to": "end"}
        return None

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """Record the call's cost, and refuse an incomplete or disallowed proposal."""
        message: AIMessage = state["messages"][-1]
        usage = message.response_metadata.get("token_usage", {})
        api.record_usage(
            self.round_id,
            {
                "input_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("completion_tokens", 0),
                "cost": usage.get("cost", 0.0),
            },
        )
        refused = [
            ToolMessage(why, tool_call_id=c["id"], status="error")
            for c in message.tool_calls
            if (why := self.refusal(c["name"], c["args"]))
        ]
        return {"messages": refused, "jump_to": "model"} if refused else None

    @staticmethod
    def refusal(name: str, args: dict[str, Any]) -> str | None:
        """Why a proposal can't go to a handler, or None if it can."""
        missing = [k for k in NEEDS.get(name, ()) if not str(args.get(k, "")).strip()]
        if missing:
            return f"Give {', '.join(missing)} too, then propose it again."
        if name != "propose_change":
            return None
        allowed = {
            m["model"]: m["reasoning_efforts"]
            for m in call("GET", "/api/settings")["models_allowed"]
        }
        if args["reasoning_effort"] not in allowed.get(args["model"], []):
            return (
                f"{args['model']} at {args['reasoning_effort']} isn't allowed. "
                "Choose from the models allowed."
            )
        return None


def build(
    round_id: int,
    recipe: str,
    llm: BaseChatModel | None = None,
    claims_llm: BaseChatModel | None = None,
) -> CompiledStateGraph:
    """The improver for one round, which waits for a handler on each proposal."""
    approval = HumanInTheLoopMiddleware(
        interrupt_on={
            name: {"allowed_decisions": ["approve", "reject"]} for name in PROPOSALS
        }
    )
    middleware: list[AgentMiddleware[Any, Any]] = [
        approval,
        RoundGuard(round_id),
        ModelCallLimitMiddleware(thread_limit=MODEL_CALLS, exit_behavior="end"),
    ]
    return create_agent(
        model=llm or model(api.model_name()),
        tools=round_tools(round_id, claims_llm),
        system_prompt=instructions(recipe),
        # after_model hooks run last first, so the guard checks before approval
        middleware=middleware,
        checkpointer=improver_checkpointer(),
    )


def round_config(row: dict[str, Any]) -> RunnableConfig:
    """The improver's thread for a round, traced in one Langfuse session."""
    config = RunnableConfig(configurable={"thread_id": row["thread_id"]})
    if tracing.enabled():
        name = f"round-{row['round_id']}"
        config["callbacks"] = tracing.handlers()
        config["metadata"] = {"langfuse_session_id": name, "langfuse_tags": [name]}
        config["run_name"] = f"Improver round {row['round_id']}"
    return config


def stretch(
    round_id: int,
    start: Any,
    llm: BaseChatModel | None = None,
    claims_llm: BaseChatModel | None = None,
) -> str:
    """Run the improver until it waits for a handler or finishes, and record which."""
    row = api.get_round(round_id)
    if row["status"] != "open":
        return f"Round {round_id} is {row['status']}"
    improver = build(round_id, row["recipe"], llm, claims_llm)
    api.set_stage(round_id, "improver_working")
    result = contextvars.Context().run(
        improver.invoke, start, round_config(row), durability="sync"
    )
    if api.get_round(round_id)["status"] != "open":
        return f"Round {round_id} was stopped"
    if "__interrupt__" in result:
        request = result["__interrupt__"][0].value["action_requests"][0]
        kind = PROPOSALS[request["name"]]
        api.record_proposal(round_id, kind, request["args"])
        return f"Round {round_id} waits for a handler to review a {kind}"
    api.finish(round_id)
    return f"Round {round_id} finished"


def first_stretch(
    round_id: int,
    llm: BaseChatModel | None = None,
    claims_llm: BaseChatModel | None = None,
) -> str:
    """Run the current version's missing evaluations, then the improver from the
    start of its recipe."""
    row = api.get_round(round_id)
    if row["needed"]:
        evaluate(
            round_id,
            row["current_version"],
            row["needed"],
            "first_evaluations",
            claims_llm,
        )
    begin = {"messages": [HumanMessage(START)]}
    return stretch(round_id, begin, llm, claims_llm)


def resume(
    round_id: int,
    review: dict[str, str],
    llm: BaseChatModel | None = None,
    claims_llm: BaseChatModel | None = None,
) -> str:
    """Carry the improver on with a handler's review, which the service recorded."""
    decision: dict[str, str] = {"type": review["decision"]}
    if review["decision"] == "reject":
        decision["message"] = f"A handler rejected this: {review['reason']}"
    return stretch(round_id, Command(resume={"decisions": [decision]}), llm, claims_llm)
