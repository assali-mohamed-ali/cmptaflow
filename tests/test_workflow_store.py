from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from cryptography.exceptions import InvalidTag

from app.contracts import Direction
from app.ingestion import ingest_json
from app.workflow_store import AccessDenied, Conflict, State, WorkflowStore, extraction_manifest
from test_ingestion import FIXTURE


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "cases.sqlite"
        self.key = bytes(range(32))
        self.now = 1000
        self.store = WorkflowStore(self.path, self.key, clock=lambda: self.now)
        self.session = self.store.login(self.store.provision_operator("reviewer", ["client-a"]))
        self.other = self.store.login(self.store.provision_operator("other", ["client-b"]))
        self.credentials = (self.session.token, self.session.csrf)
        self.case = self.store.create_case(*self.credentials, "client-a", b"PRIVATE_CASE_REQUEST", case_id=str(uuid4()))

    def test_restart_and_idempotency(self):
        started = self.store.start_extraction(*self.credentials, self.case.id, 1, "extract")
        lease = self.store.lease_extraction(*self.credentials, self.case.id)
        waiting = self.store.record_extraction(*self.credentials, self.case.id, 2, "record", lease, b"PRIVATE_PARSED")
        reopened = WorkflowStore(self.path, self.key, clock=lambda: self.now)
        self.assertEqual(reopened.get_case(self.session.token, self.case.id), waiting)
        self.assertEqual(waiting.state, State.WAITING_FOR_VERIFICATION)
        self.assertEqual(reopened.start_extraction(*self.credentials, self.case.id, 1, "extract"), started)
        self.assertEqual(reopened.record_extraction(*self.credentials, self.case.id, 2, "record", lease, b"PRIVATE_PARSED"), waiting)
        with self.assertRaises(Conflict):
            reopened.record_extraction(*self.credentials, self.case.id, 2, "record", lease, b"changed")
        self.assertEqual(reopened.get_artifact(self.session.token, self.case.id, "extraction", "extraction", 3), b"PRIVATE_PARSED")
        self.assertNotIn(b"PRIVATE_", self.path.read_bytes())
        self.assertEqual(len(reopened.audit(self.session.token, self.case.id)), 4)

    def test_foreign_session_and_missing_csrf_are_rejected(self):
        with self.assertRaises(AccessDenied):
            self.store.get_case(self.other.token, self.case.id)
        with self.assertRaises(AccessDenied):
            self.store.get_artifact(self.other.token, self.case.id, "request", "request", 1)
        with self.assertRaises(AccessDenied):
            self.store.start_extraction(self.session.token, None, self.case.id, 1, "extract")
        self.now += 8 * 60 * 60
        with self.assertRaises(AccessDenied):
            self.store.get_case(self.session.token, self.case.id)

    def test_only_one_same_version_command_can_win(self):
        def command(key):
            try:
                return self.store.start_extraction(*self.credentials, self.case.id, 1, key)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(command, ("first", "second")))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(self.store.audit(self.session.token, self.case.id)), 2)

    def test_lease_expiration_fences_stale_workers(self):
        self.store.start_extraction(*self.credentials, self.case.id, 1, "extract")
        old = self.store.lease_extraction(*self.credentials, self.case.id, duration=1)
        with self.assertRaises(Conflict):
            self.store.lease_extraction(*self.credentials, self.case.id)
        self.now += 1
        new = self.store.lease_extraction(*self.credentials, self.case.id)
        with self.assertRaises(Conflict):
            self.store.record_extraction(*self.credentials, self.case.id, 2, "record", old, b"old")
        self.assertEqual(self.store.record_extraction(
            *self.credentials, self.case.id, 2, "record", new, b"new",
        ).state, State.WAITING_FOR_VERIFICATION)

    def test_audit_failure_rolls_back_state_and_command(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""CREATE TRIGGER break_audit BEFORE INSERT ON audit
                BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.start_extraction(*self.credentials, self.case.id, 1, "extract")
        self.assertEqual(self.store.get_case(self.session.token, self.case.id), self.case)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DROP TRIGGER break_audit")
        self.assertEqual(self.store.start_extraction(*self.credentials, self.case.id, 1, "extract").version, 2)

    def test_swapping_ciphertexts_between_cases_fails_authentication(self):
        second = self.store.create_case(*self.credentials, "client-a", b"second", case_id=str(uuid4()))
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                "UPDATE artifacts SET ciphertext = (SELECT ciphertext FROM artifacts WHERE case_id = ?) WHERE case_id = ?",
                (second.id, self.case.id),
            )
        with self.assertRaises(InvalidTag):
            self.store.get_artifact(self.session.token, self.case.id, "request", "request", 1)

    def test_verification_binds_complete_batch_to_stored_extraction(self):
        scope = dict(client_id="client-a", case_id=self.case.id)
        purchase = ingest_json(FIXTURE.read_bytes(), document_id="doc-1", **scope)
        sale = replace(purchase, id="sale", direction=Direction.SALE)
        batch = (purchase, sale)
        self.store.start_extraction(*self.credentials, self.case.id, 1, "extract")
        lease = self.store.lease_extraction(*self.credentials, self.case.id)
        waiting = self.store.record_extraction(
            *self.credentials, self.case.id, 2, "record", lease, extraction_manifest(batch),
        )
        for incomplete in ((purchase,), (replace(purchase, reference="changed"), sale)):
            with self.assertRaises(Conflict):
                self.store.approve_batch(*self.credentials, self.case.id, waiting.version, "approve", incomplete)
        reopened = WorkflowStore(self.path, self.key, clock=lambda: self.now)
        verified = reopened.approve_batch(*self.credentials, self.case.id, waiting.version, "approve", batch)
        self.assertEqual(verified.state, State.VERIFIED)
        self.assertEqual(reopened.approve_batch(
            *self.credentials, self.case.id, waiting.version, "approve", reversed(batch),
        ), verified)
        receipt = json.loads(reopened.get_artifact(
            self.session.token, self.case.id, "verification", "verification", verified.version,
        ))
        self.assertEqual(receipt["actor"], "reviewer")
        self.assertEqual(receipt["extraction_version"], waiting.version)
