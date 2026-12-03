# Campus Buddy

Campus Buddy is a college helpdesk assistant built with Python, LangChain, LangGraph and Groq. Its supervisor coordinates student support, student communication, admin approval, operations and decline agents. The Day 7 workflow remains available in `graph.py` as a reference. Day 9 adds Telegram, Google Sheets and Gmail adapters without replacing the graph or terminal client.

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

4. Keep the existing `.env` file private and preserve its configured values. It should contain:

   ```text
   GROQ_API_KEY=...
   TELEGRAM_BOT_TOKEN=...
   OWNER_CHAT_ID=...
   SHEET_ID=...
   GMAIL_ADDRESS=...
   GMAIL_APP_PASSWORD=...
   OWNER_EMAIL=...
   ```

   The Telegram owner ID must be the admin's private chat/user ID. The downloaded service-account file is discovered at `Downloads\credentials.json` or the project root; optionally set `GOOGLE_APPLICATION_CREDENTIALS` to another path. Never commit credentials or paste secrets into source files.
5. Share the Google Sheet with the service-account email address and grant it edit access. The adapter creates the expected header row only when the worksheet is empty.

## Run

With the virtual environment active, start the multi-agent command-line assistant:

```powershell
python app.py
```

Campus Buddy accepts messages until you enter `quit` or `exit`. Every message gets a separate thread ID. A complete student service request pauses for an administrator's `yes` or `no`; invalid answers are not submitted. Only approved requests are written to Google Sheets, or to `data/requests.csv` when Sheets is unavailable; the user receives a receipt. Rejected, incomplete, FAQ, greeting and communication-draft interactions are not stored. Communication output is a draft and is never published automatically.

Start the Telegram interface in a separate terminal:

```powershell
python bot.py
```

The bot maintains a LangGraph thread for each Telegram user/chat conversation. An approval interrupt is sent to `OWNER_CHAT_ID` with Approve and Reject buttons. Only callbacks from the configured owner account in the owner chat are accepted. Callback state is kept in memory and repeated decisions are ignored.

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
    B -->|Approved only| F[Operations: save Sheets or CSV and receipt]
    B -->|Rejected only| G[Decline]
    F --> B
    G --> B
    B -->|Done| Z([Finish])
```

The graph uses an in-memory checkpointer, so pending approvals are resumable while the application process is running. The Telegram bot stores the corresponding thread ID and pending callback metadata in memory; pending work is not persisted across application restarts. Approved records are written to Google Sheets when configured and available, otherwise the existing four-column CSV is used. Gmail notices are best-effort and do not block request processing.

## Example workflows

- `Hi` → Student Support → greeting.
- `What are the college timings?` → Student Support → verified answer or directs the student to an official source.
- `How can I apply for a bonafide certificate?` → Student Support → cautious general guidance.
- `I am Supriya. I lost my ID card and need a duplicate.` → Student Support → admin approval → Operations or Decline.
- `Admin: Draft a placement announcement for students.` → Student Communication → draft for admin review.
- `I need a duplicate ID card.` → Student Support → asks for the missing name; no approval is started.

Logs are written to `team.log` and the terminal. The logger records workflow decisions and agent activity, not student names, request details or API keys. The graph invocation uses a top-level recursion limit of 15 to stop accidental routing loops.

## Telegram and integration testing

Install dependencies and run the complete mocked test suite from the project directory:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v
```

Tests mock Telegram updates, Sheets and SMTP; they do not call Telegram, append real Sheet rows or send email. For a live smoke test, use a dedicated Telegram bot, a test spreadsheet shared with the service account, and test email accounts. Do not test approvals against production data.

## Tests

The automated tests use mocked LLM responses and temporary CSV files. No live Groq, Telegram, Google Sheets or Gmail calls are made.
