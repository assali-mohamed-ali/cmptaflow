"""Loopback browser entry point for the demo case workspace."""

import argparse
import base64
import binascii
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from urllib.parse import parse_qs, unquote
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

from cryptography.exceptions import InvalidTag

from app import model_dispatch
from app.agent import Agent, AgentUnavailable, assess_intake, choose_parser
from app.ingestion import IntakeError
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


def _json_body(environ, *fields, limit=8192, optional=()):
    value = json.loads(_body(environ, limit))
    if type(value) is not dict or not set(fields) <= value.keys() <= set(fields) | set(optional):
        raise ValueError("Unexpected or missing request fields")
    return value


def _token(environ):
    scheme, _, token = environ.get("HTTP_AUTHORIZATION", "").partition(" ")
    if scheme != "Bearer" or not token:
        raise AccessDenied("Enter a valid session token")
    return token


def _api(workflow, environ, method, path):
    token = _token(environ)
    if method == "GET" and path == "/api/profile":
        return workflow.profile(token)
    if path == "/api/companies":
        if method == "GET":
            return workflow.list_companies(token)
        if method == "POST":
            return {"id": workflow.create_company(token, **_json_body(environ, "name"))}
    if path == "/api/cases":
        if method == "GET":
            return workflow.list_cases(token)
        if method == "POST":
            payload = _json_body(environ, "request", "period", "company_id")
            companies = workflow.list_companies(token)
            if not isinstance(payload["company_id"], str) or payload["company_id"] not in {row["id"] for row in companies}:
                raise AccessDenied("Company is unavailable")
            if environ.get("HTTP_X_AGENT_INTAKE") != "0":
                payload["assessed_intent"] = assess_intake(payload["request"], payload["period"])
            case_id = workflow.create_case(token, **payload)
            if "assessed_intent" in payload:
                workflow.audit_agent(token, case_id, run_id=str(uuid4()),
                                     tool="intent_" + payload["assessed_intent"], status="selected", input_version=1)
            return {"id": case_id}
    case_match = CASE_PATH.fullmatch(path)
    if case_match is None:
        raise LookupError("Route is unavailable")
    case_id, action = case_match.groups()
    if method == "GET" and action is None:
        return workflow.snapshot(token, case_id)
    if method == "POST" and action == "question":
        return workflow.ask(token, case_id, **_json_body(environ, "expected_version", "question"))
    if method == "POST" and action == "instruction":
        payload = _json_body(environ, "expected_version", "request")
        snapshot = workflow.snapshot(token, case_id)
        if snapshot["version"] != payload["expected_version"] or snapshot["state"] not in ("intake", "review"):
            raise Conflict("Refresh the dossier before clarifying the instruction")
        intent = assess_intake(payload["request"], snapshot["period"])
        return {"version": workflow.clarify(token, case_id, intent=intent, **payload)}
    if method == "GET" and action == "plan":
        snapshot = workflow.snapshot(token, case_id)
        return {"plan": snapshot["plan"], "tools": [asdict(tool) for tool in TOOLS.values()]}
    if method == "GET" and action == "agent":
        return Agent(workflow).status(token, case_id)
    if method == "POST" and action == "agent":
        return Agent(workflow).advance(token, case_id, **_json_body(environ, "expected_version", "provider"))
    if method == "GET" and action == "artifacts/extracted":
        return workflow.extraction_dataset(token, case_id)
    if method == "GET" and action == "artifacts/fraud":
        return {"name": "fraud_report.json", "data": workflow.fraud_report(token, case_id)}
    if method == "GET" and action == "activity":
        params = parse_qs(environ.get("QUERY_STRING", ""), max_num_fields=1)
        after = params.get("after", ["0"])
        if len(after) != 1 or not re.fullmatch(r"[0-9]{1,18}", after[0]):
            raise ValueError("Invalid activity cursor")
        return workflow.activity(token, case_id, after=int(after[0]))
    if method == "GET" and action == "audit":
        return workflow.audit(token, case_id)
    if method == "GET" and action == "fraud":
        return workflow.fraud_report(token, case_id)
    if method == "GET" and action == "fraud/comparison":
        params = parse_qs(environ.get("QUERY_STRING", ""), max_num_fields=3)
        finding_ids = params.get("finding", [])
        if len(finding_ids) != 1 or len(finding_ids[0]) > 150:
            raise ValueError("Select one finding")
        return workflow.fraud_comparison(token, case_id, finding_ids[0])
    if method == "GET" and action == "privacy":
        return workflow.privacy_preview(token, case_id)
    if method == "GET" and action == "analysis":
        return workflow.analysis_preview(token, case_id)
    if method == "GET" and action == "workbook":
        return workflow.workbook_preview(token, case_id)
    if method == "POST" and action == "workbook/sheet":
        return workflow.workbook_sheet(token, case_id, **_json_body(environ, "digest", "sheet", "page", "size", "query"))
    if method == "GET" and action == "workbook/download":
        return workflow.download_workbook(token, case_id)
    page_match = PAGE_PATH.fullmatch(action or "")
    if method == "GET" and page_match is not None:
        invoice_id, number = page_match.groups()
        query = parse_qs(environ.get("QUERY_STRING", ""), max_num_fields=3, keep_blank_values=True)
        binding = None
        if query:
            keys = ("document", "source", "revision")
            if set(query) != set(keys) or any(len(query[k]) != 1 for k in keys):
                raise ValueError("Invalid document context")
            binding = tuple(query[k][0] for k in keys)
        return workflow.invoice_page(token, case_id, invoice_id, int(number), binding)
    if method == "POST" and action == "reference-history":
        return workflow.import_reference_history(token,case_id,expected_version=int(environ.get("HTTP_X_CASE_VERSION","0")),body=_body(environ,1024*1024))
    if method == "POST" and action == "intake/register":
        return workflow.register_intake(token, case_id, **_json_body(environ, "expected_version", "files", limit=1024 * 1024))
    manual_page = re.fullmatch(r"intake/([0-9a-f-]{36})/preview/([1-9][0-9]?)", action or "")
    if method == "GET" and manual_page:
        return workflow.manual_intake_page(token,case_id,manual_page[1],int(manual_page[2]))
    intake = re.fullmatch(r"intake/([0-9a-f-]{36})/(source|retry|exclude|manual)", action or "")
    if intake:
        file_id, operation = intake.groups()
        if method == "GET" and operation == "source":
            return workflow.intake_source(token, case_id, file_id)
        if method == "GET" and operation == "manual":
            return workflow.manual_intake_info(token,case_id,file_id)
        if method == "POST" and operation == "manual":
            return workflow.manual_intake(token,case_id,file_id,**_json_body(environ,"expected_version","source_digest","data",limit=1024*1024))
        if method == "POST" and operation == "exclude":
            return {"version": workflow.exclude_intake(token, case_id, file_id, **_json_body(environ,"expected_version",optional=("reason",)))}
        if method == "POST" and operation == "retry":
            version = int(environ.get("HTTP_X_CASE_VERSION","0"))
            size = int(environ.get("CONTENT_LENGTH") or "0")
            body = _body(environ, MAX_DOCUMENT_BYTES) if size else None
            name = environ.get("HTTP_X_DOCUMENT_NAME")
            body, meta, version = workflow.prepare_intake_source(token,case_id,file_id,expected_version=version,body=body,
                                      filename=unquote(name,errors="strict") if name else None)
            run_id, detected, selected = str(uuid4()), None, None
            tool = "inspect_file"
            def trace(name, status):
                workflow.audit_agent(token,case_id,run_id=run_id,tool=name,status=status,input_version=version)
            try:
                trace(tool,"started")
                detected = _format(body)
                trace(tool,"completed")
                kind = "image" if detected in ("png","jpeg") else detected
                from app.agent import PARSERS
                tool = "select_parser"
                if environ.get("HTTP_X_AGENT_ROUTING") != "0":
                    trace(tool,"started")
                    selected = choose_parser(kind,kind)
                    trace(tool,"completed")
                tool = PARSERS[kind]
                trace(tool,"started")
                invoice_id = workflow.upload_document(token,case_id,expected_version=version,body=body,role=meta["role"],
                                 kind=kind,filename=meta["filename"],intake_id=file_id)
            except (IntakeError, AgentUnavailable, ValueError) as error:
                if isinstance(error, Conflict) and str(error) != "This document is already attached to the case":
                    raise
                trace(tool,"rejected")
                message = str(error)
                if message == "This document is already attached to the case":
                    message = "Ce fichier est identique à une pièce déjà importée."
                elif message.startswith("Supported sources"):
                    message = "Format non reconnu ou fichier endommagé."
                elif "Tesseract could not read" in message:
                    message = "Le moteur OCR n’a pas pu lire cette pièce avec les langues configurées."
                elif "PDF could not be decoded" in message:
                    message = "Le document PDF ne peut pas être décodé."
                elif "image could not be decoded" in message:
                    message = "L’image ne peut pas être décodée."
                elif "no invoice" in message.lower() or "aucune ligne" in message.lower():
                    message = "Aucune ligne de facture exploitable n’a été détectée."
                elif "unencrypted PDF" in message:
                    message = "Le PDF est protégé, invalide ou dépasse le nombre de pages autorisé."
                elif isinstance(error,AgentUnavailable):
                    message = "L’agent local n’a pas pu sélectionner un outil d’extraction."
                version = workflow.fail_intake(token,case_id,file_id,expected_version=version,reason=message,detected=detected)
                return {"status":"failed","version":version,"reason":message,"format":detected}
            trace(tool,"completed")
            return {"status":"extracted","id":invoice_id,"agent_tool":selected,"format":detected,"bytes":len(body),"version":version+1}
    if method == "POST" and action == "documents":
        version = int(environ.get("HTTP_X_CASE_VERSION", "0"))
        role = environ.get("HTTP_X_DOCUMENT_ROLE")
        body = _body(environ, MAX_DOCUMENT_BYTES)
        current = workflow.snapshot(token, case_id)
        if current["version"] != version or current["state"] not in ("intake", "review"):
            raise Conflict("Actualisez le dossier avant d'assigner un outil d'extraction.")
        detected = _format(body)
        kind = "image" if detected in ("png", "jpeg") else detected
        selected = None
        run_id = str(uuid4())
        from app.agent import PARSERS
        tool = PARSERS[kind]
        def trace(name, status):
            workflow.audit_agent(token, case_id, run_id=run_id, tool=name,
                                 status=status, input_version=version)
        if environ.get("HTTP_X_AGENT_ROUTING") != "0":
            trace("select_parser", "started")
            try:
                selected = choose_parser(kind, kind)
            except Exception:
                trace("select_parser", "rejected")
                raise
            trace("select_parser", "completed")
            trace(tool, "selected")
        header = environ.get("HTTP_X_DOCUMENT_NAME")
        trace(tool, "started")
        try:
            invoice_id = workflow.upload_document(
                token, case_id, expected_version=version, body=body, role=role, kind=kind,
                filename=unquote(header, errors="strict") if header is not None else None,
            )
        except Exception:
            trace(tool, "rejected")
            raise
        trace(tool, "completed")
        return {"id": invoice_id, "agent_tool": selected, "format": detected, "bytes": len(body)}
    if method == "POST" and action == "verify":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.complete_verification(token, case_id, **payload)}
    if method == "POST" and action == "fraud":
        payload = _json_body(environ, "expected_version")
        return {"version": workflow.screen_fraud(token, case_id, **payload)}
    if method == "POST" and action == "fraud/invoice-decision":
        payload = _json_body(environ, "expected_version", "invoice_id", "decision")
        return {"version": workflow.decide_flagged_invoice(token, case_id, **payload)}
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
        payload = _json_body(environ, "expected_version", "mode", optional=("pseudonymize",))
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


