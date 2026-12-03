import logging
import os
from uuid import uuid4

from groq import APIError
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from team import graph, initial_team_state
from tools import RequestStorageError, send_admin_notification_email


def configure_logging():
    logger = logging.getLogger("campus_buddy")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = logging.FileHandler(
            os.path.join(os.path.dirname(__file__), "team.log"),
            encoding="utf-8",
        )
        terminal_handler = logging.StreamHandler()
        file_handler.setFormatter(formatter)
        terminal_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        logger.addHandler(terminal_handler)
    return logger


logger = configure_logging()


def run_campus_buddy(message: str | None = None):
    if message is None:
        message = input("Student: ")

    config = {
        "recursion_limit": 15,
        "configurable": {"thread_id": str(uuid4())},
    }
    try:
        result = graph.invoke(initial_team_state(message), config=config)

        while "__interrupt__" in result:
            interrupt_data = result["__interrupt__"][0].value
            send_admin_notification_email(interrupt_data["request"])
            print("\nRequest Details:")
            print(interrupt_data["request"])

            while True:
                decision = input("\nAdmin Approval (yes/no): ").strip().lower()
                if decision in {"yes", "y", "no", "n"}:
                    break
                print("Please enter yes or no.")

            result = graph.invoke(Command(resume=decision), config=config)
    except GraphRecursionError:
        logger.error("Graph stopped at its configured recursion limit")
        reply = (
            "Campus Buddy reached its workflow step limit. "
            "Please start a new message or ask an administrator for help."
        )
        print("\nCampus Buddy:", reply)
        return reply
    except APIError:
        logger.error("Campus Buddy could not reach the Groq service")
        reply = (
            "Sorry, Campus Buddy couldn't reach the Groq service. "
            "Please check your connection and try again."
        )
        print("\nCampus Buddy:", reply)
        return reply
    except RequestStorageError:
        logger.error("Campus Buddy could not store an approved request")
        reply = (
            "Your request was approved, but Campus Buddy could not store it. "
            "Please contact the college helpdesk before submitting again."
        )
        print("\nCampus Buddy:", reply)
        return reply

    reply = result.get("reply", "")
    print("\nCampus Buddy:", reply)
    return reply


def main():
    while True:
        try:
            message = input("\nStudent (or 'quit' to exit): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if message.lower() in {"quit", "exit"}:
            return
        if message:
            run_campus_buddy(message)


if __name__ == "__main__":
    main()
