import csv
import logging
import os
from typing import Literal, Optional
from uuid import uuid4

from langchain_core.exceptions import OutputParserException
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from tools import llm


logger = logging.getLogger("campus_buddy")
REQUESTS_FILE = os.path.join(os.path.dirname(__file__), "data", "requests.csv")


class StudentRequest(BaseModel):
    student_name: Optional[str] = Field(
        default=None,
        description="Student's name; leave empty if the message does not provide it",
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
        description="Reason for the service request",
    )


class IntentDecision(BaseModel):
    intent: Literal[
        "faq",
        "greeting",
        "student_request",
        "student_communication",
        "other",
    ]


def judge_intent(message: str) -> str:
    decision = llm.with_structured_output(IntentDecision).invoke(
        "Choose the best intent for this Campus Buddy message. "
        "Use student_communication only to draft an announcement or other "
        "student-facing message. Use student_request only when the student "
        "is asking to obtain a service, not merely asking how its process works. "
        "Use faq for college information or application-process questions, "
        "greeting for greetings, and other when none fit. Do not invent facts.\n\n"
        f"Message: {message}"
    )
    return decision.intent


def student_support(state):
    logger.info("Agent executed: student_support")
    message = state["message"].strip()
    if state["intent"] == "greeting":
        return {
            "answer": (
                "Hi! I'm Campus Buddy. I can help with college information, "
                "student services, and request guidance."
            ),
            "done": state["done"] + ["student_support"],
        }

    if state["intent"] != "student_request":
        response = llm.invoke(
            "You are Campus Buddy, a college helpdesk assistant. Answer only "
            "from the verified facts in the conversation. No college-specific "
            "facts or procedures have been provided, so do not make up office "
            "hours, forms, fees, deadlines, eligibility rules, or contacts. "
            "For a general process question, offer cautious generic guidance "
            "and say the student should confirm exact requirements with the "
            "college administration. For an unknown fact, say it is not "
            "verified and direct the student to an official college source. "
            "Keep the answer concise.\n\n"
            f"Student message: {message}"
        )
        return {
            "answer": response.content,
            "done": state["done"] + ["student_support"],
        }

    try:
        request = llm.with_structured_output(StudentRequest).invoke(
            "Extract only the student's name, requested service and reason "
            "from this service request. Never invent details. Use null for "
            "missing values. Map duplicate ID card, bonafide certificate, "
            "transcript, and other services to their matching enum values.\n\n"
            f"Student message: {message}"
        )
    except (OutputParserException, ValidationError):
        return {
            "request": None,
            "answer": (
                "I couldn't read all the request details. Please provide "
                "your name, the service you need, and the reason."
            ),
            "done": state["done"] + ["student_support"],
        }

    request_data = request.model_dump()
    student_name = request_data["student_name"]
    service = request_data["service"]
    reason = request_data["reason"]
    missing = []
    if not isinstance(student_name, str) or not student_name.strip():
        missing.append("your full name")
    if not service:
        missing.append("which service you need")
    if not isinstance(reason, str) or not reason.strip():
        missing.append("the reason for your request")

    if missing:
        return {
            "request": None,
            "answer": "Please provide " + ", ".join(missing) + ".",
            "done": state["done"] + ["student_support"],
        }

    request_data["student_name"] = student_name.strip()
    request_data["reason"] = reason.strip()
    return {
        "request": request_data,
        "answer": "Your request is ready for admin review.",
        "done": state["done"] + ["student_support"],
    }


def student_communication(state):
    logger.info("Agent executed: student_communication")
    response = llm.invoke(
        "You are Campus Buddy's Student Communication Agent. Draft a clear, "
        "professional student-facing college announcement based only on the "
        "details provided. Do not invent dates, eligibility, locations, links, "
        "or other facts; mark missing details as placeholders or ask the admin "
        "to supply them. This is a draft only: do not claim it was published "
        "or sent. Include a short note that admin approval is required before "
        "distribution.\n\n"
        f"Admin request: {state['message']}"
    )
    post = response.content
    return {
        "post": post,
        "done": state["done"] + ["student_communication"],
    }


def admin_approval(state):
    logger.info("Agent executed: admin_approval")
    while True:
        decision = str(
            interrupt(
                {
                    "message": (
                        "A student service request needs your approval. "
                        "Enter yes or no."
                    ),
                    "request": state["request"],
                }
            )
        ).strip().lower()
        if decision in {"yes", "y"}:
            logger.info("Admin approved a student service request")
            return {
                "approved": True,
                "done": state["done"] + ["admin_approval"],
            }
        if decision in {"no", "n"}:
            logger.info("Admin rejected a student service request")
            return {
                "approved": False,
                "done": state["done"] + ["admin_approval"],
            }


def operations(state):
    if state["approved"] is not True or "admin_approval" not in state["done"]:
        raise PermissionError("Operations requires an approved admin decision.")
    request = state["request"]
    if request is None:
        raise ValueError("Cannot save a request before details are complete.")

    os.makedirs(os.path.dirname(REQUESTS_FILE), exist_ok=True)
    file_exists = os.path.exists(REQUESTS_FILE) and os.path.getsize(REQUESTS_FILE) > 0
    fields = ["student_name", "service", "reason", "status"]
    with open(REQUESTS_FILE, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        if not file_exists:
            writer.writeheader()
        writer.writerow({**request, "status": "Approved"})

    receipt_id = uuid4().hex[:10].upper()
    receipt = (
        "Campus Buddy Request Receipt\n"
        f"Receipt ID: {receipt_id}\n"
        f"Student: {request['student_name']}\n"
        f"Service: {request['service']}\n"
        f"Reason: {request['reason']}\n"
        "Status: Approved\n"
    )
    logger.info("Operations saved an approved request to data/requests.csv")
    return {
        "receipt": receipt,
        "done": state["done"] + ["operations"],
    }


def decline(state):
    logger.info("Agent executed: decline")
    return {"done": state["done"] + ["decline"]}
