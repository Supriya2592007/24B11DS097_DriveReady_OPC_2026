# Campus Buddy

Campus Buddy is a college helpdesk assistant built with Python, LangChain, LangGraph and Groq. It answers college FAQs, responds to greetings and unrelated messages, and routes student service requests through a human approval step.

## Setup

1. Open this folder in VS Code and select its Python interpreter.
2. Create and activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Install the project dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

4. Create a `.env` file in the project folder and add your Groq API key:

   ```text
   GROQ_API_KEY=your_groq_api_key
   ```

   Keep `.env` private. It is excluded from Git; do not paste your real key into source files or commit it.

## Run

With the virtual environment active, start the command-line assistant:

```powershell
python app.py
```

Campus Buddy asks for a student message. If it is a complete student service request, the app displays the extracted details and asks the administrator for `yes` or `no`. Invalid answers are not submitted; the app asks again. Approved requests are appended to `data/requests.csv`, which is created automatically and excluded from Git. Rejected, incomplete, FAQ and greeting interactions are not written there.

## Workflow

The intent classifier sends each message to a specialized path. Student requests are extracted into shared graph state, checked for missing details, and paused with LangGraph `interrupt()` for human approval. The command-line app resumes the same checkpoint using the same `thread_id` and `Command(resume=...)`.

```mermaid
flowchart TD
    A([Start]) --> B[Classify intent]
    B -->|FAQ| C[FAQ agent]
    B -->|Greeting or unrelated| D[Other agent]
    B -->|Unexpected classifier output| E[Routing error reply]
    B -->|Student service request| F[Student Support]
    C --> Z([End])
    D --> Z
    E --> Z
    F -->|Name or details missing| G[Ask student to clarify]
    G --> Z
    F -->|Complete request| H[Admin Approval - interrupt]
    H -->|Invalid decision| H
    H -->|Approved| I[Operations: save CSV]
    H -->|Rejected| J[Decline]
    I --> Z
    J --> Z
```

The graph uses an in-memory checkpointer, so pending approvals are resumable while the application process is running. Each run gets a unique thread ID; pending work is not persisted across application restarts.

## Example workflows

- `Hi` → Other agent → greeting.
- `What are the college timings?` → FAQ agent → college information.
- `How can I prepare for placements?` → FAQ agent → placement advice.
- `Hi, I am Supriya. I lost my ID card and need a duplicate.` → Student Support → admin approval → Operations or Decline.
- `I am Ravi. I need a bonafide certificate for scholarship.` → Student Support → admin approval → Operations or Decline.
- `I need a duplicate ID card.` → Student Support → asks for the missing name; no approval is started.

## Tests

Run the workflow tests with:

```powershell
python -m unittest -v test_workflow
```

The automated tests use mocked LLM responses and a temporary CSV file. They verify routing, incomplete requests, approval and rejection, invalid admin input, API-error messaging, and thread isolation without making live Groq calls or changing the private request CSV.
