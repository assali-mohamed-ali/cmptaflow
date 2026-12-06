"""Durable, client-scoped JSON intake and revision review."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import secrets
import sqlite3
from time import time
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import analysis_validation, document_adapters, document_formats, fraud, fraud_history, ingestion, local_agent, model_dispatch, privacy, reports, verification, reference_history
from app.contracts import AnalysisMode

_UNSET = object()
POST_VERIFICATION_STATES = (
    "verified", "fraud_review", "fraud_complete", "privacy_review", "privacy_approved",
    "analysis_review", "analysis_approved", "analysis_sending", "analysis_invalid",
    "analysis_uncertain", "analysis_validated", "report_review", "release_review", "released",
)

class AccessDenied(PermissionError):
    """A session is invalid or the requested resource is outside its scope."""


class Conflict(ValueError):
    """The current case or lease no longer matches the request."""


@dataclass(frozen=True, slots=True)
class Session:
    expert_id: str
    workspace_id: str
    actor: str
    role: str = "expert_comptable"


SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL,
    actor TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('client','reviewer','worker'))
);
CREATE TABLE IF NOT EXISTS cases(
    id TEXT PRIMARY KEY, client_id TEXT NOT NULL, period TEXT NOT NULL,
    request BLOB NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS cases_by_client ON cases(client_id, id);
CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS experts(
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    actor TEXT NOT NULL, UNIQUE(workspace_id, actor)
);
CREATE TABLE IF NOT EXISTS expert_sessions(
    token_hash TEXT PRIMARY KEY, expert_id TEXT NOT NULL REFERENCES experts(id)
);
CREATE TABLE IF NOT EXISTS companies(
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id), name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_access(
    expert_id TEXT NOT NULL REFERENCES experts(id), company_id TEXT NOT NULL REFERENCES companies(id),
    PRIMARY KEY(expert_id, company_id)
);
CREATE TABLE IF NOT EXISTS dossiers(
    case_id TEXT PRIMARY KEY REFERENCES cases(id), company_id TEXT NOT NULL REFERENCES companies(id)
);
CREATE TABLE IF NOT EXISTS case_intents(
    case_id TEXT PRIMARY KEY REFERENCES cases(id),
    intent TEXT NOT NULL CHECK (intent IN ('accounting_report','fraud_review','invoice_review'))
);
CREATE TABLE IF NOT EXISTS conversation(
    case_id TEXT NOT NULL REFERENCES cases(id), sequence INTEGER NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY(case_id, sequence)
);
CREATE TABLE IF NOT EXISTS documents(
    case_id TEXT NOT NULL REFERENCES cases(id), id TEXT NOT NULL,
    invoice_id TEXT NOT NULL, body BLOB NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(case_id, id), UNIQUE(case_id, invoice_id)
);
CREATE TABLE IF NOT EXISTS reference_histories(
    case_id TEXT PRIMARY KEY REFERENCES cases(id), body BLOB NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intake_files(
    case_id TEXT NOT NULL REFERENCES cases(id), id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','failed','extracted','excluded')),
    metadata BLOB NOT NULL, body BLOB, invoice_id TEXT,
    PRIMARY KEY(case_id,id)
);
CREATE TABLE IF NOT EXISTS document_details(
    case_id TEXT NOT NULL, document_id TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY(case_id, document_id),
    FOREIGN KEY(case_id, document_id) REFERENCES documents(case_id, id)
);
CREATE TABLE IF NOT EXISTS extractions(
    case_id TEXT NOT NULL, document_id TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY(case_id, document_id),
    FOREIGN KEY(case_id, document_id) REFERENCES documents(case_id, id)
);
CREATE TABLE IF NOT EXISTS corrections(
    case_id TEXT NOT NULL, invoice_id TEXT NOT NULL, revision INTEGER NOT NULL,
    body BLOB NOT NULL, PRIMARY KEY(case_id, invoice_id, revision),
    FOREIGN KEY(case_id, invoice_id) REFERENCES documents(case_id, invoice_id)
);
CREATE TABLE IF NOT EXISTS verifications(
    case_id TEXT NOT NULL, invoice_id TEXT NOT NULL, revision INTEGER NOT NULL,
    digest TEXT NOT NULL, actor TEXT NOT NULL, approved_at TEXT NOT NULL,
    PRIMARY KEY(case_id, invoice_id, revision),
    FOREIGN KEY(case_id, invoice_id) REFERENCES documents(case_id, invoice_id)
);
CREATE TABLE IF NOT EXISTS audit(
    sequence INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
    actor TEXT NOT NULL, event TEXT NOT NULL, version INTEGER NOT NULL,
    subject TEXT, digest TEXT, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_by_case ON audit(case_id, sequence);
CREATE TABLE IF NOT EXISTS leases(
    case_id TEXT PRIMARY KEY REFERENCES cases(id), session_hash TEXT NOT NULL,
    claim_hash TEXT NOT NULL, case_version INTEGER NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS screenings(
    case_id TEXT NOT NULL REFERENCES cases(id), version INTEGER NOT NULL,
    body BLOB NOT NULL, PRIMARY KEY(case_id, version)
);
CREATE TABLE IF NOT EXISTS dispositions(
    case_id TEXT NOT NULL, screening_version INTEGER NOT NULL, finding_id TEXT NOT NULL,
    body BLOB NOT NULL, PRIMARY KEY(case_id, screening_version, finding_id),
    FOREIGN KEY(case_id, screening_version) REFERENCES screenings(case_id, version)
);
CREATE TABLE IF NOT EXISTS privacy_drafts(
    case_id TEXT NOT NULL REFERENCES cases(id), version INTEGER NOT NULL,
    digest TEXT NOT NULL, body BLOB NOT NULL, identity_map BLOB NOT NULL,
    PRIMARY KEY(case_id, version)
);
CREATE TABLE IF NOT EXISTS local_identity_maps(
    case_id TEXT NOT NULL REFERENCES cases(id), version INTEGER NOT NULL,
    body BLOB NOT NULL, PRIMARY KEY(case_id, version)
);
CREATE TABLE IF NOT EXISTS restoration_choices(
    case_id TEXT NOT NULL, projection_version INTEGER NOT NULL, attempt INTEGER NOT NULL,
    fields TEXT NOT NULL, PRIMARY KEY(case_id, projection_version, attempt),
    FOREIGN KEY(case_id, projection_version, attempt) REFERENCES analysis_attempts(case_id, projection_version, attempt)
);
CREATE TABLE IF NOT EXISTS analysis_attempts(
    case_id TEXT NOT NULL, projection_version INTEGER NOT NULL, attempt INTEGER NOT NULL,
    mode TEXT NOT NULL, destination TEXT NOT NULL, model TEXT NOT NULL, timeout INTEGER NOT NULL,
    digest TEXT NOT NULL, request BLOB NOT NULL, approved_by TEXT, approved_at TEXT,
    restore_references INTEGER, deadline REAL, response BLOB, response_digest TEXT,
    PRIMARY KEY(case_id, projection_version, attempt),
    FOREIGN KEY(case_id, projection_version) REFERENCES privacy_drafts(case_id, version)
);
CREATE TABLE IF NOT EXISTS workbooks(
    case_id TEXT NOT NULL REFERENCES cases(id), version INTEGER NOT NULL,
    digest TEXT NOT NULL, body BLOB NOT NULL, analysis_digest TEXT NOT NULL,
    audit_cutoff INTEGER NOT NULL, report_approved_by TEXT, released_by TEXT,
    PRIMARY KEY(case_id, version)
);
"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(data):
    return sha256(data).hexdigest()


def _token_hash(token):
    if not isinstance(token, str) or not token.isascii() or not 1 <= len(token) <= 256:
        raise AccessDenied("Invalid session")
    return _digest(token.encode("ascii"))


class Workflow:
    def __init__(self, path, key):
        if len(key) != 32:
            raise ValueError("Expected a 256-bit storage key")
        self.path = path
        self.key = key
        self.cipher = AESGCM(key)
        with self._transaction(write=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 5:
                raise ValueError("This database requires a newer ComptaFlow version")
            for statement in SCHEMA.strip().split(";"):
                if statement.strip():
                    db.execute(statement)
            if version < 5:
                db.execute("PRAGMA user_version = 5")

    @contextmanager
    def _transaction(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def provision(self, *, workspace, actor):
        """Create a high-entropy session from the trusted local operator console."""
        for label in (workspace, actor):
            if not isinstance(label, str) or not label.strip() or len(label) > 128:
                raise ValueError("Workspace and expert labels must contain 1 to 128 characters")
        token = secrets.token_urlsafe(32)
        with self._transaction(write=True) as db:
            db.execute("INSERT OR IGNORE INTO workspaces VALUES (?)", (workspace,))
            db.execute("INSERT OR IGNORE INTO experts VALUES (?, ?, ?)", (str(uuid4()), workspace, actor))
            expert = db.execute("SELECT id FROM experts WHERE workspace_id = ? AND actor = ?", (workspace, actor)).fetchone()
            db.execute("INSERT INTO expert_sessions VALUES (?, ?)", (_token_hash(token), expert["id"]))
        return token

    def local_expert_session(self, *, workspace=None, actor=None):
        """Issue a session for a trusted local installation's explicitly selected or sole expert."""
        if (workspace is None) != (actor is None):
            raise ValueError("Specify both the local workspace and expert")
        token = secrets.token_urlsafe(32)
        with self._transaction(write=True) as db:
            if workspace is not None:
                experts = db.execute(
                    "SELECT id FROM experts WHERE workspace_id = ? AND actor = ?", (workspace, actor)
                ).fetchall()
                if len(experts) != 1:
                    raise AccessDenied("The configured local expert does not exist")
            else:
                experts = db.execute("SELECT id FROM experts LIMIT 2").fetchall()
            if len(experts) > 1:
                raise Conflict("Several experts exist. Configure the local expert explicitly or require a token.")
            if experts:
                expert_id = experts[0]["id"]
            else:
                workspace, actor = "local", "Expert-comptable"
                expert_id = str(uuid4())
                db.execute("INSERT OR IGNORE INTO workspaces VALUES (?)", (workspace,))
                db.execute("INSERT INTO experts VALUES (?, ?, ?)", (expert_id, workspace, actor))
            db.execute("INSERT INTO expert_sessions VALUES (?, ?)", (_token_hash(token), expert_id))
        return token

    @staticmethod
    def _session(db, token):
        row = db.execute(
            "SELECT e.* FROM experts e JOIN expert_sessions s ON s.expert_id = e.id WHERE s.token_hash = ?",
            (_token_hash(token),),
        ).fetchone()
        if row is None:
            raise AccessDenied("This session is not permitted to perform the action")
        return Session(row["id"], row["workspace_id"], row["actor"])

    @staticmethod
    def _company(db, session, company_id):
        row = db.execute(
            """SELECT c.* FROM companies c JOIN company_access a ON a.company_id = c.id
               WHERE c.id = ? AND c.workspace_id = ? AND a.expert_id = ?""",
            (company_id, session.workspace_id, session.expert_id),
        ).fetchone()
        if row is None:
            raise AccessDenied("Company is unavailable")
        return row

    def create_company(self, token, name):
        if not isinstance(name, str) or not name.strip() or len(name) > 128:
            raise ValueError("Enter a company name of at most 128 characters")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            return self._insert_company(db, session, name.strip())

    @staticmethod
    def _insert_company(db, session, name):
        company_id = str(uuid4())
        db.execute("INSERT INTO companies VALUES (?, ?, ?)", (company_id, session.workspace_id, name))
        db.execute("INSERT INTO company_access VALUES (?, ?)", (session.expert_id, company_id))
        return company_id

    def profile(self, token):
        with self._transaction() as db:
            session = self._session(db, token)
            return {"expert": session.actor, "workspace": session.workspace_id}

    def list_companies(self, token):
        with self._transaction() as db:
            session = self._session(db, token)
            return [dict(row) for row in db.execute(
                """SELECT c.id, c.name FROM companies c JOIN company_access a ON a.company_id = c.id
                   WHERE c.workspace_id = ? AND a.expert_id = ? ORDER BY c.name, c.id""",
                (session.workspace_id, session.expert_id),
            )]

    def adopt_legacy_dossier(self, *, workspace, expert, company_id, case_id):
        """Explicitly attach an unassigned legacy dossier from the trusted local console."""
        with self._transaction(write=True) as db:
            row = db.execute("SELECT id FROM experts WHERE workspace_id = ? AND actor = ?", (workspace, expert)).fetchone()
            if row is None:
                raise AccessDenied("Provision this expert before assigning a dossier")
            session = Session(row["id"], workspace, expert)
            self._company(db, session, company_id)
            case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
            if case is None or db.execute("SELECT 1 FROM dossiers WHERE case_id = ?", (case_id,)).fetchone():
                raise Conflict("Dossier is unavailable for legacy assignment")
            self._request(case)
            db.execute("INSERT INTO dossiers VALUES (?, ?)", (case_id, company_id))
            self._audit(db, case_id, session, case["version"], "dossier.legacy_assigned", company_id)

    @staticmethod
    def _case(db, session, case_id, expected_version=_UNSET, *, states=None):
        row = db.execute(
            """SELECT ledger.*, d.company_id, c.name AS company_name FROM cases ledger
               JOIN dossiers d ON d.case_id = ledger.id JOIN companies c ON c.id = d.company_id
               JOIN company_access a ON a.company_id = c.id
               WHERE ledger.id = ? AND c.workspace_id = ? AND a.expert_id = ?""",
            (case_id, session.workspace_id, session.expert_id),
        ).fetchone()
        if row is None:
            raise AccessDenied("Case is unavailable")
        if expected_version is not _UNSET and (
            type(expected_version) is not int or row["version"] != expected_version
        ):
            raise Conflict("Le dossier a changé. Rechargez avant de réessayer.")
        if states is not None and row["state"] not in states:
            raise Conflict("Le dossier n'est pas dans l'état requis.")
        return row

    def _seal(self, data, *scope):
        nonce = secrets.token_bytes(12)
        aad = json.dumps(scope, separators=(",", ":")).encode()
        return nonce + self.cipher.encrypt(nonce, data, aad)

    def _open(self, data, *scope):
        aad = json.dumps(scope, separators=(",", ":")).encode()
        return self.cipher.decrypt(data[:12], data[12:], aad)

    @staticmethod
    def _audit(db, case_id, session, version, event, subject=None, digest=None):
        db.execute(
            "INSERT INTO audit(case_id, actor, event, version, subject, digest, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (case_id, session.actor, event, version, subject, digest, _now()),
        )

    def _change(self, db, case, session, state, event, subject=None, digest=None):
        version = case["version"] + 1
        db.execute("UPDATE cases SET state = ?, version = ? WHERE id = ?", (state, version, case["id"]))
        db.execute("DELETE FROM leases WHERE case_id = ?", (case["id"],))
        self._audit(db, case["id"], session, version, event, subject, digest)
        return version

    def _request(self, case):
        return self._open(case["request"], case["client_id"], case["id"], "request").decode()

    def _source(self, case, document):
        return self._open(document["body"], case["client_id"], case["id"], "source", document["id"])

    def _extraction(self, db, case, document):
        row = db.execute(
            "SELECT body FROM extractions WHERE case_id = ? AND document_id = ?", (case["id"], document["id"]),
        ).fetchone()
        if row is None:
            return None
        return json.loads(self._open(row["body"], case["client_id"], case["id"], "extraction", document["id"]))

    def _invoice(self, db, case, document):
        scope = {"case_id": case["id"], "client_id": case["client_id"], "document_id": document["id"]}
        extracted = self._extraction(db, case, document)
        if extracted is None:
            invoice = ingestion.ingest_json(self._source(case, document), **scope)
        elif extracted.get("method") == "xml-profile":
            invoice = document_adapters.ingest_document(
                self._source(case, document), **scope, expected_role=extracted["role"],
            )
        else:
            invoice = document_formats.decode(extracted, **scope)
        invoice = replace(invoice, id=document["invoice_id"])
        revisions = db.execute(
            "SELECT * FROM corrections WHERE case_id = ? AND invoice_id = ? ORDER BY revision",
            (case["id"], invoice.id),
        )
        for row in revisions:
            saved = json.loads(self._open(
                row["body"], case["client_id"], case["id"], "correction", invoice.id, row["revision"],
            ))
            invoice = verification.correct(
                invoice, expected_revision=row["revision"] - 1, field=saved["field"],
                value=saved["revised"], actor=saved["actor"], reason=saved["explanation"],
            )
            correction = replace(invoice.corrections[-1], corrected_at=datetime.fromisoformat(saved["corrected_at"]))
            invoice = replace(invoice, corrections=(*invoice.corrections[:-1], correction))
        return invoice

    @staticmethod
    def _documents(db, case_id):
        return db.execute("SELECT * FROM documents WHERE case_id = ? ORDER BY rowid", (case_id,)).fetchall()

    @staticmethod
    def _document(db, case_id, invoice_id):
        row = db.execute(
            "SELECT * FROM documents WHERE case_id = ? AND invoice_id = ?", (case_id, invoice_id),
        ).fetchone()
        if row is None:
            raise AccessDenied("Invoice is unavailable")
        return row

    @staticmethod
    def _approvals(db, case):
        return tuple(verification.Verification(
            case["id"], case["client_id"], row["invoice_id"], row["revision"],
            row["digest"], row["actor"], datetime.fromisoformat(row["approved_at"]),
        ) for row in db.execute("SELECT * FROM verifications WHERE case_id = ?", (case["id"],)))

    def _verified_records(self, db, case):
        documents = self._documents(db, case["id"])
        invoices = [self._invoice(db, case, row) for row in documents]
        revisions = verification.require_verified(
            invoices, self._approvals(db, case), case_id=case["id"], client_id=case["client_id"],
            required_roles=ingestion.roles_for(self._intent(db, case)),
        )
        records = []
        for invoice, document in zip(invoices, documents):
            supplier = invoice.supplier
            identity = None
            if supplier is not None:
                fiscal = tuple(sorted(fraud._reference(item.value) for item in supplier.fiscal_ids))
                identity = json.dumps(fiscal) if any(fiscal) else fraud._reference(supplier.name or "") or None
            records.append(fraud.VerifiedInvoice(invoice, document["digest"], identity))
        return tuple(records), revisions

    def _screening(self, db, case):
        case_id = case["id"]
        row = db.execute(
            "SELECT * FROM screenings WHERE case_id = ? ORDER BY version DESC LIMIT 1", (case_id,),
        ).fetchone()
        version = row["version"]
        scope = (case["client_id"], case_id, "screening", version)
        report = json.loads(self._open(row["body"], *scope))
        findings = tuple(fraud.Finding(
            item["id"], fraud.Rule(item["rule"]), item["risk"],
            tuple(map(tuple, item["invoices"])), tuple(item["evidence_ids"]),
            item["observed"], item["expected"], item["blocks_posting"],
        ) for item in report["findings"])
        dispositions = []
        for item in db.execute(
            "SELECT * FROM dispositions WHERE case_id = ? AND screening_version = ?", (case_id, version),
        ):
            decision = json.loads(self._open(item["body"], *scope, item["finding_id"]))
            dispositions.append(fraud.Disposition(
                item["finding_id"], fraud.Decision(decision["decision"]), decision["reviewer"], decision["reason"],
            ))
        return findings, tuple(dispositions), report["insufficient_history"], version

    def create_case(self, token, *, request, period, company_id, assessed_intent=None):
        if not isinstance(period, str):
            raise ValueError("Choose a period in YYYY-MM format")
        case_id = str(uuid4())
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            self._company(db, session, company_id)
            ingestion.plan_intake(request, period, (), client_id=company_id, case_id=case_id,
                                  assessed=assessed_intent is not None, intent=assessed_intent)
            encrypted = self._seal(request.encode(), company_id, case_id, "request")
            db.execute(
                "INSERT INTO cases VALUES (?, ?, ?, ?, 'intake', 1)",
                (case_id, company_id, period, encrypted),
            )
            db.execute("INSERT INTO dossiers VALUES (?, ?)", (case_id, company_id))
            if assessed_intent is not None:
                db.execute("INSERT INTO case_intents VALUES (?, ?)", (case_id, assessed_intent))
            self._audit(db, case_id, session, 1, "case.created")
        return case_id

    def list_cases(self, token):
        with self._transaction() as db:
            session = self._session(db, token)
            rows = db.execute(
                """SELECT ledger.*, c.id AS company_id, c.name AS company_name,
                          (SELECT COUNT(*) FROM documents WHERE case_id=ledger.id) AS document_count,
                          (SELECT COUNT(*) FROM verifications v WHERE v.case_id=ledger.id AND v.revision=
                              COALESCE((SELECT MAX(revision) FROM corrections x
                                        WHERE x.case_id=v.case_id AND x.invoice_id=v.invoice_id), 1)) AS verified_count,
                          (SELECT at FROM audit WHERE case_id=ledger.id ORDER BY sequence DESC LIMIT 1) AS last_activity,
                          (SELECT MAX(version) FROM screenings WHERE case_id=ledger.id) AS screening_version
                   FROM cases ledger JOIN dossiers d ON d.case_id=ledger.id
                   JOIN companies c ON c.id=d.company_id JOIN company_access a ON a.company_id=c.id
                   WHERE a.expert_id=? AND c.workspace_id=? ORDER BY last_activity DESC, ledger.id""",
                (session.expert_id, session.workspace_id),
            ).fetchall()
            results = []
            for row in rows:
                current = {key: row[key] for key in ("id", "period", "state", "version", "company_id", "company_name",
                                                     "document_count", "verified_count", "last_activity")}
                current["mission"] = self._request(row)
                current["findings"] = None
                current["unresolved_findings"] = None
                if row["screening_version"] is not None and row["state"] not in ("review", "verified"):
                    findings, dispositions, _, _ = self._screening(db, row)
                    current["findings"] = len(findings)
                    current["unresolved_findings"] = len(findings) - len(dispositions)
                results.append(current)
            return results

    def _append_turn(self, db, case, speaker, message):
        seq = db.execute("SELECT COALESCE(MAX(sequence), 0)+1 FROM conversation WHERE case_id=?",
                         (case["id"],)).fetchone()[0]
        body = self._seal(json.dumps([speaker, message]).encode(), case["client_id"], case["id"], "turn", str(seq))
        db.execute("INSERT INTO conversation VALUES (?, ?, ?)", (case["id"], seq, body))

    def ask(self, token, case_id, question, expected_version):
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 512:
            raise ValueError("Saisissez une question de 1 à 512 caractères.")
        snapshot = self.snapshot(token, case_id)
        if snapshot["version"] != expected_version:
            raise Conflict("Actualisez le dossier.")
        from app.agent import choose_action
        choice = choose_action({
            "task": "Route this read-only follow-up: pending invoices, fraud findings, balance sheet prerequisites, "
                    "or unsupported. Never execute or approve an operation.",
            "question": question,
        }, ("pending_invoices", "fraud_findings", "balance_requirements", "unsupported")).action
        if choice == "pending_invoices":
            invoices = snapshot["invoices"]
            remaining = [row for row in invoices if not row["verified"]]
            answer = f"{len(invoices)} facture(s) dans le dossier. {len(remaining)} à vérifier."
            if remaining:
                answer += " Prochaine pièce : " + (remaining[0]["reference"] or remaining[0]["filename"] or "Sans référence")
        elif choice == "fraud_findings":
            if snapshot["state"] in ("intake", "review", "verified"):
                answer = "Le contrôle des anomalies reste à exécuter après la vérification des factures."
            else:
                report = self.fraud_report(token, case_id)
                answer = (f"{len(report['findings'])} signalement(s), {len(report['dispositions'])} décision(s) enregistrée(s). "
                          "Le détail des preuves est disponible dans le contrôle de fraude.")
        elif choice == "balance_requirements":
            answer = ("Les factures documentent les achats et les ventes. Un bilan complet nécessite les soldes "
                      "d’ouverture et les autres écritures, notamment de banque, de capitaux et d’immobilisations.")
        else:
            answer = "Je peux indiquer les factures restant à vérifier et les informations nécessaires au bilan."
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version)
            if snapshot["version"] != case["version"]:
                raise Conflict("Actualisez le dossier.")
            if not db.execute("SELECT 1 FROM conversation WHERE case_id=? LIMIT 1", (case_id,)).fetchone():
                self._append_turn(db, case, "mission", self._request(case))
            self._append_turn(db, case, "expert", question)
            self._append_turn(db, case, "assistant", answer)
        return {"answer": answer}

    def clarify(self, token, case_id, *, expected_version, request, intent):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake", "review"))
            ingestion.plan_intake(request, case["period"], (), client_id=case["client_id"], case_id=case_id,
                                  assessed=True, intent=intent)
            if not db.execute("SELECT 1 FROM conversation WHERE case_id=? LIMIT 1", (case_id,)).fetchone():
                self._append_turn(db, case, "mission", self._request(case))
            self._append_turn(db, case, "clarification", request)
            encrypted = self._seal(request.encode(), case["client_id"], case_id, "request")
            db.execute("UPDATE cases SET request=? WHERE id=?", (encrypted, case_id))
            db.execute(
                "INSERT INTO case_intents VALUES (?, ?) ON CONFLICT(case_id) DO UPDATE SET intent=excluded.intent",
                (case_id, intent),
            )
            return self._change(db, case, session, case["state"], "case.instruction_clarified")

    def _document_details(self, db, case, row):
        details = db.execute("SELECT body FROM document_details WHERE case_id=? AND document_id=?",
                             (case["id"], row["id"])).fetchone()
        if details is None:
            return {"filename": None, "format": None, "bytes": None}
        return json.loads(self._open(details["body"], case["client_id"], case["id"], "file-details", row["id"]))

    @staticmethod
    def _intent(db, case):
        row = db.execute("SELECT intent FROM case_intents WHERE case_id = ?", (case["id"],)).fetchone()
        return row["intent"] if row else "accounting_report"

    def snapshot(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            case_request = self._request(case)
            documents = self._documents(db, case_id)
            invoices = [self._invoice(db, case, row) for row in documents]
            intent = self._intent(db, case)
            plan = local_agent.plan(
                case_request, case["period"], invoices, client_id=case["client_id"], case_id=case_id,
                assessed=True, intent=intent,
            )
            approvals = {(a.invoice_id, a.revision): a.invoice_digest for a in self._approvals(db, case)}
            summary = []
            for invoice, document in zip(invoices, documents, strict=True):
                digest = verification.invoice_digest(invoice)
                summary.append({
                    "id": invoice.id, "direction": invoice.direction, "revision": invoice.revision,
                    "reference": invoice.reference, "digest": digest,
                    "description": " ; ".join(line.description for line in invoice.lines if line.description)[:240] or None,
                    "supplier": invoice.supplier.name if invoice.supplier else None,
                    "customer": invoice.customer.name if invoice.customer else None, "issued_on": invoice.issued_on,
                    "totals": asdict(invoice.declared), "currency": invoice.currency,
                    **self._document_details(db, case, document),
                    "verified": approvals.get((invoice.id, invoice.revision)) == digest,
                    "uncertain_fields": sum(e.status.value in ("missing", "uncertain") for e in invoice.evidence),
                    "posting_inputs_complete": fraud.posting_inputs_complete(invoice),
                })
            reference, _, reference_digest = self._reference_history(db,case)
            return {
                "reference_history": {"count":len(reference),"digest":reference_digest} if reference_digest else None,
                "conversation": [json.loads(self._open(turn["body"], case["client_id"], case_id, "turn", str(turn["sequence"])))
                                 for turn in db.execute("SELECT sequence,body FROM conversation WHERE case_id=? ORDER BY sequence",
                                                        (case_id,))],
                "id": case_id, "request": case_request, "period": case["period"], "role": session.role,
                "company_id": case["company_id"], "company_name": case["company_name"],
                "version": case["version"], "state": case["state"],
                "missing_roles": plan.intake.missing_roles, "invoices": summary,
                "plan": asdict(plan), "assessed_intent": intent,
                "intake_files": self._intake_summary(db, case),
            }

    def extraction_dataset(self, token, case_id):
        """One versioned logical JSON artifact, projected from authenticated local records."""
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            approvals = {(a.invoice_id, a.revision): a.invoice_digest for a in self._approvals(db, case)}
            rows = []
            for document in self._documents(db, case_id):
                invoice = self._invoice(db, case, document)
                digest = verification.invoice_digest(invoice)
                rows.append({
                    "id": invoice.id, "document_id": document["id"], "source_digest": document["digest"],
                    "revision_digest": digest,
                    "description": " ; ".join(line.description for line in invoice.lines if line.description)[:240] or None,
                    **self._document_details(db, case, document),
                    "verified": approvals.get((invoice.id, invoice.revision)) == digest,
                    "invoice": asdict(invoice),
                })
            payload = {"case_id": case_id, "version": case["version"], "period": case["period"], "invoices": rows,
                       "intake_files": self._intake_summary(db, case)}
            body = json.dumps(payload, default=verification._encode, sort_keys=True, ensure_ascii=False).encode()
            return {"name": "extracted_invoices.json", "digest": _digest(body), "data": payload}

    def suggest_correction(self, token, case_id, invoice_id, *, field):
        if not isinstance(field, str):
            raise ValueError("Choose an invoice field")
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("review",))
            document = self._document(db, case_id, invoice_id)
            invoice = self._invoice(db, case, document)
            extracted = self._extraction(db, case, document)
        if extracted is None or not isinstance(extracted["source"], dict):
            raise ValueError("Model assistance requires a positional document source")
        result = local_agent.propose(invoice, extracted["source"], field)
        return {"candidate": asdict(result) if result else None, "revision": invoice.revision}

    def upload_json(self, token, case_id, *, expected_version, body, role):
        return self.upload_document(token, case_id, expected_version=expected_version, body=body, role=role, kind="json")

    def _intake_metadata(self, case, row):
        return json.loads(self._open(row["metadata"], case["client_id"], case["id"], "intake-meta", row["id"]))

    def _intake_summary(self, db, case):
        return [{"id": row["id"], "status": row["status"], "invoice_id": row["invoice_id"],
                 "has_source": row["body"] is not None, **self._intake_metadata(case, row)}
                for row in db.execute("SELECT * FROM intake_files WHERE case_id=? ORDER BY rowid", (case["id"],))]

    def _intake_row(self, db, case, file_id):
        row = db.execute("SELECT * FROM intake_files WHERE case_id=? AND id=?", (case["id"], file_id)).fetchone()
        if row is None:
            raise AccessDenied("Fichier indisponible")
        return row

    def _save_intake_metadata(self, db, case, file_id, metadata, status):
        sealed = self._seal(json.dumps(metadata, ensure_ascii=False).encode(),
                            case["client_id"], case["id"], "intake-meta", file_id)
        db.execute("UPDATE intake_files SET metadata=?,status=? WHERE case_id=? AND id=?",
                   (sealed, status, case["id"], file_id))

    def register_intake(self, token, case_id, *, expected_version, files):
        if not isinstance(files, list) or not 1 <= len(files) <= 500:
            raise ValueError("Inscrivez entre 1 et 500 fichiers")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake", "review"))
            ids = []
            for file in files:
                if type(file) is not dict or set(file) != {"filename","role","bytes"}:
                    raise ValueError("Métadonnées de fichier invalides")
                name, role, size = file["filename"], file["role"], file["bytes"]
                if not isinstance(name, str) or not name.strip() or len(name)>255 or any(not c.isprintable() for c in name):
                    raise ValueError("Nom de fichier invalide")
                if role not in ingestion.REQUIRED or type(size) is not int or size < 0:
                    raise ValueError("Type ou taille de fichier invalide")
                file_id = str(uuid4())
                reason = "Le fichier est vide." if size == 0 else "Le fichier dépasse la limite de 5 Mio." if size > document_formats.MAX_DOCUMENT_BYTES else None
                metadata = {"filename": name, "role": role, "bytes": size, "reason": reason,
                            "format": None, "decision_reason": None}
                sealed = self._seal(json.dumps(metadata).encode(), case["client_id"], case_id, "intake-meta", file_id)
                db.execute("INSERT INTO intake_files VALUES (?,?,?,?,?,?)",
                           (case_id,file_id,"failed" if reason else "pending",sealed,None,None))
                ids.append(file_id)
            version = self._change(db, case, session, case["state"], "intake.registered")
            return {"ids": ids, "version": version}

    def prepare_intake_source(self, token, case_id, file_id, *, expected_version, body=None, filename=None):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake","review"))
            row = self._intake_row(db, case, file_id)
            if row["status"] not in ("pending","failed"):
                raise Conflict("Ce fichier est déjà résolu")
            meta = self._intake_metadata(case,row)
            if body is None:
                if row["body"] is None:
                    raise ValueError("La pièce originale doit être fournie à nouveau")
                body = self._open(row["body"],case["client_id"],case_id,"intake-source",file_id)
            else:
                if not 0 < len(body) <= document_formats.MAX_DOCUMENT_BYTES:
                    raise ValueError("La pièce dépasse la taille autorisée ou est vide")
                if filename is not None:
                    if not isinstance(filename,str) or not filename.strip() or len(filename)>255 or any(not c.isprintable() for c in filename):
                        raise ValueError("Nom de fichier invalide")
                    meta["filename"] = filename
                meta["bytes"] = len(body)
                db.execute("UPDATE intake_files SET body=? WHERE case_id=? AND id=?",
                           (self._seal(body,case["client_id"],case_id,"intake-source",file_id),case_id,file_id))
            meta["reason"] = None
            meta["format"] = None
            self._save_intake_metadata(db,case,file_id,meta,"pending")
            version = self._change(db,case,session,case["state"],"intake.started",file_id,_digest(body))
            return body, meta, version

    def fail_intake(self, token, case_id, file_id, *, expected_version, reason, detected=None):
        with self._transaction(write=True) as db:
            session = self._session(db,token)
            case = self._case(db,session,case_id,expected_version,states=("intake","review"))
            row = self._intake_row(db,case,file_id)
            if row["status"] != "pending":
                raise Conflict("Ce fichier n'est plus en cours de traitement")
            meta = self._intake_metadata(case,row)
            meta.update(reason=str(reason)[:512],format=detected)
            self._save_intake_metadata(db,case,file_id,meta,"failed")
            return self._change(db,case,session,case["state"],"intake.failed",file_id)

    def exclude_intake(self, token, case_id, file_id, *, expected_version, reason=None):
        if reason is not None and (not isinstance(reason,str) or len(reason)>512):
            raise ValueError("Motif d'exclusion invalide")
        with self._transaction(write=True) as db:
            session = self._session(db,token)
            case = self._case(db,session,case_id,expected_version,states=("intake","review"))
            row = self._intake_row(db,case,file_id)
            if row["status"] not in ("pending","failed"):
                raise Conflict("Ce fichier est déjà résolu")
            meta = self._intake_metadata(case,row)
            meta["decision_reason"] = (reason or "").strip() or None
            self._save_intake_metadata(db,case,file_id,meta,"excluded")
            return self._change(db,case,session,case["state"],"intake.excluded",file_id)

    def intake_source(self, token, case_id, file_id):
        with self._transaction() as db:
            session = self._session(db,token)
            case = self._case(db,session,case_id)
            row = self._intake_row(db,case,file_id)
            if row["body"] is None:
                raise ValueError("La pièce originale n'a pas été conservée")
            return self._open(row["body"],case["client_id"],case_id,"intake-source",file_id)

    def manual_intake_info(self, token, case_id, file_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("intake", "review"))
            row = self._intake_row(db, case, file_id)
            if row["status"] not in ("pending", "failed") or row["body"] is None:
                raise Conflict("La pièce n’est pas disponible pour la saisie manuelle")
            body = self._open(row["body"], case["client_id"], case_id, "intake-source", file_id)
            detected = document_adapters._format(body)
            if detected in ("png", "jpeg"):
                document_formats.preview_page(body, "image", 1)
                pages = 1
            elif detected == "pdf":
                with document_formats._open_pdf(body) as pdf:
                    pages = len(pdf)
            else:
                raise ValueError("La saisie manuelle est disponible pour les images et PDF lisibles.")
            return {"source_digest": _digest(body), "pages": pages, "version": case["version"]}

    def manual_intake_page(self, token, case_id, file_id, page):
        body = self.intake_source(token, case_id, file_id)
        detected = document_adapters._format(body)
        kind = "image" if detected in ("png", "jpeg") else detected
        return document_formats.preview_page(body, kind, page)

    def manual_intake(self, token, case_id, file_id, *, expected_version, source_digest, data):
        """Store expert-entered data against the unchanged original; HV1 remains required."""
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake", "review"))
            row = self._intake_row(db, case, file_id)
            if row["status"] not in ("pending", "failed") or row["body"] is None:
                raise Conflict("La pièce n’est plus disponible pour la saisie manuelle")
            body = self._open(row["body"], case["client_id"], case_id, "intake-source", file_id)
            digest = _digest(body)
            if source_digest != digest:
                raise Conflict("La pièce originale a changé")
            if db.execute("SELECT 1 FROM documents WHERE case_id=? AND digest=?", (case_id,digest)).fetchone():
                raise Conflict("Cette pièce est déjà importée. Excluez le doublon.")
            detected = document_adapters._format(body)
            if detected in ("png", "jpeg"):
                kind = "image"
                document_formats.preview_page(body, kind, 1)
                pages = 1
            elif detected == "pdf":
                kind = "pdf"
                with document_formats._open_pdf(body) as pdf:
                    pages = len(pdf)
            else:
                raise ValueError("La saisie manuelle nécessite une image ou un PDF lisible.")
            meta = self._intake_metadata(case,row)
            document_id = str(uuid4())
            extraction = {"method":"manual", "kind":kind, "pages":pages, "data":data,
                          "anchors":{}, "source":{"rows":[], "method":"manual"}}
            invoice = document_formats.decode(extraction, case_id=case_id, client_id=case["client_id"],
                                               document_id=document_id, expected_role=meta["role"])
            if (not invoice.reference or invoice.issued_on is None or invoice.currency != "TND"
                    or not invoice.supplier or not invoice.supplier.name or not invoice.customer or not invoice.customer.name
                    or not fraud.posting_inputs_complete(invoice)
                    or any(value is None for value in (invoice.declared.net,invoice.declared.vat,invoice.declared.gross))):
                raise ValueError("Renseignez les références, les parties, les lignes et les totaux lisibles de la facture.")
            db.execute("INSERT INTO documents VALUES (?,?,?,?,?)",
                       (case_id,document_id,invoice.id,self._seal(body,case["client_id"],case_id,"source",document_id),digest))
            details=json.dumps({"filename":meta["filename"],"format":detected,"bytes":len(body),"manual":True}).encode()
            db.execute("INSERT INTO document_details VALUES (?,?,?)",
                       (case_id,document_id,self._seal(details,case["client_id"],case_id,"file-details",document_id)))
            db.execute("INSERT INTO extractions VALUES (?,?,?)",
                       (case_id,document_id,self._seal(json.dumps(extraction).encode(),case["client_id"],case_id,"extraction",document_id)))
            meta.update(format=detected, manual=True, extraction_failure=meta.get("reason"), reason=None)
            self._save_intake_metadata(db,case,file_id,meta,"extracted")
            db.execute("UPDATE intake_files SET invoice_id=?,body=NULL WHERE case_id=? AND id=?",(invoice.id,case_id,file_id))
            version=self._change(db,case,session,"review","intake.manual_entered",document_id,digest)
            self._audit(db,case_id,session,version,"intake.manual_data",invoice.id,verification.invoice_digest(invoice))
            return {"id":invoice.id,"version":version}

    @staticmethod
    def _require_resolved_intake(db, case_id):
        if db.execute("SELECT 1 FROM intake_files WHERE case_id=? AND status IN ('pending','failed') LIMIT 1",(case_id,)).fetchone():
            raise Conflict("Résolvez les fichiers non extraits avant de vérifier les factures.")

    def upload_document(self, token, case_id, *, expected_version, body, role, kind, filename=None, intake_id=None):
        if filename is not None:
            filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
            if not filename.strip() or len(filename) > 255 or any(not char.isprintable() for char in filename):
                raise ValueError("Invalid document filename")
        if role not in ingestion.REQUIRED:
            raise ValueError("Choose a purchase or sale role")
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake", "review"))
        document_id = str(uuid4())
        scope = {"case_id": case_id, "client_id": case["client_id"], "document_id": document_id, "expected_role": role}
        invoice, extraction = document_formats.ingest_document(body, kind, **scope)
        digest = _digest(body)
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("intake", "review"))
            if intake_id is not None:
                tracked = self._intake_row(db, case, intake_id)
                if tracked["status"] != "pending" or tracked["body"] is None:
                    raise Conflict("Le fichier n’est pas en cours d’extraction")
                meta = self._intake_metadata(case, tracked)
                original = self._open(tracked["body"],case["client_id"],case_id,"intake-source",intake_id)
                if original != body or meta["role"] != role or meta["filename"] != filename:
                    raise Conflict("La pièce enregistrée a changé")
            existing = db.execute(
                "SELECT invoice_id FROM documents WHERE case_id = ? AND digest = ?", (case_id, digest),
            ).fetchone()
            if existing is not None:
                raise Conflict("This document is already attached to the case")
            encrypted = self._seal(body, case["client_id"], case_id, "source", document_id)
            db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)", (case_id, document_id, invoice.id, encrypted, digest))
            details = json.dumps({"filename": filename, "format": document_adapters._format(body), "bytes": len(body)}).encode()
            sealed_details = self._seal(details, case["client_id"], case_id, "file-details", document_id)
            db.execute("INSERT INTO document_details VALUES (?, ?, ?)", (case_id, document_id, sealed_details))
            if extraction is not None:
                mapped = self._seal(json.dumps(extraction).encode(), case["client_id"], case_id, "extraction", document_id)
                db.execute("INSERT INTO extractions VALUES (?, ?, ?)", (case_id, document_id, mapped))
            if intake_id is not None:
                meta.update(reason=None, format=document_adapters._format(body))
                self._save_intake_metadata(db,case,intake_id,meta,"extracted")
                db.execute("UPDATE intake_files SET invoice_id=?,body=NULL WHERE case_id=? AND id=?", (invoice.id,case_id,intake_id))
            version = self._change(db, case, session, "review", "document.uploaded", document_id, digest)
            for operation in (extraction or {}).get("tool_trace", ()):
                self._audit(db, case_id, session, version, "agent." + operation["status"],
                            f"{document_id}/{version}/{operation['tool']}")
            if extraction and isinstance(extraction.get("source"), dict):
                methods = {row.get("method") for row in extraction["source"].get("rows", ())}
                for method, tool in (("ocr", "tesseract_ocr"), ("pdf", "pdf_text")):
                    if method in methods:
                        self._audit(db, case_id, session, version, "agent.completed",
                                    f"{document_id}/{version}/{tool}")
            self._audit(db, case_id, session, version, "agent.completed",
                        f"{document_id}/{version}/normalize_invoice")
            return invoice.id

    def inspect_invoice(self, token, case_id, invoice_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            document = self._document(db, case_id, invoice_id)
            invoice = self._invoice(db, case, document)
            extracted = self._extraction(db, case, document)
            body = self._source(case, document)
            source = json.loads(body) if extracted is None else extracted["source"]
            # Visual pages belong to the original document, not to OCR or table-row metadata.
            kind = document_adapters._format(body)
            pages = 0
            if kind in ("png", "jpeg"):
                pages = 1
            elif kind == "pdf":
                pages = (extracted or {}).get("pages") or max(
                    (item.source.page or 0 for item in invoice.evidence), default=1,
                ) or 1
            elif kind in ("xml", "json"):
                # Structured sources have no visual page; expose their readable
                # original content so the expert can compare it with extraction.
                content = body.decode("utf-8", errors="replace")[:65536]
                source = {**source, "content": content} if isinstance(source, dict) else {"content": content}
            return {
                "source": source, "pages": pages, "document_id": document["id"], "source_digest": document["digest"],
                "invoice": asdict(invoice), "digest": verification.invoice_digest(invoice),
                "case_version": case["version"],
            }

    def invoice_page(self, token, case_id, invoice_id, page, binding=None):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            document = self._document(db, case_id, invoice_id)
            if binding is not None:
                invoice = self._invoice(db, case, document)
                if binding != (document["id"], document["digest"], verification.invoice_digest(invoice)):
                    raise Conflict("La pièce ou sa révision a changé.")
            body = self._source(case, document)
        # Detect the stored original's format. Older French OCR/PDF snapshots
        # may lack "kind"; no re-import or alteration of evidence is necessary.
        detected = document_adapters._format(body)
        kind = "image" if detected in ("png", "jpeg") else detected
        return document_formats.preview_page(body, kind, page)

    def correct_invoice(self, token, case_id, invoice_id, *, expected_version, revision, field, value, reason):
        if type(revision) is not int or not isinstance(field, str):
            raise ValueError("A current revision and correction field are required")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            states = (
                "review", *(state for state in POST_VERIFICATION_STATES if state not in ("analysis_sending", "released")),
            )
            case = self._case(db, session, case_id, expected_version, states=states)
            invoice = self._invoice(db, case, self._document(db, case_id, invoice_id))
            revised = verification.correct(
                invoice, expected_revision=revision, field=field, value=value, actor=session.actor, reason=reason,
            )
            correction = asdict(revised.corrections[-1])
            correction["corrected_at"] = correction["corrected_at"].isoformat()
            encrypted = self._seal(
                json.dumps(correction).encode(), case["client_id"], case_id, "correction", invoice_id, revised.revision,
            )
            db.execute("INSERT INTO corrections VALUES (?, ?, ?, ?)", (case_id, invoice_id, revised.revision, encrypted))
            self._change(db, case, session, "review", "invoice.corrected", invoice_id, verification.invoice_digest(revised))
            return revised.revision

    def approve_invoice(self, token, case_id, invoice_id, *, expected_version, revision, digest):
        if type(revision) is not int or not isinstance(digest, str):
            raise ValueError("A current revision and its digest are required")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("review",))
            self._require_resolved_intake(db, case_id)
            invoice = self._invoice(db, case, self._document(db, case_id, invoice_id))
            approval = verification.approve(invoice, expected_revision=revision, expected_digest=digest, reviewer=session.actor)
            inserted = db.execute(
                "INSERT OR IGNORE INTO verifications VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, invoice_id, approval.revision, approval.invoice_digest, approval.reviewer, approval.approved_at.isoformat()),
            )
            if not inserted.rowcount:
                raise Conflict("This revision has already been approved")
            return self._change(db, case, session, "review", "invoice.approved", invoice_id, digest)

    def complete_verification(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("review",))
            self._require_resolved_intake(db, case_id)
            invoices = [self._invoice(db, case, row) for row in self._documents(db, case_id)]
            verification.require_verified(
                invoices, self._approvals(db, case), case_id=case_id, client_id=case["client_id"],
                required_roles=ingestion.roles_for(self._intent(db, case)),
            )
            return self._change(db, case, session, "verified", "case.verified")

    def import_reference_history(self, token, case_id, *, expected_version, body):
        with self._transaction(write=True) as db:
            session=self._session(db,token)
            case=self._case(db,session,case_id,expected_version,states=("intake","review"))
            records,_=reference_history.load(body,case_id=case_id,client_id=case["client_id"])
            digest=_digest(body)
            sealed=self._seal(body,case["client_id"],case_id,"reference-history")
            db.execute("INSERT OR REPLACE INTO reference_histories VALUES (?,?,?)",(case_id,sealed,digest))
            version=self._change(db,case,session,case["state"],"history.imported",str(len(records)),digest)
            return {"version":version,"count":len(records)}

    def _reference_history(self, db, case):
        row=db.execute("SELECT body,digest FROM reference_histories WHERE case_id=?",(case["id"],)).fetchone()
        if row is None:
            return (),{},None
        body=self._open(row["body"],case["client_id"],case["id"],"reference-history")
        if _digest(body)!=row["digest"]:
            raise Conflict("Reference history digest mismatch")
        records,policy=reference_history.load(body,case_id=case["id"],client_id=case["client_id"])
        return records,policy,row["digest"]

    def screen_fraud(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("verified",))
            if self._intent(db, case) == "invoice_review":
                raise Conflict("The invoice verification task is already complete")
            current, _ = self._verified_records(db, case)
            map_version = case["version"] + 1
            mapping = privacy.local_identity_map(
                (record.invoice for record in current), key=self.key,
                case_id=case_id, client_id=case["client_id"], revision=map_version,
            )
            db.execute("INSERT INTO local_identity_maps VALUES (?, ?, ?)", (case_id, map_version, mapping))
            self._audit(db, case_id, session, map_version, "privacy.tokenized", digest=_digest(mapping))
            reference, policy, reference_digest = self._reference_history(db,case)
            history = list(reference)
            markers = ",".join("?" for _ in POST_VERIFICATION_STATES)
            for prior in db.execute(
                f"""SELECT ledger.* FROM cases ledger JOIN dossiers d ON d.case_id=ledger.id
                    WHERE d.company_id=? AND ledger.id<>? AND ledger.state IN ({markers}) ORDER BY ledger.rowid""",
                (case["company_id"], case_id, *POST_VERIFICATION_STATES),
            ):
                records, _ = self._verified_records(db, prior)
                history.extend(replace(record, invoice=replace(record.invoice, client_id=case["client_id"])) for record in records)
            scope = {"client_id": case["client_id"], "case_id": case_id}
            history_result = fraud_history.screen_history(current, history, **scope)
            findings = (*fraud.screen(current, history=history, period=case["period"], **scope), *history_result.findings,
                        *reference_history.policy_findings(current,policy))
            if reference_digest:
                self._audit(db,case_id,session,map_version,"history.screened",str(len(reference)),reference_digest)
            body = json.dumps({
                "findings": [asdict(item) for item in findings],
                "insufficient_history": history_result.insufficient_history,
            }).encode()
            version = self._change(db, case, session, "fraud_review", "fraud.screened", digest=_digest(body))
            db.execute("INSERT INTO screenings VALUES (?, ?, ?)", (
                case_id, version, self._seal(body, case["client_id"], case_id, "screening", version),
            ))
            return version

    def fraud_report(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            if case["state"] in ("intake", "review", "verified"):
                raise Conflict("Fraud screening is not yet available")
            findings, dispositions, insufficient, _ = self._screening(db, case)
            return {
                "version": case["version"], "findings": [asdict(item) for item in findings],
                "dispositions": [asdict(item) for item in dispositions], "insufficient_history": insufficient,
            }

    def fraud_comparison(self, token, case_id, finding_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            if case["state"] in ("intake", "review", "verified"):
                raise Conflict("Fraud screening is not yet available")
            findings, _, _, _ = self._screening(db, case)
            finding = next((item for item in findings if item.id == finding_id), None)
            if finding is None:
                raise AccessDenied("Finding is unavailable")
            result = []
            reference, _, _ = self._reference_history(db,case)
            reference_rows={record.invoice.id:record.invoice for record in reference}
            for invoice_id, revision in finding.invoices[:20]:
                row = db.execute(
                    """SELECT ledger.* FROM documents f JOIN dossiers d ON d.case_id=f.case_id
                       JOIN cases ledger ON ledger.id=f.case_id WHERE d.company_id=? AND f.invoice_id=?""",
                    (case["company_id"], invoice_id),
                ).fetchone()
                if row is None:
                    invoice=reference_rows.get(invoice_id)
                    if invoice is None:
                        continue
                else:
                    document = self._document(db, row["id"], invoice_id)
                    invoice = self._invoice(db, row, document)
                if invoice.revision != revision:
                    continue
                bank = None
                if finding.rule is fraud.Rule.BANK_CHANGE and invoice.supplier:
                    accounts = [item.value.strip() for item in invoice.supplier.bank_ids]
                    bank = ", ".join("•••• " + account[-4:] if len(account) > 4 else "••••" for account in accounts) or None
                result.append({"id": invoice.id, "reference": invoice.reference, "issued_on": invoice.issued_on,
                               "supplier": invoice.supplier.name if invoice.supplier else None,
                               "customer": invoice.customer.name if invoice.customer else None, "direction": invoice.direction,
                               "gross": invoice.declared.gross, "bank": bank})
            return result

    def record_disposition(self, token, case_id, *, expected_version, finding_id, decision, reason):
        decision = fraud.Decision(decision)
        if decision is fraud.Decision.CORRECT:
            raise ValueError("Correct and reapprove the invoice before screening again")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 512:
            raise ValueError("A disposition requires a reason of at most 512 characters")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("fraud_review",))
            findings, dispositions, _, screening_version = self._screening(db, case)
            if finding_id not in {finding.id for finding in findings}:
                raise AccessDenied("Finding is unavailable")
            if finding_id in {item.finding_id for item in dispositions}:
                raise Conflict("A disposition is already recorded for this finding")
            body = json.dumps(asdict(fraud.Disposition(finding_id, decision, session.actor, reason))).encode()
            encrypted = self._seal(body, case["client_id"], case_id, "screening", screening_version, finding_id)
            db.execute("INSERT INTO dispositions VALUES (?, ?, ?, ?)", (case_id, screening_version, finding_id, encrypted))
            return self._change(db, case, session, "fraud_review", "fraud.disposition", finding_id, _digest(body))

    def decide_flagged_invoice(self, token, case_id, *, expected_version, invoice_id, decision):
        """Record an explicit invoice decision for all its outstanding findings atomically."""
        if decision not in ("approve", "reject"):
            raise ValueError("Choose approve or reject")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("fraud_review",))
            findings, dispositions, _, screening_version = self._screening(db, case)
            group = [finding for finding in findings if finding.invoices[0][0] == invoice_id]
            if not group:
                raise AccessDenied("Flagged invoice is unavailable")
            recorded = {item.finding_id: item.decision for item in dispositions}
            remaining = [finding for finding in group if finding.id not in recorded]
            if not remaining:
                raise Conflict("This invoice decision is already recorded")
            if decision == "approve" and (
                any(finding.blocks_posting for finding in group)
                or any(recorded.get(finding.id) is fraud.Decision.EXCLUDE for finding in group)
            ):
                raise Conflict("An inconsistent or excluded invoice cannot be approved")
            if decision == "approve" and self._intent(db,case)=="accounting_report":
                invoice=self._invoice(db,case,self._document(db,case_id,invoice_id))
                if not fraud.posting_inputs_complete(invoice):
                    raise Conflict("Les données comptables requises sont manquantes. Corrigez la pièce ou rejetez-la.")
            disposition = fraud.Decision.DISMISS if decision == "approve" else fraud.Decision.EXCLUDE
            # This is a machine-generated action label, not a fabricated expert justification.
            reason = "Décision explicite : facture approuvée" if decision == "approve" else "Décision explicite : facture rejetée"
            for finding in remaining:
                body = json.dumps(asdict(fraud.Disposition(finding.id, disposition, session.actor, reason))).encode()
                encrypted = self._seal(body, case["client_id"], case_id, "screening", screening_version, finding.id)
                db.execute("INSERT INTO dispositions VALUES (?, ?, ?, ?)", (case_id, screening_version, finding.id, encrypted))
                self._audit(db, case_id, session, case["version"] + 1, "fraud.disposition", finding.id, _digest(body))
            return self._change(db, case, session, "fraud_review", "fraud.invoice_decided", invoice_id)

    def complete_fraud_review(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("fraud_review",))
            findings, dispositions, _, _ = self._screening(db, case)
            exclusions=fraud.posting_exclusions(findings, dispositions)
            if self._intent(db,case)=="accounting_report":
                current,_=self._verified_records(db,case)
                if any((record.invoice.id,record.invoice.revision) not in exclusions and not fraud.posting_inputs_complete(record.invoice) for record in current):
                    raise Conflict("Les données nécessaires à la comptabilisation sont incomplètes. Corrigez les pièces concernées.")
            return self._change(db, case, session, "fraud_complete", "fraud.reviewed")

    def prepare_privacy(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("fraud_complete",))
            if self._intent(db, case) != "accounting_report":
                raise Conflict("The fraud investigation task is already complete")
            records, revisions = self._verified_records(db, case)
            findings, dispositions, _, screening_version = self._screening(db, case)
            exclusions = fraud.posting_exclusions(findings, dispositions)
            decisions = {decision.finding_id: decision.decision for decision in dispositions}
            sealed_map = db.execute(
                "SELECT body FROM local_identity_maps WHERE case_id = ? AND version = ?",
                (case_id, screening_version),
            ).fetchone()
            if sealed_map is None:
                # Earlier databases recorded the screening before maps existed.
                # Rebuild only from the exact revisions that still verify.
                rebuilt = privacy.local_identity_map(
                    (record.invoice for record in records), key=self.key, case_id=case_id,
                    client_id=case["client_id"], revision=screening_version,
                )
                db.execute("INSERT INTO local_identity_maps VALUES (?, ?, ?)", (case_id, screening_version, rebuilt))
                self._audit(db, case_id, session, case["version"], "privacy.map_migrated", digest=_digest(rebuilt))
                sealed_map = {"body": rebuilt}
            initial = privacy.decrypt_map(
                self.key, sealed_map["body"], client_id=case["client_id"], case_id=case_id, revision=screening_version,
            )
            mapped_revisions = {(item["value"], item.get("revision")) for item in initial.values() if item["type"] == "invoice"}
            if mapped_revisions != revisions:
                raise Conflict("The initial identity map does not match the verified case")
            version = case["version"] + 1
            draft = privacy.build_draft(
                (record.invoice for record in records), client_id=case["client_id"], case_id=case_id, revision=version,
                key=self.key, verified_revisions=revisions, exclusions=exclusions,
                reviewed_findings=((finding.rule, decisions[finding.id], finding.invoices) for finding in findings),
            )
            encrypted = self._seal(draft.body, case["client_id"], case_id, "privacy", version)
            db.execute("INSERT INTO privacy_drafts VALUES (?, ?, ?, ?, ?)", (
                case_id, version, draft.digest, encrypted, draft.encrypted_map,
            ))
            return self._change(db, case, session, "privacy_review", "privacy.prepared", digest=draft.digest)

    @staticmethod
    def _privacy_draft(db, case_id):
        return db.execute(
            "SELECT * FROM privacy_drafts WHERE case_id = ? ORDER BY version DESC LIMIT 1", (case_id,),
        ).fetchone()

    def privacy_preview(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("privacy_review", "privacy_approved"))
            row = self._privacy_draft(db, case_id)
            body = self._open(row["body"], case["client_id"], case_id, "privacy", row["version"])
            if _digest(body) != row["digest"]:
                raise Conflict("Stored projection does not match its recorded digest")
            mapping=privacy.decrypt_map(self.key,row["identity_map"],client_id=case["client_id"],case_id=case_id,revision=row["version"])
            protected=json.loads(body)
            sample=next((item for item in protected["invoices"] if item["category_code"]!="excluded"),None)
            comparison=None
            if sample:
                entry=mapping.get(sample["token"])
                if entry and entry["type"]=="invoice":
                    comparison={"invoice_id":entry["value"],"token":sample["token"]}
            return {"version": case["version"], "digest": row["digest"], "body": body.decode("ascii"),"local_comparison":comparison}

    def approve_privacy(self, token, case_id, *, expected_version, digest):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("privacy_review",))
            row = self._privacy_draft(db, case_id)
            body = self._open(row["body"], case["client_id"], case_id, "privacy", row["version"])
            if digest != row["digest"] or _digest(body) != row["digest"]:
                raise Conflict("The reviewed projection does not match the current digest")
            return self._change(db, case, session, "privacy_approved", "privacy.approved", digest=digest)

    def _analysis_inputs(self, db, case):
        case_id, client_id = case["id"], case["client_id"]
        draft = self._privacy_draft(db, case_id)
        projection = self._open(draft["body"], client_id, case_id, "privacy", draft["version"])
        if _digest(projection) != draft["digest"]:
            raise Conflict("Stored projection does not match its recorded digest")
        identity_map = privacy.decrypt_map(
            self.key, draft["identity_map"], client_id=client_id, case_id=case_id, revision=draft["version"],
        )
        records, _ = self._verified_records(db, case)
        protected = json.loads(projection)
        expected = model_dispatch.expected_invoices(protected, identity_map, records)
        return draft, records, expected, model_dispatch.expected_findings(protected, expected)

    @staticmethod
    def _attempt(db, draft):
        return db.execute(
            """SELECT * FROM analysis_attempts WHERE case_id = ? AND projection_version = ?
               ORDER BY attempt DESC LIMIT 1""",
            (draft["case_id"], draft["version"]),
        ).fetchone()

    @staticmethod
    def _attempt_ids(row):
        return row["case_id"], row["projection_version"], row["attempt"]

    def _attempt_request(self, case, row):
        body = self._open(row["request"], case["client_id"], "analysis-request", *self._attempt_ids(row))
        if _digest(body) != row["digest"]:
            raise Conflict("The exact model request no longer matches its digest")
        return body

    def prepare_analysis(self, token, case_id, *, expected_version, mode, pseudonymize=True):
        mode = AnalysisMode(mode)
        if type(pseudonymize) is not bool or (mode == AnalysisMode.CLOUD and not pseudonymize):
            raise ValueError("La pseudonymisation est obligatoire pour le cloud.")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=(
                "privacy_approved", "analysis_invalid", "analysis_uncertain",
            ))
            draft, records, expected, findings = self._analysis_inputs(db, case)
            previous = self._attempt(db, draft)
            attempt = 1 if previous is None else previous["attempt"] + 1
            if attempt > 2:
                raise Conflict("The case has already used its controlled retry")
            body, model, timeout = model_dispatch.make_request(
                mode, model_dispatch.load_config(), expected, findings, (record.invoice for record in records),
                pseudonymize=pseudonymize,
            )
            digest = _digest(body)
            encrypted = self._seal(body, case["client_id"], "analysis-request", case_id, draft["version"], attempt)
            db.execute(
                """INSERT INTO analysis_attempts(case_id, projection_version, attempt, mode, destination,
                   model, timeout, digest, request) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (case_id, draft["version"], attempt, mode, model_dispatch.DESTINATIONS[mode], model,
                 timeout, digest, encrypted),
            )
            if not pseudonymize:
                self._audit(db, case_id, session, case["version"] + 1, "analysis.local_identities", str(attempt), digest)
            return self._change(db, case, session, "analysis_review", "analysis.prepared", str(attempt), digest)

    def analysis_preview(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=(
                "analysis_review", "analysis_approved", "analysis_sending", "analysis_invalid",
                "analysis_uncertain", "analysis_validated", "report_review", "release_review", "released",
            ))
            row = self._attempt(db, self._privacy_draft(db, case_id))
            return {
                "version": case["version"], "attempt": row["attempt"], "mode": row["mode"],
                "destination": row["destination"], "model": row["model"], "digest": row["digest"],
                "body": self._attempt_request(case, row).decode("ascii"),
                "pseudonymized": model_dispatch.request_uses_pseudonyms(self._attempt_request(case, row)),
                "response_digest": row["response_digest"], "can_retry": row["attempt"] < 2,
            }

    def approve_analysis(self, token, case_id, *, expected_version, digest, restore_references=None, restore_fields=None):
        if restore_fields is None:
            if type(restore_references) is not bool:
                raise ValueError("Choose which identity fields to restore")
            restore_fields = ["reference"] if restore_references else []
        if (
            type(restore_fields) is not list
            or any(field not in privacy.RESTORATION_FIELDS for field in restore_fields)
            or len(set(restore_fields)) != len(restore_fields)
        ):
            raise ValueError("Unsupported identity restoration fields")
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("analysis_review",))
            row = self._attempt(db, self._privacy_draft(db, case_id))
            self._attempt_request(case, row)
            if digest != row["digest"]:
                raise Conflict("The reviewed model request does not match the current digest")
            db.execute(
                """UPDATE analysis_attempts SET approved_by = ?, approved_at = ?, restore_references = ?
                   WHERE case_id = ? AND projection_version = ? AND attempt = ?""",
                (session.actor, _now(), "reference" in restore_fields, *self._attempt_ids(row)),
            )
            db.execute("INSERT INTO restoration_choices VALUES (?, ?, ?, ?)", (
                *self._attempt_ids(row), json.dumps(sorted(restore_fields)),
            ))
            return self._change(db, case, session, "analysis_approved", "analysis.approved", str(row["attempt"]), digest)

    def run_analysis(self, token, case_id, *, expected_version, api_key=None, expected_mode=None):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("analysis_approved",))
            draft, records, expected, findings = self._analysis_inputs(db, case)
            row = self._attempt(db, draft)
            body = self._attempt_request(case, row)
            mode = AnalysisMode(row["mode"])
            if expected_mode is not None and mode != expected_mode:
                raise Conflict("The approved provider does not match the requested mode")
            if not row["approved_by"] or row["destination"] != model_dispatch.DESTINATIONS[mode]:
                raise Conflict("No matching model approval is available")
            if mode == AnalysisMode.CLOUD and not api_key:
                raise ValueError("Set GROQ_API_KEY on the server before running cloud analysis")
            agreement = db.execute(
                """SELECT 1 FROM audit WHERE case_id = ? AND event = 'analysis.approved'
                   AND version = ? AND digest = ? AND subject = ?""",
                (case_id, case["version"], row["digest"], str(row["attempt"])),
            ).fetchone()
            projection_agreement = db.execute(
                """SELECT 1 FROM audit WHERE case_id = ? AND event = 'privacy.approved'
                   AND version = ? AND digest = ?""",
                (case_id, draft["version"] + 1, draft["digest"]),
            ).fetchone()
            if not agreement or not projection_agreement:
                raise Conflict("Matching privacy and exact request approvals are required")
            pseudonymized = model_dispatch.request_uses_pseudonyms(body)
            if not pseudonymized:
                if mode != AnalysisMode.LOCAL:
                    raise Conflict("Unprotected identities cannot be dispatched to the cloud")
                policy = db.execute(
                    """SELECT 1 FROM audit WHERE case_id=? AND event='analysis.local_identities'
                       AND digest=? AND subject=?""", (case_id, row["digest"], str(row["attempt"])),
                ).fetchone()
                if not policy:
                    raise Conflict("The local identity policy was not explicitly selected")
            if mode == AnalysisMode.CLOUD or not pseudonymized:
                rebuilt, configured_model, configured_timeout = model_dispatch.make_request(
                    mode, model_dispatch.load_config(), expected, findings, (record.invoice for record in records),
                    pseudonymize=pseudonymized,
                )
                if rebuilt != body or row["model"] != configured_model or row["timeout"] != configured_timeout:
                    raise Conflict("The approved envelope no longer matches the permitted schema and settings")
            if pseudonymized:
                privacy._scan(body, (value for record in records for value in privacy._values(record.invoice)))
            deadline = time() + row["timeout"] + 5
            db.execute(
                "UPDATE analysis_attempts SET deadline = ? WHERE case_id = ? AND projection_version = ? AND attempt = ?",
                (deadline, *self._attempt_ids(row)),
            )
            reserved = self._change(db, case, session, "analysis_sending", "analysis.reserved", str(row["attempt"]), row["digest"])

        raw = None
        try:
            raw = model_dispatch.send(mode, body=body, model=row["model"], timeout=row["timeout"], api_key=api_key)
            analysis_validation.validate_result(raw, expected, findings=findings, missing_codes=model_dispatch.MISSING_CODES)
        except model_dispatch.TransportError:
            state = "analysis_uncertain"
        except ValueError:
            state = "analysis_invalid"
        else:
            state = "analysis_validated"

        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, reserved, states=("analysis_sending",))
            digest = None
            if raw is not None:
                digest = _digest(raw)
                encrypted = self._seal(raw, case["client_id"], "analysis-response", *self._attempt_ids(row))
                db.execute(
                    """UPDATE analysis_attempts SET response = ?, response_digest = ?
                       WHERE case_id = ? AND projection_version = ? AND attempt = ?""",
                    (encrypted, digest, *self._attempt_ids(row)),
                )
            self._change(db, case, session, state, state.replace("_", ".", 1), str(row["attempt"]), digest)
            return state

    def recover_analysis(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("analysis_sending",))
            row = self._attempt(db, self._privacy_draft(db, case_id))
            if time() <= row["deadline"]:
                raise Conflict("The active dispatch may still complete")
            return self._change(db, case, session, "analysis_uncertain", "analysis.recovered", str(row["attempt"]))

    def prepare_workbook(self, token, case_id, *, expected_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("analysis_validated",))
            draft, records, expected, expected_findings = self._analysis_inputs(db, case)
            attempt = self._attempt(db, draft)
            raw = self._open(attempt["response"], case["client_id"], "analysis-response", *self._attempt_ids(attempt))
            if _digest(raw) != attempt["response_digest"]:
                raise Conflict("The validated analysis does not match its recorded digest")
            analysis = analysis_validation.validate_result(
                raw, expected, findings=expected_findings, missing_codes=model_dispatch.MISSING_CODES,
            )
            references = {item.token: item.token for item in expected}
            choices = db.execute(
                "SELECT fields FROM restoration_choices WHERE case_id = ? AND projection_version = ? AND attempt = ?",
                self._attempt_ids(attempt),
            ).fetchone()
            fields = json.loads(choices["fields"]) if choices else (["reference"] if attempt["restore_references"] else [])
            findings, dispositions, _, screening_version = self._screening(db, case)
            identities = {}
            if fields:
                saved = db.execute(
                    "SELECT body FROM local_identity_maps WHERE case_id = ? AND version = ?", (case_id, screening_version),
                ).fetchone()
                if saved is None and choices:
                    raise Conflict("The matching local identity map is unavailable")
                if saved is None:
                    identities = {record.invoice.id: privacy.identity_fields(record.invoice) for record in records}
                else:
                    mapped = privacy.decrypt_map(
                        self.key, saved["body"], case_id=case_id, client_id=case["client_id"], revision=screening_version,
                    )
                    revisions = {record.invoice.id: record.invoice.revision for record in records}
                    identities = {record["value"]: record["fields"] for record in mapped.values()
                                  if record["revision"] == revisions.get(record["value"])}
                if set(identities) != {item.source_id for item in expected}:
                    raise Conflict("The identity map does not match the validated invoice revisions")
            restored = {item.token: {field: identities[item.source_id][field] for field in fields} for item in expected}
            if "reference" in fields:
                references.update({token: values["reference"] or token for token, values in restored.items()})
            events = db.execute("SELECT * FROM audit WHERE case_id = ? ORDER BY sequence", (case_id,)).fetchall()
            body = reports.build_workbook(
                period=case["period"], analysis=analysis, expected=expected,
                references=references, findings=findings, decisions=dispositions, audit=events, restored=restored,
            )
            reports.preview_workbook(body)
            digest = _digest(body)
            version = case["version"] + 1
            encrypted = self._seal(body, case["client_id"], case_id, "workbook", version)
            db.execute(
                """INSERT INTO workbooks(case_id, version, digest, body, analysis_digest, audit_cutoff)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (case_id, version, digest, encrypted, attempt["response_digest"], events[-1]["sequence"]),
            )
            return self._change(db, case, session, "report_review", "workbook.prepared", digest=digest)

    def _workbook(self, db, case):
        row = db.execute(
            "SELECT * FROM workbooks WHERE case_id = ? ORDER BY version DESC LIMIT 1", (case["id"],),
        ).fetchone()
        body = self._open(row["body"], case["client_id"], case["id"], "workbook", row["version"])
        if _digest(body) != row["digest"]:
            raise Conflict("The stored workbook does not match its recorded digest")
        return row, body

    def workbook_preview(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("report_review", "release_review", "released"))
            row, body = self._workbook(db, case)
            return {
                "version": case["version"], "digest": row["digest"],
                "analysis_digest": row["analysis_digest"], "audit_cutoff": row["audit_cutoff"],
                "sheets": reports.preview_workbook(body),
            }

    def workbook_sheet(self, token, case_id, digest, sheet, page, size, query=""):
        with self._transaction() as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("report_review", "release_review", "released"))
            row, body = self._workbook(db, case)
            if row["digest"] != digest:
                raise Conflict("Le classeur a changé depuis son ouverture")
        return reports.preview_sheet(body, sheet, page, size, query)

    def approve_workbook(self, token, case_id, *, expected_version, digest):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("report_review",))
            row, _ = self._workbook(db, case)
            if digest != row["digest"]:
                raise Conflict("The workbook changed since preview")
            db.execute(
                "UPDATE workbooks SET report_approved_by = ? WHERE case_id = ? AND version = ?",
                (session.actor, case_id, row["version"]),
            )
            return self._change(db, case, session, "release_review", "workbook.approved", digest=digest)

    def release_workbook(self, token, case_id, *, expected_version, digest):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("release_review",))
            row, _ = self._workbook(db, case)
            if not row["report_approved_by"] or digest != row["digest"]:
                raise Conflict("The exact workbook requires prior report approval")
            db.execute(
                "UPDATE workbooks SET released_by = ? WHERE case_id = ? AND version = ?",
                (session.actor, case_id, row["version"]),
            )
            return self._change(db, case, session, "released", "workbook.released", digest=digest)

    def download_workbook(self, token, case_id):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, states=("released",))
            row, body = self._workbook(db, case)
            if not row["released_by"]:
                raise Conflict("The exact workbook is awaiting release approval")
            self._audit(db, case_id, session, case["version"], "workbook.downloaded", digest=row["digest"])
            return body

    def audit(self, token, case_id):
        with self._transaction() as db:
            session = self._session(db, token)
            self._case(db, session, case_id)
            return [dict(row) for row in db.execute(
                "SELECT * FROM audit WHERE case_id = ? ORDER BY sequence", (case_id,),
            )]

    def activity(self, token, case_id, *, after=0):
        """Bounded, scoped event cursor; no document content or model reasoning."""
        with self._transaction() as db:
            session = self._session(db, token)
            self._case(db, session, case_id)
            return [dict(row) for row in db.execute(
                """SELECT sequence,event,subject,at FROM audit
                   WHERE case_id=? AND sequence>? ORDER BY sequence LIMIT 250""",
                (case_id, after),
            )]

    def audit_agent(self, token, case_id, *, run_id, tool, status, input_version):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            event = f"agent.{status}"
            subject = f"{run_id}/{input_version}/{tool}"
            if not db.execute("SELECT 1 FROM audit WHERE case_id = ? AND event = ? AND subject = ?",
                              (case_id, event, subject)).fetchone():
                self._audit(db, case_id, session, case["version"], event, subject)

    def claim(self, token, case_id, *, expected_version, ttl=60):
        if type(ttl) is not int or not 1 <= ttl <= 300:
            raise ValueError("Lease duration must be between 1 and 300 seconds")
        claim = secrets.token_urlsafe(32)
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id, expected_version, states=("verified",))
            now = time()
            lease = db.execute("SELECT expires_at FROM leases WHERE case_id = ?", (case_id,)).fetchone()
            if lease and lease["expires_at"] > now:
                raise Conflict("This case already has an active worker lease")
            db.execute(
                "INSERT OR REPLACE INTO leases VALUES (?, ?, ?, ?, ?)",
                (case_id, _token_hash(token), _token_hash(claim), case["version"], now + ttl),
            )
            self._audit(db, case_id, session, case["version"], "lease.claimed")
        return claim

    def release(self, token, case_id, claim):
        with self._transaction(write=True) as db:
            session = self._session(db, token)
            case = self._case(db, session, case_id)
            deleted = db.execute(
                """DELETE FROM leases WHERE case_id = ? AND session_hash = ?
                   AND claim_hash = ? AND case_version = ? AND expires_at > ?""",
                (case_id, _token_hash(token), _token_hash(claim), case["version"], time()),
            )
            if not deleted.rowcount:
                raise Conflict("The worker lease is stale or belongs to another worker")
            self._audit(db, case_id, session, case["version"], "lease.released")
