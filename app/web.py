"""Loopback browser entry point for the demo case workspace."""

import argparse
import base64
import binascii
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

from cryptography.exceptions import InvalidTag

from app.agent import Agent, assess_intake, choose_parser
from app.document_adapters import _format
from app.document_formats import MAX_DOCUMENT_BYTES
from app.local_agent import TOOLS
from app.verification import _encode
from app.workflow import AccessDenied, Conflict, Workflow


ASSETS = Path(__file__).with_name("web_assets")
CASE_PATH = re.compile(r"/api/cases/([0-9a-f-]{36})(?:/(.*))?")
INVOICE_PATH = re.compile(r"invoices/([0-9a-f-]{36})(?:/(correct|approve|suggest))?")
PAGE_PATH = re.compile(r"invoices/([0-9a-f-]{36})/page/([1-6])")


class WorkspaceServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def _body(environ, limit):
    try:
        size = int(environ.get("CONTENT_LENGTH") or "0")
    except ValueError as error:
        raise ValueError("Invalid request size") from error
    if not 0 < size <= limit:
        raise ValueError("Request is empty or exceeds the size limit")
    return environ["wsgi.input"].read(size)


def _json_body(environ, *fields):
    value = json.loads(_body(environ, 8192))
    if type(value) is not dict or value.keys() != set(fields):
        raise ValueError("Unexpected or missing request fields")
    return value


def _token(environ):
    scheme, _, token = environ.get("HTTP_AUTHORIZATION", "").partition(" ")
    if scheme != "Bearer" or not token:
        raise AccessDenied("Enter a valid session token")
    return token


def _api(workflow, environ, method, path):
    token = _token(environ)
    if path == "/api/cases":
        if method == "GET":
            return workflow.list_cases(token)
        if method == "POST":
            payload = _json_body(environ, "request", "period")
            if environ.get("HTTP_X_AGENT_INTAKE") == "1":
                workflow.list_cases(token)
                payload["assessed_intent"] = assess_intake(payload["request"], payload["period"])
            return {"id": workflow.create_case(token, **payload)}
    case_match = CASE_PATH.fullmatch(path)
    if case_match is None:
        raise LookupError("Route is unavailable")
    case_id, action = case_match.groups()
    if method == "GET" and action is None:
        return workflow.snapshot(token, case_id)
    if method == "GET" and action == "plan":
        snapshot = workflow.snapshot(token, case_id)
        return {"plan": snapshot["plan"], "tools": [asdict(tool) for tool in TOOLS.values()]}
    if method == "GET" and action == "agent":
        return Agent(workflow).status(token, case_id)
    if method == "POST" and action == "agent":
        return Agent(workflow).advance(token, case_id, **_json_body(environ, "expected_version", "provider"))
    if method == "GET" and action == "audit":
        return workflow.audit(token, case_id)
    if method == "GET" and action == "fraud":
        return workflow.fraud_report(token, case_id)
    if method == "GET" and action == "privacy":
        return workflow.privacy_preview(token, case_id)
    if method == "GET" and action == "analysis":
        return workflow.analysis_preview(token, case_id)
    if method == "GET" and action == "workbook":
        return workflow.workbook_preview(token, case_id)
    if method == "GET" and action == "workbook/download":
        return workflow.download_workbook(token, case_id)
    page_match = PAGE_PATH.fullmatch(action or "")
    if method == "GET" and page_match is not None:
        invoice_id, number = page_match.groups()
        return workflow.invoice_page(token, case_id, invoice_id, int(number))
    if method == "POST" and action == "documents":
        version = int(environ.get("HTTP_X_CASE_VERSION", "0"))
        role = environ.get("HTTP_X_DOCUMENT_ROLE")
        kind = environ.get("HTTP_X_DOCUMENT_FORMAT", "json")
        body = _body(environ, MAX_DOCUMENT_BYTES)
        selected = None
        if environ.get("HTTP_X_AGENT_ROUTING") == "1":
            current = workflow.snapshot(token, case_id)
            if current["version"] != version or current["state"] not in ("intake", "review"):
                raise Conflict("Refresh the case before assigning an extraction tool")
            detected = _format(body)
            selected = choose_parser(kind, "image" if detected in ("png", "jpeg") else detected)
        invoice_id = workflow.upload_document(token, case_id, expected_version=version, body=body, role=role, kind=kind)
        return {"id": invoice_id, "agent_tool": selected}
    if method == "POST" and action == "verify":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.complete_verification(token, case_id, **payload)}
    if method == "POST" and action == "fraud":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.screen_fraud(token, case_id, **payload)}
    if method == "POST" and action == "fraud/disposition":
        payload = _json_body(environ, "expected_version", "finding_id", "decision", "reason")
        return {"version": workflow.record_disposition(token, case_id, **payload)}
    if method == "POST" and action == "fraud/complete":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.complete_fraud_review(token, case_id, **payload)}
    if method == "POST" and action == "privacy":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.prepare_privacy(token, case_id, **payload)}
    if method == "POST" and action == "privacy/approve":
        payload = _json_body(environ, "expected_version", "digest")
        return {"version": workflow.approve_privacy(token, case_id, **payload)}
    if method == "POST" and action == "analysis":
        payload = _json_body(environ, "expected_version", "mode")
        return {"version": workflow.prepare_analysis(token, case_id, **payload)}
    if method == "POST" and action == "analysis/approve":
        payload = _json_body(environ, "expected_version", "digest", "restore_fields")
        return {"version": workflow.approve_analysis(token, case_id, **payload)}
    if method == "POST" and action == "analysis/run":
        payload = _json_body(environ, "expected_version")
        return {"state": workflow.run_analysis(token, case_id, **payload, api_key=os.environ.get("GROQ_API_KEY"))}
    if method == "POST" and action == "analysis/recover":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.recover_analysis(token, case_id, **payload)}
    if method == "POST" and action == "workbook":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.prepare_workbook(token, case_id, **payload)}
    if method == "POST" and action == "workbook/approve":
        payload = _json_body(environ, "expected_version", "digest")
        return {"version": workflow.approve_workbook(token, case_id, **payload)}
    if method == "POST" and action == "workbook/release":
        payload = _json_body(environ, "expected_version", "digest")
        return {"version": workflow.release_workbook(token, case_id, **payload)}
    invoice_match = INVOICE_PATH.fullmatch(action or "")
    if invoice_match is not None:
        invoice_id, command = invoice_match.groups()
        if method == "GET" and command is None:
            return workflow.inspect_invoice(token, case_id, invoice_id)
        if method == "POST" and command == "correct":
            payload = _json_body(environ, "expected_version", "revision", "field", "value", "reason")
            return {"revision": workflow.correct_invoice(token, case_id, invoice_id, **payload)}
        if method == "POST" and command == "suggest":
            return workflow.suggest_correction(token, case_id, invoice_id, **_json_body(environ, "field"))
        if method == "POST" and command == "approve":
            payload = _json_body(environ, "expected_version", "revision", "digest")
            return {"version": workflow.approve_invoice(token, case_id, invoice_id, **payload)}
    raise LookupError("Route is unavailable")


