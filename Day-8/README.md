# Campus Buddy

Campus Buddy is a college helpdesk assistant built with Python, LangChain, LangGraph and Groq. Day 8 adds a supervisor that coordinates student support, student communication, admin approval, operations and decline agents. The Day 7 workflow remains available in `graph.py` as a reference.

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

4. Keep the existing `.env` file private. It must contain your Groq API key:

   ```text
   GROQ_API_KEY=your_groq_api_key
   ```

   Keep `.env` private. It is excluded from Git; do not paste your real key into source files or commit it.

## Run

With the virtual environment active, start the multi-agent command-line assistant:

```powershell
python app.py
```

Campus Buddy accepts messages until you enter `quit` or `exit`. Every message gets a separate thread ID. A complete student service request pauses for an administrator's `yes` or `no`; invalid answers are not submitted. Only approved requests are appended to `data/requests.csv`, with a receipt shown to the user. Rejected, incomplete, FAQ, greeting and communication-draft interactions are not written there. Communication output is a draft and is never published automatically.

## Workflow

Simple rules route clear greetings, FAQs, service requests and admin draft requests; uncertain messages use structured LLM judgement. Agents return to the supervisor after their work. Student requests are extracted into shared graph state, checked for missing details, and paused with LangGraph `interrupt()` for human approval. The command-line app resumes the same checkpoint using the same `thread_id` and `Command(resume=...)`. Operations independently checks that approval was recorded before writing the CSV.

```mermaid
flowchart TD
    A([Start]) --> B[Supervisor]
    B -->|FAQ, greeting, request| C[Student Support]
    B -->|Announcement draft| D[Student Communication]
    C --> B
    D --> B
    B -->|Complete request only| E[Admin Approval - interrupt]
    E --> B
    B -->|Approved only| F[Operations: save CSV and receipt]
    B -->|Rejected only| G[Decline]
    F --> B
    G --> B
    B -->|Done| Z([Finish])
```

The graph uses an in-memory checkpointer, so pending approvals are resumable while the application process is running. Each run gets a unique thread ID; pending work is not persisted across application restarts.

## Example workflows

- `Hi` → Student Support → greeting.
- `What are the college timings?` → Student Support → verified answer or directs the student to an official source.
- `How can I apply for a bonafide certificate?` → Student Support → cautious general guidance.
- `I am Supriya. I lost my ID card and need a duplicate.` → Student Support → admin approval → Operations or Decline.
- `Admin: Draft a placement announcement for students.` → Student Communication → draft for admin review.
- `I need a duplicate ID card.` → Student Support → asks for the missing name; no approval is started.

Logs are written to `team.log` and the terminal. The logger records workflow decisions and agent activity, not student names, request details or API keys. The graph invocation uses a top-level recursion limit of 15 to stop accidental routing loops.

## Tests

Run the workflow tests with:

```powershell
python -m unittest -v test_workflow
```

The automated tests use mocked LLM responses and a temporary CSV file. Run both the Day 7 reference tests and Day 8 supervisor tests:

```powershell
python -m unittest -v
```

Tests do not make live Groq calls or change the private request CSV.
