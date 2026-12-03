import csv
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import app
import agents as day8_agents
import graph as campus_graph
import tools
from groq import APIError
from langgraph.types import Command


class MockGroqAPIError(APIError):
    def __init__(self):
        Exception.__init__(self, "mock API failure")


class FakeStructuredLLM:
    def __init__(self, parent, schema):
        self.parent = parent
        self.schema = schema

    def invoke(self, prompt):
        self.parent.prompts.append(prompt)
        if self.parent.error:
            raise self.parent.error
        if self.parent.structured_error:
            raise self.parent.structured_error
        if self.schema is day8_agents.IntentDecision:
            return day8_agents.IntentDecision(intent=self.parent.intent)
        for message, request in self.parent.requests.items():
            if f"Student message: {message}" in prompt:
                return request
        return self.parent.request


class FakeLLM:
    def __init__(self, intent="other", reply="Mock reply", request=None):
        self.intent = intent
        self.reply = reply
        self.request = request or campus_graph.StudentRequest()
        self.prompts = []
        self.error = None
        self.structured_error = None
        self.requests = {}

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        if "Classify the student's message" in prompt:
            return SimpleNamespace(content=self.intent)
        return SimpleNamespace(content=self.reply)

    def with_structured_output(self, schema):
        return FakeStructuredLLM(self, schema)


class CampusBuddyWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.requests_file = os.path.join(self.temp_dir.name, "data", "requests.csv")
        self.original_requests_file = campus_graph.REQUESTS_FILE
        campus_graph.REQUESTS_FILE = self.requests_file
        self.original_day8_requests_file = tools.REQUESTS_FILE
        tools.REQUESTS_FILE = self.requests_file
        self.sheets_patch = patch(
            "tools._append_to_google_sheet",
            side_effect=tools.GoogleSheetsIntegrationError("mock failure"),
        )
        self.sheets_patch.start()
        self.admin_email_patch = patch(
            "app.send_admin_notification_email",
            return_value=False,
        )
        self.admin_email_patch.start()
        self.student_email_patch = patch(
            "agents.send_student_status_email",
            return_value=False,
        )
        self.student_email_patch.start()
        self.fake_llm = FakeLLM()
        self.original_llm = campus_graph.llm
        campus_graph.llm = self.fake_llm
        self.original_day8_llm = day8_agents.llm
        day8_agents.llm = self.fake_llm

    def tearDown(self):
        campus_graph.llm = self.original_llm
        campus_graph.REQUESTS_FILE = self.original_requests_file
        day8_agents.llm = self.original_day8_llm
        tools.REQUESTS_FILE = self.original_day8_requests_file
        self.student_email_patch.stop()
        self.admin_email_patch.stop()
        self.sheets_patch.stop()
        self.temp_dir.cleanup()

    def invoke(self, message, thread_id="test-thread"):
        return campus_graph.graph.invoke(
            {
                "message": message,
                "request": None,
                "approved": None,
                "reply": "",
                "intent": None,
            },
            config={"configurable": {"thread_id": thread_id}},
        )

    def resume(self, decision, thread_id="test-thread"):
        return campus_graph.graph.invoke(
            Command(resume=decision),
            config={"configurable": {"thread_id": thread_id}},
        )

    def read_saved_requests(self):
        with open(self.requests_file, newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_greeting_routes_to_other_agent_without_admin_approval(self):
        self.fake_llm.intent = "other"
        self.fake_llm.reply = "Hello! How can I help?"

        result = self.invoke("Hi")

        self.assertEqual(result["intent"], "other")
        self.assertEqual(result["reply"], "Hello! How can I help?")
        self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_faq_questions_use_faq_agent_without_admin_approval(self):
        self.fake_llm.intent = "faq"
        for question in (
            "What are the college timings?",
            "How can I prepare for placements?",
        ):
            with self.subTest(question=question):
                result = self.invoke(question, thread_id=question)
                self.assertEqual(result["intent"], "faq")
                self.assertEqual(result["reply"], "Mock reply")
                self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_approved_duplicate_id_request_is_saved(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost ID card",
        )

        pending = self.invoke(
            "Hi, I am Supriya. I lost my ID card and need a duplicate."
        )
        self.assertIn("__interrupt__", pending)
        self.assertEqual(
            pending["__interrupt__"][0].value["request"]["student_name"],
            "Supriya",
        )

        result = self.resume("yes")

        self.assertIn("approved and saved", result["reply"])
        self.assertEqual(
            self.read_saved_requests(),
            [
                {
                    "student_name": "Supriya",
                    "service": "duplicate_id_card",
                    "reason": "Lost ID card",
                    "status": "Approved",
                }
            ],
        )

    def test_rejected_bonafide_request_is_not_saved(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship application",
        )

        pending = self.invoke(
            "I am Ravi. I need a bonafide certificate for scholarship."
        )
        self.assertIn("__interrupt__", pending)

        result = self.resume("no")

        self.assertIn("not approved", result["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

    def test_missing_name_does_not_start_admin_approval(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            service="duplicate_id_card",
            reason="Lost ID card",
        )

        result = self.invoke("I need a duplicate ID card.")

        self.assertIn("full name", result["reply"])
        self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_incomplete_service_request_does_not_start_admin_approval(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(student_name="Ravi")

        result = self.invoke("I need help with a college service.")

        self.assertIn("service", result["reply"])
        self.assertIn("reason", result["reply"])
        self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_invalid_admin_resume_requests_a_valid_decision(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship application",
        )

        pending = self.invoke("Bonafide certificate request")
        self.assertIn("__interrupt__", pending)

        retried = self.resume("maybe")

        self.assertIn("__interrupt__", retried)
        self.assertIn("yes or no", retried["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

        rejected = self.resume("no")
        self.assertIn("not approved", rejected["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

    def test_cli_retries_invalid_admin_input_and_reuses_thread_config(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost ID card",
        )
        output = StringIO()
        with (
            patch("builtins.input", side_effect=["perhaps", "yes"]),
            patch.object(
                app.graph,
                "invoke",
                wraps=app.graph.invoke,
            ) as graph_invoke,
            redirect_stdout(output),
        ):
            reply = app.run_campus_buddy("I need a duplicate ID card.")

        self.assertIn("approved and saved", reply)
        self.assertIn("Please enter yes or no.", output.getvalue())
        self.assertEqual(graph_invoke.call_count, 2)
        first_config = graph_invoke.call_args_list[0].kwargs["config"]
        second_config = graph_invoke.call_args_list[1].kwargs["config"]
        self.assertEqual(first_config, second_config)
        self.assertEqual(len(self.read_saved_requests()), 1)

    def test_app_creates_distinct_threads_for_independent_requests(self):
        self.fake_llm.intent = "student_request"
        self.fake_llm.request = campus_graph.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship application",
        )
        thread_ids = [
            UUID("00000000-0000-0000-0000-000000000001"),
            UUID("00000000-0000-0000-0000-000000000002"),
        ]
        output = StringIO()
        with (
            patch("app.uuid4", side_effect=thread_ids),
            patch("builtins.input", side_effect=["yes", "no"]),
            patch.object(app.graph, "invoke", wraps=app.graph.invoke) as graph_invoke,
            redirect_stdout(output),
        ):
            app.run_campus_buddy("First student request")
            app.run_campus_buddy("Second student request")

        configs = [
            call.kwargs["config"]
            for call in graph_invoke.call_args_list
        ]
        first_thread = configs[0]["configurable"]["thread_id"]
        second_thread = configs[2]["configurable"]["thread_id"]
        self.assertNotEqual(first_thread, second_thread)
        self.assertEqual(configs[0], configs[1])
        self.assertEqual(configs[2], configs[3])
        saved = self.read_saved_requests()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["student_name"], "Ravi")

    def test_pending_requests_do_not_share_state_across_threads(self):
        self.fake_llm.intent = "student_request"
        first_request = campus_graph.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost ID card",
        )
        second_request = campus_graph.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship application",
        )

        self.fake_llm.request = first_request
        first_pending = self.invoke("First request", thread_id="first-thread")
        self.fake_llm.request = second_request
        second_pending = self.invoke("Second request", thread_id="second-thread")

        self.assertEqual(
            first_pending["__interrupt__"][0].value["request"]["student_name"],
            "Supriya",
        )
        self.assertEqual(
            second_pending["__interrupt__"][0].value["request"]["student_name"],
            "Ravi",
        )
        first_result = self.resume("yes", thread_id="first-thread")
        second_result = self.resume("no", thread_id="second-thread")
        self.assertIn("approved and saved", first_result["reply"])
        self.assertIn("not approved", second_result["reply"])
        saved = self.read_saved_requests()
        self.assertEqual([row["student_name"] for row in saved], ["Supriya"])

    def test_unexpected_classifier_response_uses_helpful_fallback(self):
        self.fake_llm.intent = "student request"

        result = self.invoke("A message")

        self.assertEqual(result["intent"], "invalid")
        self.assertIn("couldn't determine", result["reply"])
        self.assertEqual(len(self.fake_llm.prompts), 1)
        self.assertNotIn("__interrupt__", result)

    def test_groq_api_error_is_reported_without_leaking_error_details(self):
        self.fake_llm.error = MockGroqAPIError()
        output = StringIO()
        with redirect_stdout(output):
            reply = app.run_campus_buddy("Tell me about college facilities.")

        self.assertIn("couldn't reach the Groq service", reply)
        self.assertNotIn("mock API failure", output.getvalue())


if __name__ == "__main__":
    unittest.main()
