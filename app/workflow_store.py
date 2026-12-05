"""SQLite-backed case commands with transactional state, audit, and leases."""

from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import hmac
import secrets
import sqlite3
import time
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.privacy import _canonical
from app.verification import approve, invoice_digest, require_verified


class AccessDenied(LookupError):
    """The requested resource is unavailable to this session."""


class Conflict(ValueError):
    """The command conflicts with current case state."""


class State(StrEnum):
    RECEIVED = "received"
    EXTRACTING = "extracting"
    WAITING_FOR_VERIFICATION = "waiting_for_verification"
    VERIFIED = "verified"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Session:
    token: str
    csrf: str


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    client_id: str
    state: State
    version: int


@dataclass(frozen=True, slots=True)
class Lease:
    token: str


SCHEMA = """
CREATE TABLE IF NOT EXISTS operators (
    id TEXT PRIMARY KEY,
    login_hash BLOB NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS client_access (
    operator_id TEXT NOT NULL REFERENCES operators(id),
    client_id TEXT NOT NULL,
    PRIMARY KEY (operator_id, client_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash BLOB PRIMARY KEY,
    operator_id TEXT NOT NULL REFERENCES operators(id),
    csrf_hash BLOB NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    state TEXT NOT NULL,
    version INTEGER NOT NULL,
    lease_hash BLOB,
    lease_expires REAL
);
CREATE TABLE IF NOT EXISTS artifacts (
    case_id TEXT NOT NULL REFERENCES cases(id),
    id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    revision INTEGER NOT NULL,
    ciphertext BLOB NOT NULL,
    PRIMARY KEY (case_id, id, purpose, revision)
);
CREATE TABLE IF NOT EXISTS commands (
    operator_id TEXT NOT NULL REFERENCES operators(id),
    case_id TEXT NOT NULL REFERENCES cases(id),
    command_key TEXT NOT NULL,
    fingerprint BLOB NOT NULL,
    result_state TEXT NOT NULL,
    result_version INTEGER NOT NULL,
    PRIMARY KEY (operator_id, case_id, command_key)
);
CREATE TABLE IF NOT EXISTS audit (
    sequence INTEGER PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(id),
    actor TEXT NOT NULL REFERENCES operators(id),
    action TEXT NOT NULL,
    version INTEGER NOT NULL,
    occurred_at REAL NOT NULL
);
"""


def _digest(value):
    return sha256(value.encode("utf-8")).digest()


def extraction_manifest(invoices):
    """Canonical references to the exact extracted invoice contents."""
    return _canonical(sorted((item.id, item.revision, invoice_digest(item)) for item in invoices))


def _case(row):
    return Case(row["id"], row["client_id"], State(row["state"]), row["version"])