def readiness(workflow):
    checks = {"storage": False, "ocr": False, "local_model": False}
    try:
        with workflow._transaction() as db:
            db.execute("SELECT 1").fetchone()
        checks["storage"] = True
    except sqlite3.Error:
        pass
    try:
        langs = subprocess.run(
            [os.environ.get("TESSERACT_CMD") or "tesseract", "--list-langs"],
            capture_output=True, timeout=3, check=True,
        ).stdout.splitlines()
        checks["ocr"] = {b"eng", b"fra", b"ara"}.issubset(langs) and all(
            shutil.which(binary) for binary in ("pdfinfo", "pdftotext", "pdftocairo")
        )
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        config = model_dispatch.load_config()["ollama"]
        opener = build_opener(model_dispatch._NoRedirect(), ProxyHandler({}))
        with opener.open("http://127.0.0.1:11434/api/tags", timeout=3) as result:
            models = json.load(result)["models"]
        checks["local_model"] = any(
            (model["name"], model["digest"]) == (config["model"], config["digest"]) for model in models
        )
    except (OSError, ValueError, TypeError, KeyError):
        pass
    checks["agent"] = all(checks.values())
    checks["cloud"] = "configured_unverified" if os.environ.get("GROQ_API_KEY") else "disabled"
    return checks


