import csv
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import agents
import app
import team
import tools
from langgraph.errors import GraphRecursionError
from langgraph.types import Command


class FakeStructuredLLM:
    def __init__(self, parent, schema):
        self.parent = parent
        self.schema = schema

    def invoke(self, prompt):
        self.parent.prompts.append(prompt)
        if self.parent.error:
            raise self.parent.error
        if self.schema is agents.IntentDecision:
            return agents.IntentDecision(intent=self.parent.intent)
        return self.parent.request


class FakeLLM:
    def __init__(self):
        self.intent = "other"
        self.reply = "Mock answer"
        self.request = agents.StudentRequest()
        self.error = None
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return SimpleNamespace(content=self.reply)

    def with_structured_output(self, schema):
        return FakeStructuredLLM(self, schema)


class Day8TeamWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.requests_file = os.path.join(self.temp_dir.name, "data", "requests.csv")
        self.original_requests_file = tools.REQUESTS_FILE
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
        self.original_llm = agents.llm
        agents.llm = self.fake_llm

    def tearDown(self):
        agents.llm = self.original_llm
        tools.REQUESTS_FILE = self.original_requests_file
        self.student_email_patch.stop()
        self.admin_email_patch.stop()
        self.sheets_patch.stop()
        self.temp_dir.cleanup()

    def invoke(self, message, thread_id=None):
        return team.graph.invoke(
            {
                "message": message,
                "request": None,
                "approved": None,
                "reply": "",
                "answer": "",
                "intent": None,
                "receipt": "",
                "post": "",
                "done": [],
                "next": "",
            },
            config={
                "recursion_limit": 15,
                "configurable": {"thread_id": thread_id or str(uuid4())},
            },
        )

    def resume(self, decision, thread_id):
        return team.graph.invoke(
            Command(resume=decision),
            config={
                "recursion_limit": 15,
                "configurable": {"thread_id": thread_id},
            },
        )

    def saved_requests(self):
        with open(self.requests_file, newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_faq_and_greeting_are_routed_to_student_support(self):
        faq = self.invoke("What are the college timings?")
        self.assertEqual(faq["intent"], "faq")
        self.assertIn("Mock answer", faq["reply"])
        self.assertIn("student_support", faq["done"])

        greeting = self.invoke("Hi")
        self.assertIn("Hi!", greeting["reply"])
        self.assertNotIn("student_communication", greeting["done"])

    def test_bonafide_process_question_is_not_submitted_as_a_request(self):
        result = self.invoke("How can I apply for a bonafide certificate?")
        self.assertEqual(result["intent"], "faq")
        self.assertIn("Mock answer", result["reply"])
        self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_student_communication_produces_a_draft_only(self):
        result = self.invoke("Admin: Draft a placement announcement for students.")
        self.assertIn("student_communication", result["done"])
        self.assertEqual(result["post"], "Mock answer")
        self.assertIn("Draft for admin review", result["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

    def test_approval_is_required_before_operations_save(self):
        self.fake_llm.request = agents.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost ID card",
        )
        thread_id = str(uuid4())
        pending = self.invoke(
            "I am Supriya. I lost my ID card and need a duplicate.",
            thread_id,
        )
        self.assertIn("__interrupt__", pending)
        self.assertEqual(pending["done"], ["student_support"])
        self.assertFalse(os.path.exists(self.requests_file))

        result = self.resume("yes", thread_id)
        self.assertTrue(result["approved"])
        self.assertIn("approved and saved", result["reply"])
        self.assertIn("Receipt ID:", result["receipt"])
        self.assertEqual(
            self.saved_requests(),
            [
                {
                    "student_name": "Supriya",
                    "service": "duplicate_id_card",
                    "reason": "Lost ID card",
                    "status": "Approved",
                }
            ],
        )
        for handler in app.logger.handlers:
            handler.flush()
        with open(
            os.path.join(os.path.dirname(app.__file__), "team.log"),
            encoding="utf-8",
        ) as file:
            logs = file.read()
        self.assertIn("Supervisor selected", logs)
        self.assertIn("Agent executed: student_support", logs)
        self.assertIn("Admin approved a student service request", logs)
        self.assertIn("Operations saved an approved request", logs)
        self.assertNotIn("Supriya", logs)

    def test_rejection_does_not_save_a_request(self):
        self.fake_llm.request = agents.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship",
        )
        thread_id = str(uuid4())
        self.invoke("I need a bonafide certificate for scholarship.", thread_id)
        result = self.resume("no", thread_id)

        self.assertFalse(result["approved"])
        self.assertIn("not approved", result["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

    def test_missing_details_stop_before_approval(self):
        self.fake_llm.request = agents.StudentRequest(
            service="bonafide_certificate",
            reason="Scholarship",
        )
        result = self.invoke("I need a bonafide certificate for scholarship.")

        self.assertIn("full name", result["reply"])
        self.assertNotIn("__interrupt__", result)
        self.assertFalse(os.path.exists(self.requests_file))

    def test_invalid_approval_is_interrupted_again(self):
        self.fake_llm.request = agents.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost card",
        )
        thread_id = str(uuid4())
        self.invoke("I need a duplicate ID card.", thread_id)
        retried = self.resume("maybe", thread_id)
        self.assertIn("__interrupt__", retried)
        self.assertFalse(os.path.exists(self.requests_file))

        rejected = self.resume("no", thread_id)
        self.assertIn("not approved", rejected["reply"])
        self.assertFalse(os.path.exists(self.requests_file))

    def test_independent_threads_keep_pending_requests_separate(self):
        first_id = str(uuid4())
        second_id = str(uuid4())
        self.fake_llm.request = agents.StudentRequest(
            student_name="Supriya",
            service="duplicate_id_card",
            reason="Lost card",
        )
        first = self.invoke("I need a duplicate ID card.", first_id)
        self.fake_llm.request = agents.StudentRequest(
            student_name="Ravi",
            service="bonafide_certificate",
            reason="Scholarship",
        )
        second = self.invoke("I need a bonafide certificate.", second_id)

        self.assertNotEqual(first_id, second_id)
        self.assertEqual(first["__interrupt__"][0].value["request"]["student_name"], "Supriya")
        self.assertEqual(second["__interrupt__"][0].value["request"]["student_name"], "Ravi")
        self.resume("yes", first_id)
        self.resume("no", second_id)
        self.assertEqual([row["student_name"] for row in self.saved_requests()], ["Supriya"])

    def test_operations_rejects_unapproved_state(self):
        with self.assertRaises(PermissionError):
            agents.operations(
                {
                    "approved": True,
                    "done": ["student_support"],
                    "request": {
                        "student_name": "Test",
                        "service": "other",
                        "reason": "Test",
                    },
                }
            )
        self.assertFalse(os.path.exists(self.requests_file))

    def test_app_catches_recursion_limit_and_sets_top_level_limit(self):
        with patch.object(
            app.graph,
            "invoke",
            side_effect=GraphRecursionError("test limit"),
        ) as invoke:
            reply = app.run_campus_buddy("Hi")

        self.assertIn("workflow step limit", reply)
        config = invoke.call_args.kwargs["config"]
        self.assertEqual(config["recursion_limit"], 15)
        self.assertNotIn("recursion_limit", config["configurable"])

    def test_uncertain_intent_uses_structured_judgement(self):
        self.fake_llm.intent = "faq"
        result = self.invoke("Could you tell me something useful?")
        self.assertEqual(result["intent"], "faq")
        self.assertTrue(any("Choose the best intent" in p for p in self.fake_llm.prompts))


if __name__ == "__main__":
    unittest.main()
