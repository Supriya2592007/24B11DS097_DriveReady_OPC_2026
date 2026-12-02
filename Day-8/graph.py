import csv
import os
from typing import Literal, Optional, TypedDict

from langchain_core.exceptions import OutputParserException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from tools import llm


REQUESTS_FILE = os.path.join("data", "requests.csv")


class StudentRequest(BaseModel):
    student_name: Optional[str] = Field(
        default=None,
        description="Name of the student; leave empty if not provided",
    )
    service: Optional[
        Literal[
            "duplicate_id_card",
            "bonafide_certificate",
            "transcript",
            "other",
        ]
    ] = Field(default=None, description="Requested college service")
    reason: Optional[str] = Field(
        default=None,
        description="Reason for the request; leave empty if not provided",
    )


class CampusState(TypedDict):
    message: str
    request: Optional[dict]
    approved: Optional[bool]
    reply: str
    intent: Optional[str]


def classify_intent(state: CampusState):
    prompt = f"""
    Classify the student's message into exactly one category:

    faq: Questions about college timings, exams, placements,
    academics, fees, facilities or rules.

    student_request: Requests to apply for ID cards,
    bonafide certificates, transcripts or other student services.

    other: Greetings or unrelated questions.

    Student message: {state['message']}

    Return only one category: faq, student_request, other.
    """
    response = llm.invoke(prompt)
    content = getattr(response, "content", None)
    intent = content.strip().lower() if isinstance(content, str) else ""

    if intent not in {"faq", "student_request", "other"}:
        intent = "invalid"

    return {"intent": intent}


def intent_router(state: CampusState):
    return state["intent"]


def student_support(state: CampusState):
    message = state["message"].strip()
    structured_llm = llm.with_structured_output(StudentRequest)

    try:
        request = structured_llm.invoke(
            "Extract the student name, service and reason from this "
            "student service request. Never invent a student name. "
            "Return missing information as empty or null.\n\n"
            f"Student message: {message}"
        )
    except (OutputParserException, ValidationError):
        return {
            "request": None,
            "reply": (
                "I couldn't read all the request details. Please include "
                "your name, the service you need and the reason."
            ),
        }

    request_data = request.model_dump()
    student_name = request_data["student_name"]
    if not isinstance(student_name, str) or not student_name.strip():
        return {
            "request": None,
            "reply": "Please provide your full name before submitting the request.",
        }

    service = request_data["service"]
    reason = request_data["reason"]
    missing_details = []
    if not service:
        missing_details.append("which service you need")
    if not isinstance(reason, str) or not reason.strip():
        missing_details.append("the reason for your request")
    if missing_details:
        return {
            "request": None,
            "reply": "Please provide " + " and ".join(missing_details) + ".",
        }

    request_data["student_name"] = student_name.strip()
    request_data["reason"] = reason.strip()
    return {
        "request": request_data,
        "reply": "Your request has been prepared and sent for admin approval.",
    }


def support_router(state: CampusState):
    if state["request"] is None:
        return "end"
    return "approval"


def admin_approval(state: CampusState):
    decision = str(
        interrupt(
            {
                "message": "A student service request needs your approval.",
                "request": state["request"],
            }
        )
    ).strip().lower()

    if decision in {"yes", "y"}:
        return {"approved": True}
    if decision in {"no", "n"}:
        return {"approved": False}
    return {
        "approved": None,
        "reply": "Please answer yes or no to approve or reject this request.",
    }


def approval_router(state: CampusState):
    if state["approved"] is None:
        return "approval"
    if state["approved"]:
        return "operations"
    return "decline"


def operations(state: CampusState):
    request = state["request"]
    if request is None:
        raise ValueError("Cannot save a request before student details are complete.")

    os.makedirs(os.path.dirname(REQUESTS_FILE), exist_ok=True)
    file_exists = os.path.exists(REQUESTS_FILE) and os.path.getsize(REQUESTS_FILE) > 0

    with open(REQUESTS_FILE, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["student_name", "service", "reason", "status"],
        )
        if not file_exists:
            writer.writeheader()
        writer.writerow({**request, "status": "Approved"})

    return {"reply": "Your request has been approved and saved successfully."}


def decline(_: CampusState):
    return {"reply": "Sorry, your request was not approved by the college admin."}


def faq_agent(state: CampusState):
    response = llm.invoke(
        "You are Campus Buddy, a helpful college assistant. "
        "Answer student questions about college academics, "
        "placements, exams, timings and facilities. "
        "If you don't know the answer, say so honestly.\n\n"
        f"Student question: {state['message']}"
    )
    return {"reply": response.content}


def other_agent(state: CampusState):
    response = llm.invoke(
        "You are Campus Buddy, a friendly college helpdesk assistant. "
        "Respond briefly to greetings and unrelated messages, and guide "
        "the student to ask about college information or student services.\n\n"
        f"Student message: {state['message']}"
    )
    return {"reply": response.content}


def invalid_intent(_: CampusState):
    return {
        "reply": (
            "Sorry, I couldn't determine how to route that message. "
            "Please rephrase it as a college question or student service request."
        )
    }


builder = StateGraph(CampusState)

builder.add_node("classify_intent", classify_intent)
builder.add_node("faq_agent", faq_agent)
builder.add_node("student_support", student_support)
builder.add_node("other_agent", other_agent)
builder.add_node("invalid_intent", invalid_intent)
builder.add_node("admin_approval", admin_approval)
builder.add_node("operations", operations)
builder.add_node("decline", decline)

builder.add_edge(START, "classify_intent")
builder.add_conditional_edges(
    "classify_intent",
    intent_router,
    {
        "faq": "faq_agent",
        "student_request": "student_support",
        "other": "other_agent",
        "invalid": "invalid_intent",
    },
)
builder.add_edge("faq_agent", END)
builder.add_edge("other_agent", END)
builder.add_edge("invalid_intent", END)
builder.add_conditional_edges(
    "student_support",
    support_router,
    {
        "approval": "admin_approval",
        "end": END,
    },
)
builder.add_conditional_edges(
    "admin_approval",
    approval_router,
    {
        "approval": "admin_approval",
        "operations": "operations",
        "decline": "decline",
    },
)
builder.add_edge("operations", END)
builder.add_edge("decline", END)

memory = InMemorySaver()
graph = builder.compile(checkpointer=memory)
