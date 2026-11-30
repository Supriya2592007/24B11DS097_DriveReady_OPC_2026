# &#x20;Campus Buddy: AI-Powered College Helpdesk
## Google Colab Notebook
-https://colab.research.google.com/drive/1odRrRaDqvQp1BqTwYdFz6wCIXWdhg_zy?usp=sharing

## &#x20;Project Overview

Campus Buddy is an AI-powered college helpdesk assistant designed to help students get information about college activities, academic details, placements, examinations, facilities, and student services.

It uses a multi-agent workflow built with **LangGraph** to understand student queries, identify their intent, and route them to the appropriate specialist agent.

## &#x20;Objectives

- Provide a conversational interface for common college-related queries.
- Classify student messages based on their intent.
- Route queries to specialized agents.
- Provide information about college facilities and student services.
- Handle greetings and unrelated queries appropriately.

## Technologies Used

- Python
- LangChain
- LangGraph
- ChatGroq
- Pydantic
- Google Colab

## &#x20;System Architecture

Campus Buddy follows a multi-node intent-routing architecture.

**Workflow:**

`START → Classify Intent → Specialist Agent → END`

The classifier identifies the student's intent and routes the message to one of three branches:

1. **FAQ Agent:** Handles questions about college timings, library, facilities, academics, placements, attendance, examinations, and other college-related information.
2. **Student Request Agent:** Handles student service queries such as ID cards, certificates, scholarships, and administrative procedures.
3. **Other:** Handles greetings and unrelated queries.

## &#x20;Intent Classification

The system uses a structured output schema with Pydantic to classify messages into three categories:

| Intent            | Purpose                                      |
| ----------------- | -------------------------------------------- |
| `faq`             | College-related questions                    |
| `student_request` | Student services and administrative requests |
| `other`           | Greetings and unrelated queries              |

## &#x20;Key Components

- **Intent Classifier:** Uses ChatGroq with structured output to identify the query category.
- **FAQ Specialist Agent:** Uses the `get_college_info` tool to retrieve available college information.
- **Student Services Agent:** Uses the `get_student_service` tool to retrieve available service information.
- **LangGraph Workflow:** Connects all nodes and manages conditional routing.
- **Other Node:** Provides a welcome message for greetings and unrelated queries.

## &#x20;Testing

The workflow was designed to test different types of student messages, including:

- College timings and library information.
- Duplicate ID card requests.
- Scholarship application queries.
- Placement eligibility questions.
- Semester result queries.
- Telugu-English mixed-language questions.
- Greetings and unrelated messages.

The tests help verify whether the classifier selects the appropriate intent and routes the message to the correct node.

## &#x20;Hands-On Observations

- Successfully created a multi-node workflow using LangGraph.
- Implemented structured intent classification using Pydantic.
- Connected specialist agents to their respective tools.
- Used conditional edges to route student queries.
- Visualized the workflow using Mermaid graph rendering.
- Tested standard and bilingual student queries.
- The current implementation uses predefined sample information rather than a live college database.

## &#x20;Current Limitations

- College information is currently stored in predefined dictionaries.
- Placement statistics, company details, examination schedules, and results are not connected to live college data.
- Student service requests are not actually submitted or stored.
- The workflow does not currently use persistent conversation memory.

## &#x20;Summary

Campus Buddy demonstrates how LangGraph can be used to build a multi-agent college helpdesk system. By combining intent classification, specialist agents, tools, and conditional routing, the system provides a foundation for handling different categories of student queries through a single conversational assistant.
