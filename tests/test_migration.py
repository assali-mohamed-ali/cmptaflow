from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from app.workflow import Workflow


class MigrationTests(unittest.TestCase):
    def test_unversioned_screening_recovers_encrypted_identity_mapping(self):
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite"
            key = b"x" * 32
            old = Workflow(path, key)
            token = old.provision(client_id="migration", actor="reviewer", role="reviewer")
            case = old.create_case(token, request="Review synthetic invoices", period="2026-12")
            invoices = [old.upload_json(token, case, expected_version=version, role=role,
                                        body=(fixtures / f"{role}-invoice.json").read_bytes())
                        for version, role in enumerate(("purchase", "sale"), 1)]
            for invoice in invoices:
                review = old.inspect_invoice(token, case, invoice)
                version = old.approve_invoice(token, case, invoice, revision=review["invoice"]["revision"],
                                              expected_version=review["case_version"], digest=review["digest"])
            version = old.complete_verification(token, case, expected_version=version)
            version = old.screen_fraud(token, case, expected_version=version)
            version = old.complete_fraud_review(token, case, expected_version=version)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DROP TABLE local_identity_maps")
                db.execute("DROP TABLE restoration_choices")
                db.execute("PRAGMA user_version = 0")
                original = db.execute("SELECT body FROM documents ORDER BY rowid").fetchall()
                before = db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            migrated = Workflow(path, key)
            migrated.prepare_privacy(token, case, expected_version=version)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT body FROM documents ORDER BY rowid").fetchall(), original)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], before + 2)
                ciphertext = db.execute("SELECT body FROM local_identity_maps").fetchone()[0]
                self.assertNotIn(b"Synthetic Paper Supplier", ciphertext)
