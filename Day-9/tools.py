import csv
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv
from langchain_groq import ChatGroq


load_dotenv()
logger = logging.getLogger("campus_buddy")

api_key = os.getenv("GROQ_API_KEY")
if not api_key:
    raise ValueError("GROQ_API_KEY not found in .env file")

llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0,
    api_key=api_key,
)

REQUESTS_FILE = os.path.join(os.path.dirname(__file__), "data", "requests.csv")
SHEET_HEADERS = [
    "Request ID",
    "Student Name",
    "Service",
    "Reason",
    "Status",
    "Submitted At",
    "Admin Remarks",
]


class GoogleSheetsIntegrationError(RuntimeError):
    pass


class RequestStorageError(RuntimeError):
    pass


def save_request_csv(request, status="Approved"):
    if status != "Approved":
        raise ValueError("Only approved requests can be saved.")

    os.makedirs(os.path.dirname(REQUESTS_FILE), exist_ok=True)
    file_exists = os.path.exists(REQUESTS_FILE) and os.path.getsize(REQUESTS_FILE) > 0
    fields = ["student_name", "service", "reason", "status"]
    row = {field: request.get(field, "") for field in fields}
    row["status"] = status

    with open(REQUESTS_FILE, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)
    return "csv"


def _credentials_path():
    configured_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    candidates = []
    if configured_path:
        candidates.append(Path(configured_path).expanduser())
    candidates.extend(
        [
            Path(__file__).resolve().parent / "credentials.json",
            Path.home() / "Downloads" / "credentials.json",
        ]
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise GoogleSheetsIntegrationError(
        "Google service-account credentials were not found. Set "
        "GOOGLE_APPLICATION_CREDENTIALS or place credentials.json in Downloads."
    )


def _append_to_google_sheet(request, status, admin_remarks):
    try:
        import gspread
        from google.auth.exceptions import GoogleAuthError
        from requests.exceptions import RequestException
    except ImportError as error:
        raise GoogleSheetsIntegrationError(
            "Google Sheets dependencies are not installed."
        ) from error

    sheet_id = os.getenv("SHEET_ID")
    if not sheet_id:
        raise GoogleSheetsIntegrationError("SHEET_ID is not configured.")

    try:
        credentials = _credentials_path()
        client = gspread.service_account(filename=str(credentials))
        worksheet = client.open_by_key(sheet_id).sheet1
        existing_headers = worksheet.row_values(1)
        if not existing_headers:
            worksheet.update(values=[SHEET_HEADERS], range_name="A1:G1")
        elif existing_headers != SHEET_HEADERS:
            raise GoogleSheetsIntegrationError(
                "The configured worksheet does not have the Campus Buddy headers."
            )

        request_id = request["request_id"]
        if worksheet.find(request_id, in_column=1) is not None:
            return False

        worksheet.append_row(
            [
                request_id,
                request.get("student_name", ""),
                request.get("service", ""),
                request.get("reason", ""),
                status,
                request.get("submitted_at", ""),
                admin_remarks,
            ],
            value_input_option="USER_ENTERED",
        )
        return True
    except GoogleSheetsIntegrationError:
        raise
    except (
        GoogleAuthError,
        RequestException,
        OSError,
        gspread.exceptions.GSpreadException,
        ValueError,
    ) as error:
        raise GoogleSheetsIntegrationError(
            "Google Sheets could not store the approved request."
        ) from error


def save_request(request, status="Approved", admin_remarks=""):
    if status != "Approved":
        raise ValueError("Only approved requests can be saved.")
    if not request.get("request_id"):
        raise ValueError("An approved request must have a request ID.")

    try:
        if not os.getenv("SHEET_ID"):
            raise GoogleSheetsIntegrationError("SHEET_ID is not configured.")
        appended = _append_to_google_sheet(request, status, admin_remarks)
        return "sheets" if appended else "sheets_duplicate"
    except GoogleSheetsIntegrationError as error:
        logger.warning(
            "Google Sheets unavailable (%s); using CSV fallback",
            error,
        )
        try:
            return save_request_csv(request, status=status)
        except (OSError, csv.Error, ValueError) as csv_error:
            logger.error(
                "Request storage failed after Sheets fallback (%s)",
                type(csv_error).__name__,
            )
            raise RequestStorageError(
                "The approved request could not be stored."
            ) from csv_error


def send_email(to_address, subject, body):
    sender = os.getenv("GMAIL_ADDRESS")
    password = os.getenv("GMAIL_APP_PASSWORD")
    if not sender or not password:
        logger.warning(
            "Email notification skipped; GMAIL_ADDRESS or GMAIL_APP_PASSWORD is missing"
        )
        return False
    if not to_address:
        logger.warning("Email notification skipped; recipient is not configured")
        return False
    if any(
        not isinstance(address, str)
        or "\r" in address
        or "\n" in address
        or "@" not in address
        for address in (sender, to_address)
    ):
        logger.warning("Email notification skipped; an email address is invalid")
        return False

    message = EmailMessage()
    message["From"] = sender
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)

    try:
        with smtplib.SMTP_SSL(
            "smtp.gmail.com",
            465,
            context=ssl.create_default_context(),
        ) as server:
            server.login(sender, password)
            server.send_message(message)
    except (OSError, smtplib.SMTPException):
        logger.warning("Email delivery failed")
        return False
    return True


def send_admin_notification_email(request):
    owner_email = os.getenv("OWNER_EMAIL")
    request_id = request.get("request_id", "Not available")
    body = (
        "A Campus Buddy student service request is awaiting admin approval.\n\n"
        f"Request ID: {request_id}\n"
        f"Student: {request.get('student_name', '')}\n"
        f"Service: {request.get('service', '')}\n"
        f"Reason: {request.get('reason', '')}\n"
    )
    return send_email(
        owner_email,
        f"Campus Buddy approval needed: {request_id}",
        body,
    )


def send_student_status_email(request, approved, admin_remarks=""):
    student_email = request.get("email")
    if not student_email:
        return False

    status = "approved" if approved else "rejected"
    body = (
        f"Your Campus Buddy request has been {status}.\n\n"
        f"Request ID: {request.get('request_id', 'Not available')}\n"
        f"Service: {request.get('service', '')}\n"
        f"Reason: {request.get('reason', '')}\n"
        f"Admin remarks: {admin_remarks or 'None provided'}\n"
    )
    return send_email(
        student_email,
        f"Campus Buddy request {status}",
        body,
    )
