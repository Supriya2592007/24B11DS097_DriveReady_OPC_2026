import logging
import re
from typing import Optional, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agents import (
    admin_approval,
    decline,
    judge_intent,
    operations,
    student_communication,
    student_support,
)


logger = logging.getLogger("campus_buddy")


class TeamState(TypedDict):
    """Shared state contract:

    - message: app writes; supervisor and agents read.
    - intent: supervisor writes once; supervisor and support read.
    - request: Student Support writes; approval and Operations read.
    - approved: Admin Approval writes; supervisor and Operations read.
    - post: Student Communication writes; app may display it.
    - answer: Student Support writes; supervisor reads.
    - receipt: Operations writes; supervisor and app read.
    - reply: supervisor writes once the workflow is finished; app displays it.
    - done: each completed agent appends its own name; supervisor reads it
      to prevent repeated execution.
    - next: supervisor writes; conditional routing reads.
    """

    message: str
    reply: str
    answer: str
    request: Optional[dict]
    approved: Optional[bool]
    receipt: str
    post: str
    done: list[str]
    next: str
    intent: Optional[str]


def initial_team_state(message: str) -> TeamState:
    return {
        "message": message,
        "reply": "",
        "answer": "",
        "request": None,
        "approved": None,
        "receipt": "",
        "post": "",
        "done": [],
        "next": "",
        "intent": None,
    }


def _rule_based_intent(message: str) -> tuple[Optional[str], str]:
    text = message.strip().lower()
    normalized = re.sub(r"[!?.]+$", "", text).strip()

    if normalized in {"hi", "hello", "hey", "good morning", "good afternoon"}:
        return "greeting", "matched a greeting"

    communication_topic = (
        "announcement",
        "placement",
        "exam reminder",
        "event",
        "scholarship",
    )
    if text.startswith("admin:") or (
        any(word in text for word in ("draft", "announce", "announcement"))
        and any(topic in text for topic in communication_topic)
    ):
        return "student_communication", "message requests a student-facing draft"

    service_terms = (
        "id card",
        "bonafide",
        "transcript",
        "certificate",
        "student service",
    )
    service_context = any(term in text for term in service_terms)
    if service_context and any(
        phrase in text
        for phrase in ("how can i apply", "how do i apply", "procedure for", "process for")
    ):
        return "faq", "message asks about a service procedure"
    if service_context and any(
        phrase in text
        for phrase in ("i need", "i want", "i lost", "i am", "my ", "request")
    ):
        return "student_request", "message requests a student service"
    if any(
        term in text
        for term in (
            "timing",
            "opening hours",
            "college hours",
            "placement",
            "exam",
            "fees",
            "facilities",
            "academic",
            "college service",
        )
    ):
        return "faq", "message asks about college information"
    return None, "no obvious rule matched"


def supervisor(state: TeamState):
    intent = state["intent"]
    reason = "using the existing intent"
    if intent is None:
        intent, reason = _rule_based_intent(state["message"])
        if intent is None:
            intent = judge_intent(state["message"])
            reason = "structured LLM judgement for an uncertain message"

    done = state["done"]
    next_agent = "FINISH"
    if intent == "student_request":
        if "student_support" not in done:
            next_agent = "student_support"
            reason += "; student details need support"
        elif state["request"] and "admin_approval" not in done:
            next_agent = "admin_approval"
            reason = "complete request requires admin approval"
        elif (
            state["approved"] is True
            and "admin_approval" in done
            and "operations" not in done
        ):
            next_agent = "operations"
            reason = "admin approval recorded; operations may process the request"
        elif (
            state["approved"] is False
            and "admin_approval" in done
            and "decline" not in done
        ):
            next_agent = "decline"
            reason = "admin rejected the request"
    elif intent == "student_communication" and "student_communication" not in done:
        next_agent = "student_communication"
        reason = "student communication draft requested"
    elif intent in {"faq", "greeting", "other"} and "student_support" not in done:
        next_agent = "student_support"
        reason = "student support handles information and greetings"

    logger.info("Supervisor selected %s: %s", next_agent, reason)
    update = {"intent": intent, "next": next_agent}
    if next_agent == "FINISH":
        if intent == "student_request" and "decline" in done:
            reply = "Sorry, your request was not approved by the college admin."
        elif intent == "student_request" and "operations" in done:
            reply = f"Your request has been approved and saved.\n\n{state['receipt']}"
        elif intent == "student_communication" and "student_communication" in done:
            reply = f"Draft for admin review:\n\n{state['post']}"
        else:
            reply = state["answer"]
        update["reply"] = reply
    return update


def route_from_supervisor(state: TeamState):
    return state["next"]


builder = StateGraph(TeamState)
builder.add_node("supervisor", supervisor)
builder.add_node("student_support", student_support)
builder.add_node("student_communication", student_communication)
builder.add_node("admin_approval", admin_approval)
builder.add_node("operations", operations)
builder.add_node("decline", decline)

builder.add_edge(START, "supervisor")
for agent_name in (
    "student_support",
    "student_communication",
    "admin_approval",
    "operations",
    "decline",
):
    builder.add_edge(agent_name, "supervisor")

builder.add_conditional_edges(
    "supervisor",
    route_from_supervisor,
    {
        "student_support": "student_support",
        "student_communication": "student_communication",
        "admin_approval": "admin_approval",
        "operations": "operations",
        "decline": "decline",
        "FINISH": END,
    },
)

graph = builder.compile(checkpointer=InMemorySaver())