class WorkflowStore:
    """Local persistence boundary. Operator provisioning belongs to local setup."""

    def __init__(self, path, key, *, clock=time.time):
        self.path = path
        self.cipher = AESGCM(key) if len(key) == 32 else None
        if self.cipher is None:
            raise ValueError("Expected a 256-bit artifact key")
        self.clock = clock
        with self._connection() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _transaction(self):
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def provision_operator(self, operator_id, client_ids):
        """Create a local operator and return a high-entropy login credential once."""
        token = secrets.token_urlsafe(32)
        with self._transaction() as connection:
            connection.execute("INSERT INTO operators VALUES (?, ?)", (operator_id, _digest(token)))
            connection.executemany(
                "INSERT INTO client_access VALUES (?, ?)",
                ((operator_id, client_id) for client_id in dict.fromkeys(client_ids)),
            )
        return token

    def login(self, credential):
        if not isinstance(credential, str) or not credential:
            raise AccessDenied("Invalid local credential")
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT id FROM operators WHERE login_hash = ?", (_digest(credential),),
            ).fetchone()
            if row is None:
                raise AccessDenied("Invalid local credential")
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?)",
                (_digest(token), row["id"], _digest(csrf), self.clock() + 8 * 60 * 60),
            )
        return Session(token, csrf)

    def _operator(self, connection, token, csrf=None, *, write=False):
        if not isinstance(token, str) or not token:
            raise AccessDenied("A valid session is required")
        row = connection.execute(
            "SELECT operator_id, csrf_hash FROM sessions WHERE token_hash = ? AND expires > ?",
            (_digest(token), self.clock()),
        ).fetchone()
        if row is None or (
            write and (not isinstance(csrf, str) or not hmac.compare_digest(_digest(csrf), row["csrf_hash"]))
        ):
            raise AccessDenied("A valid session is required")
        return row["operator_id"]

    def _scoped(self, connection, actor, case_id):
        row = connection.execute(
            """SELECT cases.* FROM cases JOIN client_access USING (client_id)
               WHERE cases.id = ? AND client_access.operator_id = ?""",
            (case_id, actor),
        ).fetchone()
        if row is None:
            raise AccessDenied("Case unavailable")
        return row

    def _audit(self, connection, case_id, actor, action, version):
        connection.execute(
            "INSERT INTO audit (case_id, actor, action, version, occurred_at) VALUES (?, ?, ?, ?, ?)",
            (case_id, actor, action, version, self.clock()),
        )

    def create_case(self, token, csrf, client_id, request, *, case_id):
        """Create a client case with a caller-generated UUID for safe retries."""

        if str(UUID(case_id)) != case_id or not isinstance(request, bytes) or not 0 < len(request) <= 65536:
            raise ValueError("Expected a canonical case UUID and a bounded request")
        with self._transaction() as connection:
            actor = self._operator(connection, token, csrf, write=True)
            access = connection.execute(
                "SELECT 1 FROM client_access WHERE operator_id = ? AND client_id = ?", (actor, client_id),
            ).fetchone()
            if access is None:
                raise AccessDenied("Client unavailable")
            existing = connection.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
            if existing is not None:
                if existing["client_id"] != client_id:
                    raise AccessDenied("Case unavailable")
                original = self._read_artifact(connection, _case(existing), "request", "request", 1)
                if original != request:
                    raise Conflict("Case identifier already used")
                return _case(existing)
            case = Case(case_id, client_id, State.RECEIVED, 1)
            connection.execute(
                "INSERT INTO cases (id, client_id, state, version) VALUES (?, ?, ?, ?)",
                (case.id, case.client_id, case.state, case.version),
            )
            self._put_artifact(connection, case, "request", "request", 1, request)
            self._audit(connection, case.id, actor, "create", case.version)
            return case

    def get_case(self, token, case_id):
        with self._connection() as connection:
            return _case(self._scoped(connection, self._operator(connection, token), case_id))

    def _aad(self, case, artifact_id, purpose, revision):
        return _canonical(["artifact-v1", case.client_id, case.id, artifact_id, purpose, revision])

    def _put_artifact(self, connection, case, artifact_id, purpose, revision, data):
        nonce = secrets.token_bytes(12)
        aad = self._aad(case, artifact_id, purpose, revision)
        encrypted = nonce + self.cipher.encrypt(nonce, data, aad)
        connection.execute("INSERT INTO artifacts VALUES (?, ?, ?, ?, ?)",
                           (case.id, artifact_id, purpose, revision, encrypted))

    def _read_artifact(self, connection, case, artifact_id, purpose, revision):
        row = connection.execute(
            "SELECT ciphertext FROM artifacts WHERE case_id = ? AND id = ? AND purpose = ? AND revision = ?",
            (case.id, artifact_id, purpose, revision),
        ).fetchone()
        if row is None:
            raise AccessDenied("Artifact unavailable")
        encrypted = row["ciphertext"]
        return self.cipher.decrypt(
            encrypted[:12], encrypted[12:], self._aad(case, artifact_id, purpose, revision),
        )

    def get_artifact(self, token, case_id, artifact_id, purpose, revision):
        with self._connection() as connection:
            case = _case(self._scoped(connection, self._operator(connection, token), case_id))
            return self._read_artifact(connection, case, artifact_id, purpose, revision)

    def start_extraction(self, token, csrf, case_id, expected_version, command_key):
        return self._advance(token, csrf, case_id, expected_version, command_key, "start_extraction",
                             (State.RECEIVED,), State.EXTRACTING)

    def reject(self, token, csrf, case_id, expected_version, command_key):
        return self._advance(token, csrf, case_id, expected_version, command_key, "reject",
                             (State.RECEIVED, State.WAITING_FOR_VERIFICATION), State.REJECTED)

    def record_extraction(self, token, csrf, case_id, expected_version, command_key, lease, result):
        if not isinstance(result, bytes) or not 0 < len(result) <= 2 * 1024 * 1024:
            raise ValueError("Expected a bounded extraction result")
        return self._advance(token, csrf, case_id, expected_version, command_key, "record_extraction",
                             (State.EXTRACTING,), State.WAITING_FOR_VERIFICATION, lease, result)

    def approve_batch(self, token, csrf, case_id, expected_version, command_key, invoices):
        """Approve all exact invoice revisions recorded for extraction."""
        invoices = tuple(invoices)
        return self._advance(
            token, csrf, case_id, expected_version, command_key, "approve_batch",
            (State.WAITING_FOR_VERIFICATION,), State.VERIFIED, invoices=invoices,
        )

    def _advance(self, token, csrf, case_id, expected_version, command_key, action, states, target,
                 lease=None, result=None, invoices=None):
        if not isinstance(command_key, str) or not 1 <= len(command_key) <= 128:
            raise ValueError("Expected a bounded idempotency key")
        result_hash = sha256(result).hexdigest() if result is not None else None
        manifest = extraction_manifest(invoices) if invoices is not None else None
        manifest_hash = sha256(manifest).hexdigest() if manifest is not None else None
        fingerprint = sha256(_canonical([action, expected_version, result_hash, manifest_hash])).digest()
        with self._transaction() as connection:
            actor = self._operator(connection, token, csrf, write=True)
            row = self._scoped(connection, actor, case_id)
            case = _case(row)
            previous = connection.execute(
                "SELECT * FROM commands WHERE operator_id = ? AND case_id = ? AND command_key = ?",
                (actor, case_id, command_key),
            ).fetchone()
            if previous is not None:
                if previous["fingerprint"] != fingerprint:
                    raise Conflict("Idempotency key already used for a different command")
                return Case(case.id, case.client_id, State(previous["result_state"]), previous["result_version"])
            if case.version != expected_version or case.state not in states:
                raise Conflict("Case state or version changed")
            if result is not None and (
                not isinstance(lease, Lease) or row["lease_hash"] != _digest(lease.token)
                or row["lease_expires"] <= self.clock()
            ):
                raise Conflict("An active extraction lease is required")
            version = case.version + 1
            if manifest is not None:
                extracted = self._read_artifact(connection, case, "extraction", "extraction", case.version)
                if extracted != manifest:
                    raise Conflict("Review does not match the stored extraction")
                approvals = tuple(
                    approve(item, expected_revision=item.revision, expected_digest=invoice_digest(item), reviewer=actor)
                    for item in invoices
                )
                require_verified(invoices, approvals, client_id=case.client_id, case_id=case.id)
                receipt = _canonical({
                    "actor": actor, "manifest_digest": manifest_hash, "extraction_version": case.version,
                })
                self._put_artifact(connection, case, "verification", "verification", version, receipt)
            if result is not None:
                self._put_artifact(connection, case, "extraction", "extraction", version, result)
            connection.execute(
                "UPDATE cases SET state = ?, version = ?, lease_hash = NULL, lease_expires = NULL WHERE id = ?",
                (target, version, case.id),
            )
            connection.execute(
                "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?)",
                (actor, case.id, command_key, fingerprint, target, version),
            )
            self._audit(connection, case.id, actor, action, version)
            return Case(case.id, case.client_id, target, version)

    def lease_extraction(self, token, csrf, case_id, *, duration=60):
        if not isinstance(duration, int) or not 1 <= duration <= 600:
            raise ValueError("Lease duration must be between 1 and 600 seconds")
        lease = Lease(secrets.token_urlsafe(32))
        with self._transaction() as connection:
            actor = self._operator(connection, token, csrf, write=True)
            row = self._scoped(connection, actor, case_id)
            now = self.clock()
            if row["state"] != State.EXTRACTING or (row["lease_expires"] is not None and row["lease_expires"] > now):
                raise Conflict("Extraction is unavailable for leasing")
            connection.execute(
                "UPDATE cases SET lease_hash = ?, lease_expires = ? WHERE id = ?",
                (_digest(lease.token), now + duration, case_id),
            )
            self._audit(connection, case_id, actor, "lease_extraction", row["version"])
        return lease

    def audit(self, token, case_id):
        with self._connection() as connection:
            self._scoped(connection, self._operator(connection, token), case_id)
            return tuple(dict(row) for row in connection.execute(
                "SELECT * FROM audit WHERE case_id = ? ORDER BY sequence", (case_id,),
            ))
