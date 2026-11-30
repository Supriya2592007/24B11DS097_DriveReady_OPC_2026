
!pip install -q langgraph langchain langchain-groq pydantic

from typing import Literal
from typing_extensions import TypedDict
from pydantic import BaseModel, Field

from langgraph.graph import StateGraph, START, END
from langchain_groq import ChatGroq
from langchain.agents import create_agent
from langchain.tools import tool

from getpass import getpass

api_key = getpass("Enter Groq API Key: ")

llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0.2,
    api_key=api_key,
    max_retries=3
)

class CampusState(TypedDict):
    message: str
    intent: str
    reply: str

class Intent(BaseModel):
    intent: Literal[
        "student_request",
        "faq",
        "other"
    ] = Field(
        description=(
            "student_request = requests related to ID cards, certificates, "
            "scholarships, student records, administrative services or submitting requests; "
            "faq = questions about placements, academics, exams, college timings, "
            "fees, attendance, facilities, rules or college information; "
            "other = greetings or topics unrelated to the college helpdesk"
        )
    )

classifier = llm.with_structured_output(
    Intent,
    method="json_mode"
)

def classify(state: CampusState) -> dict:

    prompt = f"""
    You are an intent classification assistant for Campus Buddy.

    Classify the following student message into one of these intents:

    1. student_request
    2. faq
    3. other

    Return a valid JSON object:
    {{"intent": "string"}}

    Student Message: {state['message']}
    """

    result = classifier.invoke(prompt)

    return {"intent": result.intent}

COLLEGE_INFO = {
    "timings": "College timings are 9 AM to 4 PM.",
    "lunch": "Lunch break is from 1 PM to 2 PM.",
    "library": "Library timings are 9 AM to 5 PM.",
    "sports": "Sports activities are conducted on Friday."
}

@tool
def get_college_info(topic: str) -> str:
    """Get available college information such as timings, lunch, library and sports."""

    return COLLEGE_INFO.get(
        topic.lower().strip(),
        "This information is not available. Please contact the college office."
    )

@tool
def get_student_service(service: str) -> str:
    """Get sample information about student services such as ID cards, library fines and lab records."""

    services = {
        "id card": "Demo replacement ID card fee: Rs 100.",
        "library fine": "Demo library fine: Rs 50.",
        "lab record": "Demo lab record fee: Rs 200."
    }

    return services.get(
        service.lower().strip(),
        "This service information is not available. Please contact the college office."
    )

FAQ_PROMPT = """
You are Campus Buddy, a college FAQ specialist.

Use get_college_info for available college information.

Never invent placement statistics, company names, exam dates or results.

If information is unavailable, direct the student to the college office.

Keep answers concise and match the student's language.
"""

STUDENT_REQUEST_PROMPT = """
You are Campus Buddy, a student services specialist.

Use get_student_service for available student service information.

Help with ID cards, certificates, scholarships and administrative procedures.

Never claim a request has been submitted unless it actually has.

Do not invent fees or procedures.

Keep answers concise and match the student's language.
"""

faq_agent = create_agent(
    model=llm,
    tools=[get_college_info],
    system_prompt=FAQ_PROMPT
)

student_request_agent = create_agent(
    model=llm,
    tools=[get_student_service],
    system_prompt=STUDENT_REQUEST_PROMPT
)

def ask_agent(agent, message: str) -> str:

    result = agent.invoke({
        "messages": [
            {"role": "user", "content": message}
        ]
    })

    return result["messages"][-1].content

def answer_faq(state: CampusState) -> dict:

    return {
        "reply": ask_agent(
            faq_agent,
            state["message"]
        )
    }

def handle_student_request(state: CampusState) -> dict:

    return {
        "reply": ask_agent(
            student_request_agent,
            state["message"]
        )
    }

def other(state: CampusState) -> dict:

    return {
        "reply": (
            "Hello! I'm Campus Buddy. I can help with placements, "
            "academics, exams, student services, college rules and administration."
        )
    }

def route(state: CampusState) -> str:

    return state["intent"]

builder = StateGraph(CampusState)

builder.add_node("classify", classify)
builder.add_node("faq", answer_faq)
builder.add_node("student_request", handle_student_request)
builder.add_node("other", other)

builder.add_edge(START, "classify")

builder.add_conditional_edges(
    "classify",
    route,
    {
        "faq": "faq",
        "student_request": "student_request",
        "other": "other"
    }
)

builder.add_edge("faq", END)
builder.add_edge("student_request", END)
builder.add_edge("other", END)

graph = builder.compile()

from IPython.display import Image, display

display(
    Image(
        graph.get_graph().draw_mermaid_png()
    )
)

tests = [
    "What are the college timings?",
    "I need a duplicate ID card.",
    "Good morning!",
    "What are the library timings?",
    "I want to apply for a scholarship.",
    "What is the placement eligibility?",
    "Tell me about the college lunch timings."
]

for msg in tests:

    print("\nStudent:", msg)

    for step in graph.stream(
        {"message": msg},
        stream_mode="updates"
    ):

        print("  ", step)

tricky_tests = [
    "My ID card is lost. How can I get a replacement?",
    "hi",
    "Scholarship ki apply ela cheyyali?",
    "When will semester results be announced?",
    "Library lo books return cheyyakapothe em avuthundi?",
    "I want to know about placements.",
    "Can you help me with my attendance?"
]

for msg in tricky_tests:

    print("\nTricky Student:", msg)

    for step in graph.stream(
        {"message": msg},
        stream_mode="updates"
    ):

        print("  ", step)

def test_campus_buddy(message: str):

    result = graph.invoke({
        "message": message
    })

    print("Student:", message)
    print("Detected Intent:", result["intent"])
    print("Campus Buddy:", result["reply"])

test_campus_buddy("What are the college timings?")
test_campus_buddy("I lost my ID card.")
test_campus_buddy("Hello Campus Buddy!")