def make_app(workflow, *, local_token=None):
    # Automatic access is exclusively for a trusted, single-user loopback installation.
    # A different origin, remote peer or DNS-rebinding Host cannot obtain the session.
    if local_token is not None:
        workflow.profile(local_token)

    def local_session(environ):
        if local_token is None:
            raise LookupError("Automatic local session is disabled")
        host = environ.get("HTTP_HOST", "")
        port = environ.get("SERVER_PORT", "")
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == "80":
            allowed_hosts.update(("127.0.0.1", "localhost"))
        if (environ.get("REMOTE_ADDR") != "127.0.0.1"
                or host not in allowed_hosts
                or environ.get("HTTP_ORIGIN") != "http://" + host
                or environ.get("HTTP_SEC_FETCH_SITE") != "same-origin"
                or environ.get("HTTP_X_COMPTAFLOW_LOCAL") != "1"):
            raise AccessDenied("Automatic access requires the local ComptaFlow browser")
        workflow.profile(local_token)
        return {"token": local_token}

    def application(environ, start_response):
        method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]
        status = "200 OK"
        content_type = "application/json; charset=utf-8"
        download = []
        try:
            if method == "GET" and path == "/health":
                body = b'{"status":"alive"}'
            elif method == "GET" and path == "/health/readiness":
                checks = readiness(workflow)
                if not checks["agent"]:
                    status = "503 Service Unavailable"
                body = json.dumps(checks).encode()
            elif method == "POST" and path == "/api/local-session":
                body = json.dumps(local_session(environ)).encode()
            elif method == "GET" and path == "/":
                body = (ASSETS / "index.html").read_bytes()
                content_type = "text/html; charset=utf-8"
            elif method == "GET" and path in ("/workspace.js", "/workspace-ui.js", "/workspace.css"):
                body = (ASSETS / path[1:]).read_bytes()
                content_type = ("text/css" if path.endswith(".css") else "text/javascript") + "; charset=utf-8"
            else:
                result = _api(workflow, environ, method, path)
                if isinstance(result, bytes):
                    body = result
                    if path.endswith("/workbook/download"):
                        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        download = [("Content-Disposition", 'attachment; filename="comptaflow.xlsx"')]
                    elif re.search(r"/intake/[0-9a-f-]{36}/source$",path):
                        content_type = "application/octet-stream"
                        download = [("Content-Disposition", 'attachment; filename="piece-originale"')]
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
            ("Content-Security-Policy", "default-src 'none'; connect-src 'self'; img-src blob:; script-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),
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
    serve.add_argument("--pid-file", type=Path)
    serve.add_argument("--require-token", action="store_true", help="Require explicit expert login instead of local automatic access")
    provision = modes.add_parser("provision")
    provision.add_argument("workspace")
    provision.add_argument("actor")
    adopt = modes.add_parser("adopt-legacy")
    adopt.add_argument("workspace")
    adopt.add_argument("expert")
    adopt.add_argument("company_id")
    adopt.add_argument("case_id")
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
        print("Storage is readable.")
        return
    if args.mode == "provision":
        print(workflow.provision(workspace=args.workspace, actor=args.actor))
        return
    if args.mode == "adopt-legacy":
        workflow.adopt_legacy_dossier(
            workspace=args.workspace, expert=args.expert, company_id=args.company_id, case_id=args.case_id,
        )
        print("Legacy dossier assigned to the authorized company.")
        return
    local_token = None
    if not args.require_token:
        local_token = os.environ.get("COMPTAFLOW_LOCAL_EXPERT_TOKEN")
        if local_token:
            workflow.profile(local_token)
        else:
            try:
                local_token = workflow.local_expert_session(
                    workspace=os.environ.get("COMPTAFLOW_LOCAL_WORKSPACE"),
                    actor=os.environ.get("COMPTAFLOW_LOCAL_EXPERT"),
                )
            except Conflict:
                print("Multiple experts: configure COMPTAFLOW_LOCAL_WORKSPACE and COMPTAFLOW_LOCAL_EXPERT, then restart. Automatic access disabled.", flush=True)
            except (AccessDenied, ValueError) as error:
                parser.error(str(error))
    with make_server("127.0.0.1", args.port, make_app(workflow, local_token=local_token), server_class=WorkspaceServer) as server:
        print(f"ComptaFlow workspace at http://127.0.0.1:{server.server_port}", flush=True)
        if args.pid_file:
            args.pid_file.write_text(str(os.getpid()), encoding="ascii")
        server.serve_forever()


if __name__ == "__main__":
    main()
