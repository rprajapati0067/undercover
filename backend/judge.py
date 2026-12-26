"""The judge: Jev grades the agent's reason against the handler's, as in the lab."""

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from openrouter import OpenRouter
from openrouter.utils.retries import BackoffStrategy, RetryConfig

from backend.configuration import model_name

JEV = "typesafe/jev-1.13"
JUDGE_URL = os.getenv("JUDGE_URL", "https://openrouter.ai")  # an origin, read once
TIMEOUT_MS = 10_000
NO_RETRIES = RetryConfig("none", BackoffStrategy(1, 1, 1, 1), False)

# Jev numbers the grades by their position in the list, so F is 0 and A is 3
RUBRIC = {
    "F": (
        "different grounds from the handler's reason, "
        "or it contradicts the handler's reason"
    ),
    "C": (
        "partly the same as the handler's reason: one of the handler's grounds or "
        "the section is missing, or it adds a ground the handler did not give"
    ),
    "B": (
        "the same grounds and the same section of the policy wording "
        "as the handler's reason"
    ),
    "A": (
        "the same grounds and section as the handler's reason, and clearly better "
        "expressed: clearer for the customer, with the section and the figures, "
        "shorter, and no jargon"
    ),
}
GRADES = list(RUBRIC)
QUESTIONS = {
    "grade": {
        "type": "score",
        "instructions": (
            "An expert claims handler decided a travel insurance claim and gave "
            "`handler.reason`, resting on `handler.reference`. Grade how well "
            "`agent.reason` explains the same decision, resting on `agent.section`."
        ),
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": (
            "`agent.reason` gives the same main grounds for the decision "
            "as `handler.reason`"
        ),
    },
    "same_section": {
        "type": "noul",
        "instructions": (
            "`agent.section` or `agent.reason` refers to the same section "
            "of the policy wording as `handler.reference`"
        ),
    },
}
UNDECIDED = {
    "grade": 0.0,
    "letter": "F",
    "same_grounds": None,
    "same_section": None,
    "cost": 0.0,
}
UNGRADED = {
    "grade": None,
    "letter": None,
    "same_grounds": None,
    "same_section": None,
    "cost": 0.0,
}


def decide(state: dict[str, Any]) -> Any:
    """Ask Jev the three questions about one claim: the one call to the endpoint."""
    client = OpenRouter(api_key=os.getenv("OPENROUTER_API_KEY", ""))
    return client.alpha.decisions.create(
        model=JEV,
        state=state,
        questions=QUESTIONS,  # type: ignore[arg-type]
        server_url=JUDGE_URL,
        timeout_ms=TIMEOUT_MS,
        retries=NO_RETRIES,
    )


def judge(claim: dict[str, Any]) -> dict[str, Any]:
    """Grade one claim: F if the agent didn't decide it, none if Jev can't say."""
    if claim["decision"] is None:
        return UNDECIDED
    if model_name():  # students on free models don't call the judge
        return UNGRADED
    state = {
        "handler": {
            "decision": claim["handler_decision"],
            "reason": claim["handler_reason"],
            "reference": claim["handler_reference"],
        },
        "agent": {
            "decision": claim["decision"],
            "reason": claim["reason"],
            "section": claim["section"],
        },
    }
    try:
        response = decide(state)
    except Exception:  # a timeout or an error leaves this one claim ungraded
        return UNGRADED
    answers = response.answers
    probabilities = answers["grade"].probabilities
    most_likely = max(probabilities, key=probabilities.get)  # never the score rounded
    return {
        "grade": answers["grade"].score,
        "letter": GRADES[int(most_likely)],
        "same_grounds": answers["same_grounds"].noul,
        "same_section": answers["same_section"].noul,
        "cost": response.usage.cost or 0.0,
    }


def judge_all(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grade every claim at once, so finishing an evaluation stays quick."""
    if not claims:
        return []
    with ThreadPoolExecutor(max_workers=len(claims)) as pool:
        return list(pool.map(judge, claims))
