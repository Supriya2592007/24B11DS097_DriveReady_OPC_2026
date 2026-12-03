import csv
import os
import tempfile
import unittest
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import agents
import bot
import tools
from telegram.error import TelegramError


class FakeStructuredLLM:
    def __init__(self, parent, schema):
        self.parent = parent
        self.schema = schema

    def invoke(self, _prompt):
        self.parent.prompts.append(_prompt)
        if self.schema is agents.IntentDecision:
            return agents.IntentDecision(intent=self.parent.intent)
        return self.parent.request


class FakeLLM:
    def __init__(self):
        self.intent = "student_request"
        self.prompts = []
        self.request = agents.StudentRequest(
            student_name="Test Student",
            service="bonafide_certificate",
            reason="Scholarship application",
            email="student@example.test",
        )

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return SimpleNamespace(content="Mock response")

    def with_structured_output(self, schema):
        return FakeStructuredLLM(self, schema)


class FakeWorksheet:
    def __init__(self):
        self.headers = []
        self.rows = []

    def row_values(self, row_number):
        return self.headers if row_number == 1 else []

    def update(self, values, range_name):
        self.headers = values[0]
        self.updated_range = range_name

    def find(self, value, in_column):
        for index, row in enumerate(self.rows, start=2):
            if row[in_column - 1] == value:
                return SimpleNamespace(row=index)
        return None

    def append_row(self, row, value_input_option):
        self.rows.append(row)
        self.value_input_option = value_input_option


class FakeSMTP:
    def __init__(self):
        self.message = None
        self.login_args = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        _ = (exc_type, exc_value, traceback)
        return False

    def login(self, sender, password):
        self.login_args = (sender, password)

    def send_message(self, message):
        self.message = message


class Day9ToolsTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "request_id": "REQ-TEST-1",
            "student_name": "Test Student",
            "service": "bonafide_certificate",
            "reason": "Scholarship application",
            "submitted_at": "2026-12-03T00:00:00+00:00",
            "email": "student@example.test",
        }

    def test_google_sheet_row_headers_and_duplicate_detection(self):
        worksheet = FakeWorksheet()

        def open_by_key(sheet_id):
            self.assertEqual(sheet_id, "mock-sheet")
            return SimpleNamespace(sheet1=worksheet)

        client = SimpleNamespace(
            open_by_key=open_by_key
        )
        with (
            patch.dict(os.environ, {"SHEET_ID": "mock-sheet"}),
            patch("tools._credentials_path", return_value="mock-credentials.json"),
            patch("gspread.service_account", return_value=client),
        ):
            first = tools.save_request(
                self.request,
                status="Approved",
                admin_remarks="Approved by admin",
            )
            duplicate = tools.save_request(
                self.request,
                status="Approved",
                admin_remarks="Approved by admin",
            )

        self.assertEqual(first, "sheets")
        self.assertEqual(duplicate, "sheets_duplicate")
        self.assertEqual(worksheet.headers, tools.SHEET_HEADERS)
        self.assertEqual(worksheet.updated_range, "A1:G1")
        self.assertEqual(worksheet.value_input_option, "USER_ENTERED")
        self.assertEqual(
            worksheet.rows,
            [
                [
                    "REQ-TEST-1",
                    "Test Student",
                    "bonafide_certificate",
                    "Scholarship application",
                    "Approved",
                    "2026-12-03T00:00:00+00:00",
                    "Approved by admin",
                ]
            ],
        )

    def test_missing_google_credentials_uses_csv_fallback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = os.path.join(temp_dir, "requests.csv")
            with (
                patch.object(tools, "REQUESTS_FILE", csv_path),
                patch.dict(os.environ, {"SHEET_ID": "mock-sheet"}),
                patch(
                    "tools._credentials_path",
                    side_effect=tools.GoogleSheetsIntegrationError(
                        "mock credentials missing"
                    ),
                ),
            ):
                backend = tools.save_request(self.request)

            self.assertEqual(backend, "csv")
            self.assertTrue(os.path.exists(csv_path))

    def test_missing_sheet_configuration_uses_existing_csv_schema(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = os.path.join(temp_dir, "requests.csv")
            with (
                patch.object(tools, "REQUESTS_FILE", csv_path),
                patch.dict(os.environ, {"SHEET_ID": ""}),
            ):
                backend = tools.save_request(self.request)

            with open(csv_path, newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(backend, "csv")
            self.assertEqual(
                rows,
                [
                    {
                        "student_name": "Test Student",
                        "service": "bonafide_certificate",
                        "reason": "Scholarship application",
                        "status": "Approved",
                    }
                ],
            )

    def test_rejected_requests_cannot_be_stored(self):
        with self.assertRaises(ValueError):
            tools.save_request(self.request, status="Rejected")

    def test_gmail_message_is_constructed_with_ssl_port_465(self):
        smtp = FakeSMTP()
        with (
            patch.dict(
                os.environ,
                {
                    "GMAIL_ADDRESS": "campus@example.test",
                    "GMAIL_APP_PASSWORD": "mock-app-password",
                },
            ),
            patch("tools.ssl.create_default_context", return_value=object()),
            patch("tools.smtplib.SMTP_SSL", return_value=smtp) as smtp_ssl,
        ):
            sent = tools.send_email(
                "owner@example.test",
                "Campus Buddy approval",
                "Request REQ-TEST-1 needs review.",
            )

        self.assertTrue(sent)
        smtp_ssl.assert_called_once()
        self.assertEqual(smtp_ssl.call_args.args[:2], ("smtp.gmail.com", 465))
        self.assertIsInstance(smtp.message, EmailMessage)
        self.assertEqual(smtp.message["To"], "owner@example.test")
        self.assertIn("REQ-TEST-1", smtp.message.get_content())
        self.assertNotIn("mock-app-password", smtp.message.as_string())

    def test_missing_gmail_configuration_skips_delivery(self):
        with patch.dict(
            os.environ,
            {"GMAIL_ADDRESS": "", "GMAIL_APP_PASSWORD": ""},
        ), patch("tools.smtplib.SMTP_SSL") as smtp_ssl:
            sent = tools.send_email("owner@example.test", "subject", "body")

        self.assertFalse(sent)
        smtp_ssl.assert_not_called()

    def test_student_status_email_contains_approval_details(self):
        with patch("tools.send_email", return_value=True) as send_email:
            sent = tools.send_student_status_email(
                self.request,
                approved=True,
                admin_remarks="Approved by admin",
            )

        self.assertTrue(sent)
        recipient, subject, body = send_email.call_args.args
        self.assertEqual(recipient, "student@example.test")
        self.assertIn("approved", subject)
        self.assertIn("REQ-TEST-1", body)
        self.assertIn("bonafide_certificate", body)
        self.assertIn("Approved by admin", body)

    def test_admin_email_notification_contains_request_details(self):
        with patch("tools.send_email", return_value=True) as send_email:
            sent = tools.send_admin_notification_email(self.request)

        self.assertTrue(sent)
        recipient, subject, body = send_email.call_args.args
        self.assertEqual(recipient, os.getenv("OWNER_EMAIL"))
        self.assertIn("REQ-TEST-1", subject)
        self.assertIn("Test Student", body)
        self.assertIn("Scholarship application", body)

    def test_telegram_application_requires_bot_configuration(self):
        with patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "", "OWNER_CHAT_ID": ""},
        ):
            with self.assertRaisesRegex(ValueError, "TELEGRAM_BOT_TOKEN"):
                bot.build_application()

    def test_telegram_application_registers_handlers_without_network_calls(self):
        with patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": "12345:mock-token",
                "OWNER_CHAT_ID": "9001",
            },
        ):
            application = bot.build_application()

        self.assertEqual(application.bot_data["owner_chat_id"], 9001)
        self.assertEqual(len(application.handlers[0]), 3)