def make_app(workflow):
    def application(environ, start_response):
        method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]
        status = "200 OK"
        content_type = "application/json; charset=utf-8"
        download = []
        try:
            if method == "GET" and path == "/health":
                with workflow._transaction() as db:
                    db.execute("SELECT 1").fetchone()
                body = b'{"status":"ready","storage":"ready","agent":"available"}'
            elif method == "GET" and path == "/":
                body = (ASSETS / "index.html").read_bytes()
                content_type = "text/html; charset=utf-8"
            elif method == "GET" and path == "/workspace.js":
                body = (ASSETS / "workspace.js").read_bytes()
                content_type = "text/javascript; charset=utf-8"
            else:
                result = _api(workflow, environ, method, path)
                if isinstance(result, bytes):
                    body = result
                    if path.endswith("/workbook/download"):
                        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        download = [("Content-Disposition", 'attachment; filename="comptaflow.xlsx"')]
                    else:
                        content_type = "image/png"
                else:
                    body = json.dumps(result, default=_encode).encode()
        except AccessDenied as error:
            status, body = "403 Forbidden", json.dumps({"error": str(error)}).encode()
        except Conflict as error:
            status, body = "409 Conflict", json.dumps({"error": str(error)}).encode()
        except LookupError:
            status, body = "404 Not Found", b'{"error":"Route is unavailable"}'
        except (json.JSONDecodeError, UnicodeError, TypeError, RecursionError):
            status, body = "400 Bad Request", b'{"error":"Invalid request data"}'
        except ValueError as error:
            status, body = "400 Bad Request", json.dumps({"error": str(error)}).encode()
        except InvalidTag:
            status, body = "500 Internal Server Error", b'{"error":"Stored data could not be authenticated"}'
        start_response(status, [
            ("Content-Type", content_type), ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", "default-src 'none'; connect-src 'self'; img-src blob:; script-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),
            *download,
        ])
        return [body]
    return application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/demo.sqlite3"))
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("check")
    serve = modes.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    provision = modes.add_parser("provision")
    provision.add_argument("client")
    provision.add_argument("actor")
    provision.add_argument("role", choices=("client", "reviewer", "worker"))
    args = parser.parse_args()
    try:
        key = base64.b64decode(os.environ.get("COMPTAFLOW_STORAGE_KEY", ""), validate=True)
    except binascii.Error:
        parser.error("COMPTAFLOW_STORAGE_KEY must be a base64-encoded 256-bit key")
    if len(key) != 32:
        parser.error("COMPTAFLOW_STORAGE_KEY must be a base64-encoded 256-bit key")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    workflow = Workflow(args.db, key)
    if args.mode == "check":
        with workflow._transaction() as db:
            case = db.execute("SELECT * FROM cases LIMIT 1").fetchone()
            if case is not None:
                workflow._request(case)
        print("Storage and agent dependencies are ready.")
        return
    if args.mode == "provision":
        print(workflow.provision(client_id=args.client, actor=args.actor, role=args.role))
        return
    with make_server("127.0.0.1", args.port, make_app(workflow), server_class=WorkspaceServer) as server:
        print(f"ComptaFlow workspace at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
