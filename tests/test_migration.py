from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from app.workflow import AccessDenied, Conflict, Workflow, _token_hash


class MigrationTests(unittest.TestCase):
    def test_unversioned_screening_recovers_encrypted_identity_mapping(self):
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite"
            key = b"x" * 32
            old = Workflow(path, key)
            token = old.provision(workspace="migration", actor="reviewer")
            case = old.create_case(token, company_id=old.create_company(token, "Migration company"), request="Review synthetic invoices", period="2026-12")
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
                db.execute("DROP TABLE intake_files")
                db.execute("DROP TABLE local_identity_maps")
                db.execute("DROP TABLE restoration_choices")
                db.execute("PRAGMA user_version = 0")
                original = db.execute("SELECT body FROM documents ORDER BY rowid").fetchall()
                before = db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            migrated = Workflow(path, key)
            migrated.prepare_privacy(token, case, expected_version=version)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM intake_files").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT body FROM documents ORDER BY rowid").fetchall(), original)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], before + 2)
                ciphertext = db.execute("SELECT body FROM local_identity_maps").fetchone()[0]
                self.assertNotIn(b"Synthetic Paper Supplier", ciphertext)

    def test_legacy_dossier_requires_explicit_assignment_and_never_grants_legacy_access(self):
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite"
            key = b"m" * 32
            original = Workflow(path, key)
            prior = original.provision(workspace="old", actor="synthetic")
            case = original.create_case(prior, company_id=original.create_company(prior, "Legacy company"), request="Review legacy accounting invoices", period="2026-12")
            invoice = original.upload_json(
                prior, case, expected_version=1, role="purchase", body=(fixtures / "purchase-invoice.json").read_bytes(),
            )
            legacy_tokens = ("legacy-client", "legacy-reviewer", "legacy-worker")
            with closing(sqlite3.connect(path)) as db, db:
                for table in ("dossiers", "company_access", "companies", "expert_sessions", "experts", "workspaces"):
                    db.execute(f"DROP TABLE {table}")
                encrypted = db.execute("SELECT body FROM documents").fetchone()[0]
                scope = db.execute("SELECT client_id FROM cases WHERE id = ?", (case,)).fetchone()[0]
                for token, role in zip(legacy_tokens, ("client", "reviewer", "worker"), strict=True):
                    db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (_token_hash(token), scope, role, role))
                db.execute("PRAGMA user_version = 2")
            migrated = Workflow(path, key)
            expert = migrated.provision(workspace="cabinet", actor="expert")
            colleague = migrated.provision(workspace="cabinet", actor="colleague")
            outsider = migrated.provision(workspace="elsewhere", actor="expert")
            company = migrated.create_company(expert, "Synthetic company")
            another_company = migrated.create_company(expert, "Another company")
            other_case = migrated.create_case(expert, company_id=another_company, request="Review other invoices", period="2026-12")
            with self.assertRaises(AccessDenied):
                migrated.snapshot(expert, case)
            for token in (colleague, outsider, prior, *legacy_tokens):
                with self.assertRaises(AccessDenied):
                    migrated.snapshot(token, other_case)
            with self.assertRaises(AccessDenied):
                migrated.adopt_legacy_dossier(workspace="cabinet", expert="colleague", company_id=company, case_id=case)
            migrated.adopt_legacy_dossier(workspace="cabinet", expert="expert", company_id=company, case_id=case)
            with self.assertRaises(Conflict):
                migrated.adopt_legacy_dossier(workspace="cabinet", expert="expert", company_id=another_company, case_id=case)
            self.assertEqual(migrated.snapshot(expert, case)["company_id"], company)
            self.assertEqual(migrated.inspect_invoice(expert, case, invoice)["invoice"]["reference"], "DEMO-PURCHASE-001")
            with self.assertRaises(AccessDenied):
                migrated.inspect_invoice(expert, other_case, invoice)
            for token in (colleague, outsider, *legacy_tokens):
                with self.assertRaises(AccessDenied):
                    migrated.download_workbook(token, case)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT body FROM documents").fetchone()[0], encrypted)
                self.assertEqual(db.execute("SELECT client_id FROM cases WHERE id = ?", (case,)).fetchone()[0], scope)
