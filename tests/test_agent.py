from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.agent import Agent, AgentUnavailable, Decision, assess_intake, choose_parser
from app.workflow import AccessDenied, Conflict, Workflow
from unittest.mock import patch
from pydantic import ValidationError


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class AgentTests(unittest.TestCase):
    def setUp(self):
        data = TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.path = Path(data.name) / "case.sqlite"
        self.key = b"M" * 32
        self.store = Workflow(self.path, self.key)
        self.reviewer = self.store.provision(client_id="demo", actor="reviewer", role="reviewer")
        self.foreign = self.store.provision(client_id="elsewhere", actor="reviewer", role="reviewer")
        self.client = self.store.provision(client_id="demo", actor="requester", role="client")
        self.case = self.store.create_case(self.client, request="Identify suspicious invoices for a workbook", period="2026-12")

    @staticmethod
    def select(context, allowed):
        action = "request_documents" if "request_documents" in allowed else allowed[0]
        return Decision(action=action, intent="fraud_review")

    def advance(self, agent):
        version = self.store.snapshot(self.reviewer, self.case)["version"]
        return agent.advance(self.reviewer, self.case, expected_version=version, provider="local")

    def test_restart_resumes_at_authorized_stage_without_duplicate_commands(self):
        agent = Agent(self.store, self.select)
        initial = self.advance(agent)
        self.assertEqual(initial["pending"], "missing_documents")
        self.assertEqual(self.advance(agent)["history"], initial["history"])
        reopened = Workflow(self.path, self.key)
        agent = Agent(reopened, self.select)
        self.assertEqual(agent.status(self.reviewer, self.case)["run_id"], initial["run_id"])
        ids = []
        for version, role in enumerate(("purchase", "sale"), 1):
            ids.append(self.store.upload_json(
                self.client, self.case, expected_version=version, body=(FIXTURES / f"{role}-invoice.json").read_bytes(),
                role=role,
            ))
        review = self.advance(agent)
        self.assertEqual(review["pending"], "invoice_verification")
        for invoice in ids:
            shown = self.store.inspect_invoice(self.reviewer, self.case, invoice)
            self.store.approve_invoice(self.reviewer, self.case, invoice, expected_version=shown["case_version"],
                                       revision=shown["invoice"]["revision"], digest=shown["digest"])
        privacy = self.advance(agent)
        self.assertEqual(privacy["pending"], "privacy_approval")
        self.assertEqual(privacy["stage"], "privacy_review")
        self.assertEqual(self.advance(agent)["history"], privacy["history"])
        events = [event["event"] for event in self.store.audit(self.reviewer, self.case)]
        self.assertEqual(events.count("fraud.screened"), 1)
        self.assertNotIn(b"Identify suspicious", self.path.with_name("case.sqlite.agent.sqlite").read_bytes())

    def test_cross_client_and_model_approval_bypass_are_rejected(self):
        def bad_selector(context, allowed):
            return Decision(action="approve_analysis", intent="accounting_report")

        agent = Agent(self.store, bad_selector)
        for token in (self.foreign, self.client):
            with self.assertRaises(AccessDenied):
                agent.advance(token, self.case, expected_version=1, provider="local")
        with self.assertRaises(Conflict):
            agent.advance(self.reviewer, self.case, expected_version=2, provider="local")
        self.assertEqual(self.advance(agent)["error"], "unavailable_action")
        self.assertEqual(self.store.snapshot(self.reviewer, self.case)["state"], "intake")

    def test_case_lock_and_parser_signature_check(self):
        agent = Agent(self.store, self.select)
        with agent._lock(self.case):
            with self.assertRaises(Conflict):
                self.advance(agent)
        with self.assertRaises(ValueError):
            choose_parser("json", "pdf")
        with self.assertRaises(AgentUnavailable):
            choose_parser("pdf", "pdf", selector=lambda context, allowed: Decision(
                action="parse_json", intent="invoice_review",
            ))

    def test_model_intake_can_classify_request_without_an_invoice_keyword(self):
        with patch("app.agent.choose_action", return_value=Decision(action="accept_invoice_work", intent="accounting_report")):
            intent = assess_intake("Prepare the December ledger summary", "2026-12")
        new_case = self.store.create_case(
            self.client, request="Prepare the December ledger summary", period="2026-12", assessed_intent=intent,
        )
        self.assertEqual(self.store.snapshot(self.reviewer, new_case)["assessed_intent"], "accounting_report")

    def test_tool_command_rejects_unknown_arguments_and_privileged_actions(self):
        agent = Agent(self.store, self.select)
        with self.assertRaises(ValidationError):
            agent._execute_case_tool(
                "screen_fraud", self.reviewer, self.case,
                command={"expected_version": 1, "reviewer": "spoofed"}, provider="local",
            )
        with self.assertRaises(AccessDenied):
            agent._execute_case_tool(
                "release_workbook", self.reviewer, self.case, command={"expected_version": 1}, provider="local",
            )