class Day9TelegramTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_csv = tools.REQUESTS_FILE
        tools.REQUESTS_FILE = os.path.join(self.temp_dir.name, "requests.csv")
        self.fake_llm = FakeLLM()
        self.original_llm = agents.llm
        agents.llm = self.fake_llm
        self.sheets_patch = patch(
            "tools._append_to_google_sheet",
            side_effect=tools.GoogleSheetsIntegrationError("mock failure"),
        )
        self.sheets_patch.start()
        self.admin_email_patch = patch(
            "bot.send_admin_notification_email",
            return_value=False,
        )
        self.admin_email_mock = self.admin_email_patch.start()
        self.student_email_patch = patch(
            "agents.send_student_status_email",
            return_value=False,
        )
        self.student_email_mock = self.student_email_patch.start()
        self.fake_bot = SimpleNamespace(send_message=AsyncMock())
        self.application = SimpleNamespace(
            bot_data={
                "owner_chat_id": 9001,
                "conversation_threads": {},
                "pending_approvals": {},
                "approval_status": {},
                "approval_locks": {},
            },
            bot=self.fake_bot,
        )
        self.context = SimpleNamespace(application=self.application, bot=self.fake_bot)
        self.student_message = SimpleNamespace(
            text="I need a bonafide certificate for scholarship.",
            reply_text=AsyncMock(),
        )
        self.student_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1001),
            effective_user=SimpleNamespace(id=2001),
            effective_message=self.student_message,
        )

    def tearDown(self):
        agents.llm = self.original_llm
        tools.REQUESTS_FILE = self.original_csv
        self.student_email_patch.stop()
        self.admin_email_patch.stop()
        self.sheets_patch.stop()
        self.temp_dir.cleanup()

    async def submit_pending_request(self):
        await bot.handle_message(self.student_update, self.context)
        threads = self.application.bot_data["conversation_threads"]
        thread_id = threads["1001:2001"]
        return thread_id

    def approval_update(self, thread_id, answer, user_id=9001, chat_id=9001):
        query = SimpleNamespace(
            data=f"{answer}|{thread_id}",
            from_user=SimpleNamespace(id=user_id),
            message=SimpleNamespace(chat_id=chat_id),
            answer=AsyncMock(),
            edit_message_reply_markup=AsyncMock(),
        )
        return SimpleNamespace(callback_query=query), query

    async def test_student_message_reaches_supervisor_and_requests_admin(self):
        thread_id = await self.submit_pending_request()
        pending = self.application.bot_data["pending_approvals"][thread_id]

        self.assertIn(thread_id, self.application.bot_data["approval_status"])
        self.assertEqual(self.application.bot_data["approval_status"][thread_id], "pending")
        self.assertEqual(pending["request"]["student_name"], "Test Student")
        self.assertEqual(self.fake_bot.send_message.await_count, 1)
        admin_message = self.fake_bot.send_message.await_args.kwargs
        self.assertEqual(admin_message["chat_id"], 9001)
        keyboard = admin_message["reply_markup"]
        self.assertEqual(
            keyboard.inline_keyboard[0][0].callback_data,
            f"yes|{thread_id}",
        )
        self.assertEqual(
            keyboard.inline_keyboard[0][1].callback_data,
            f"no|{thread_id}",
        )
        self.student_message.reply_text.assert_awaited_once()
        self.admin_email_mock.assert_called_once_with(pending["request"])

    async def test_authorized_approval_resumes_same_thread_and_confirms_student(self):
        thread_id = await self.submit_pending_request()
        update, query = self.approval_update(thread_id, "yes")

        await bot.handle_approval(update, self.context)

        self.assertEqual(
            self.application.bot_data["approval_status"][thread_id],
            "completed",
        )
        self.assertEqual(
            self.application.bot_data["pending_approvals"],
            {},
        )
        query.answer.assert_awaited_once()
        student_delivery = self.fake_bot.send_message.await_args.kwargs
        self.assertEqual(student_delivery["chat_id"], 1001)
        self.assertIn("approved and saved", student_delivery["text"])
        self.student_email_mock.assert_called_once()
        self.assertTrue(self.student_email_mock.call_args.kwargs["approved"])
        with open(tools.REQUESTS_FILE, newline="", encoding="utf-8") as file:
            self.assertEqual(len(list(csv.DictReader(file))), 1)

    async def test_rejection_resumes_thread_without_csv_write(self):
        thread_id = await self.submit_pending_request()
        update, _ = self.approval_update(thread_id, "no")

        await bot.handle_approval(update, self.context)

        self.assertEqual(
            self.application.bot_data["approval_status"][thread_id],
            "completed",
        )
        self.student_email_mock.assert_called_once()
        self.assertFalse(self.student_email_mock.call_args.kwargs["approved"])
        self.assertFalse(os.path.exists(tools.REQUESTS_FILE))
        self.assertIn(
            "not approved",
            self.fake_bot.send_message.await_args.kwargs["text"],
        )

    async def test_unauthorized_callback_does_not_resume_graph(self):
        thread_id = await self.submit_pending_request()
        update, query = self.approval_update(thread_id, "yes", user_id=1234)

        with patch.object(bot.graph, "invoke", wraps=bot.graph.invoke) as invoke:
            await bot.handle_approval(update, self.context)

        invoke.assert_not_called()
        self.assertEqual(
            self.application.bot_data["approval_status"][thread_id],
            "pending",
        )
        query.answer.assert_awaited_once()

    async def test_repeated_callback_does_not_save_or_notify_twice(self):
        thread_id = await self.submit_pending_request()
        update, _ = self.approval_update(thread_id, "yes")

        await bot.handle_approval(update, self.context)
        await bot.handle_approval(update, self.context)

        with open(tools.REQUESTS_FILE, newline="", encoding="utf-8") as file:
            self.assertEqual(len(list(csv.DictReader(file))), 1)
        self.assertEqual(self.fake_bot.send_message.await_count, 2)

    async def test_each_student_conversation_gets_its_own_thread(self):
        await self.submit_pending_request()
        second_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1001),
            effective_user=SimpleNamespace(id=3002),
            effective_message=SimpleNamespace(
                text="I need a bonafide certificate for scholarship.",
                reply_text=AsyncMock(),
            ),
        )

        await bot.handle_message(second_update, self.context)

        threads = self.application.bot_data["conversation_threads"]
        self.assertNotEqual(threads["1001:2001"], threads["1001:3002"])

    async def test_telegram_delivery_failure_is_reported_without_internal_details(self):
        self.fake_bot.send_message.side_effect = TelegramError(
            "mock Telegram transport failure"
        )

        await bot.handle_message(self.student_update, self.context)

        thread_id = next(iter(self.application.bot_data["approval_status"]))
        self.assertEqual(
            self.application.bot_data["approval_status"][thread_id],
            "notification_failed",
        )
        self.assertIn(
            "couldn't notify the administrator",
            self.student_message.reply_text.await_args.args[0],
        )
        self.assertNotIn(
            "mock Telegram transport failure",
            self.student_message.reply_text.await_args.args[0],
        )


if __name__ == "__main__":
    unittest.main()
