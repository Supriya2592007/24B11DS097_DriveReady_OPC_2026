from uuid import uuid4

from groq import APIError
from langgraph.types import Command

from graph import graph


def run_campus_buddy(message: str | None = None):
    if message is None:
        message = input("Student: ")

    config = {"configurable": {"thread_id": str(uuid4())}}
    initial_state = {
        "message": message,
        "request": None,
        "approved": None,
        "reply": "",
        "intent": None,
    }

    try:
        result = graph.invoke(initial_state, config=config)

        while "__interrupt__" in result:
            interrupt_data = result["__interrupt__"][0].value
            print("\nRequest Details:")
            print(interrupt_data["request"])

            while True:
                decision = input("\nAdmin Approval (yes/no): ").strip().lower()
                if decision in {"yes", "y", "no", "n"}:
                    break
                print("Please enter yes or no.")

            result = graph.invoke(Command(resume=decision), config=config)
    except APIError:
        reply = (
            "Sorry, Campus Buddy couldn't reach the Groq service. "
            "Please check your connection and try again."
        )
        print("\nCampus Buddy:", reply)
        return reply

    reply = result.get("reply", "")
    print("\nCampus Buddy:", reply)
    return reply


if __name__ == "__main__":
    run_campus_buddy()
