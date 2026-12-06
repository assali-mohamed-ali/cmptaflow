"""Check the pinned ComptaFlow demo prerequisites with synthetic data."""

import argparse
import json
import os
import platform
import re
import subprocess
import tomllib
from decimal import InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.accounting import CHART, POLICY_VERSION, post_invoice
from app.contracts import Direction, Totals, decimal_from_wire


ROOT = Path(__file__).resolve().parents[1]
OLLAMA = "http://127.0.0.1:11434"
GROQ = "https://api.groq.com/openai/v1/chat/completions"
EXPECTED = {"invoice_id": "DEMO-001", "currency": "TND", "total": "3570.000"}
SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "string"} for key in EXPECTED},
    "required": list(EXPECTED),
    "additionalProperties": False,
}
MESSAGES = [{
    "role": "user",
    "content": (
        "Return the invoice_id, currency, and total as strings for this fictional "
        "invoice: DEMO-001, TND, 3570.000. Preserve all three decimal places."
    ),
}]


class ProbeError(Exception):
    """A failed check whose message can be printed without provider data."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, timeout, body=None, *, api_key=None):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    # Keep loopback traffic off environment proxies and never follow redirects.
    opener = build_opener(NoRedirect()) if api_key else build_opener(
        NoRedirect(), ProxyHandler({})
    )
    with opener.open(Request(url, payload, headers), timeout=timeout) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise ProbeError("Provider response must be a JSON object.")
    return result


def check_chart(config):
    oracle = json.loads((ROOT / config["ledger_fixture"]).read_text(encoding="utf-8"))
    if (
        oracle["currency"] != EXPECTED["currency"]
        or oracle["policy"] != config["accounting_policy"]
        or POLICY_VERSION != config["accounting_policy"]
    ):
        raise ProbeError("The ledger oracle does not match the pinned demo policy.")
    postings = []
    for invoice in oracle["invoices"]:
        if invoice["disposition"] != "post":
            continue
        totals = Totals(*(decimal_from_wire(invoice[field]) for field in ("net", "vat", "gross")))
        entries = post_invoice(invoice["id"], Direction(invoice["direction"]), totals, ("demo",))
        postings.extend(
            [entry.invoice_token, entry.account_code, entry.debit, entry.credit] for entry in entries
        )
    if postings != oracle["expected_postings"] or {row[1] for row in postings} != set(CHART):
        raise ProbeError("The accounting chart or its postings differ from the ledger oracle.")


def check_output(content):
    if json.loads(content) != EXPECTED:
        raise ProbeError("Structured output did not match the synthetic invoice.")


def probe_local(config):
    check_chart(config)
    local = config["ollama"]
    version = request_json(f"{OLLAMA}/api/version", 5)["version"]
    if version != local["version"]:
        raise ProbeError(f"Expected Ollama {local['version']}.")
    models = request_json(f"{OLLAMA}/api/tags", 5)["models"]
    if not any(model["name"] == local["model"] and model["digest"] == local["digest"]
               for model in models):
        raise ProbeError("The installed Ollama model does not match the pinned digest.")
    result = request_json(f"{OLLAMA}/api/chat", local["timeout_seconds"], {
        "model": local["model"],
        "messages": MESSAGES,
        "format": SCHEMA,
        "stream": False,
        "options": {"temperature": 0, "num_predict": 128},
    })
    if result.get("done") is not True or result.get("done_reason") != "stop":
        raise ProbeError("Ollama did not complete the structured response.")
    check_output(result["message"]["content"])
    print("PASS: Ollama version, model digest, structured output, and demo chart.")


def probe_ocr(config):
    ocr = config["ocr"]
    executable = os.environ.get("TESSERACT_CMD") or "tesseract"
    version = subprocess.check_output(
        [executable, "--version"], stderr=subprocess.PIPE, text=True, timeout=10
    ).splitlines()[0]
    match = re.match(r"tesseract v?(\d+\.\d+\.\d+)(?=$|[-+.\s])", version)
    if not match or match[1] != ocr["version"]:
        raise ProbeError(f"Expected Tesseract {ocr['version']}.")
    languages = subprocess.check_output(
        [executable, "--list-langs"], stderr=subprocess.PIPE, text=True, timeout=10
    ).splitlines()
    missing = set(ocr["languages"]).difference(line.strip() for line in languages)
    if missing:
        raise ProbeError(f"Missing OCR language packs: {', '.join(sorted(missing))}.")
    # A blank synthetic image is enough to check that each pack can initialize.
    image = b"P5\n64 64\n255\n" + b"\xff" * (64 * 64)
    for language in ocr["languages"]:
        run = subprocess.run(
            [executable, "stdin", "stdout", "-l", language, "--psm", "6"],
            input=image, capture_output=True, timeout=10,
        )
        if run.returncode != 0:
            raise ProbeError(f"Tesseract could not load and run the {language} pack.")
    print(f"PASS: Tesseract {ocr['version']} with {', '.join(ocr['languages'])}.")


def cloud_payload(config):
    return {
        "model": config["cloud"]["model"],
        "messages": MESSAGES,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "demo_invoice", "strict": True, "schema": SCHEMA},
        },
        "reasoning_effort": "low",
        "max_completion_tokens": 512,
    }


def preview_cloud(config):
    print(json.dumps(cloud_payload(config)))


def probe_cloud(config):
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise ProbeError("Set GROQ_API_KEY to run the live synthetic cloud probe.")
    cloud = config["cloud"]
    result = request_json(
        GROQ, cloud["timeout_seconds"], cloud_payload(config), api_key=api_key
    )
    choice = result["choices"][0]
    if result.get("model") != cloud["model"] or choice["finish_reason"] != "stop":
        raise ProbeError("The pinned cloud model did not complete the structured response.")
    check_output(choice["message"]["content"])
    print("PASS: live cloud access and synthetic structured output.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    probes = {
        "local": probe_local,
        "ocr": probe_ocr,
        "cloud-preview": preview_cloud,
        "cloud": probe_cloud,
    }
    parser.add_argument("check", choices=probes)
    check = parser.parse_args().check
    try:
        with (ROOT / "config/demo.toml").open("rb") as file:
            config = tomllib.load(file)
        supported = tuple(config["python_version"].split(".")[:2])
        if platform.python_version_tuple()[:2] != supported:
            raise ProbeError(f"Expected Python {'.'.join(supported)}.")
        probes[check](config)
    except ProbeError as error:
        parser.exit(1, f"FAIL: {error}\n")
    except HTTPError as error:
        parser.exit(1, f"FAIL: {check} provider returned HTTP {error.code}.\n")
    except FileNotFoundError:
        parser.exit(1, f"FAIL: {check} requires an executable or fixture that was not found.\n")
    except (URLError, TimeoutError, subprocess.SubprocessError):
        parser.exit(1, f"FAIL: {check} service or executable did not respond successfully.\n")
    except (OSError, ValueError, TypeError, KeyError, IndexError, InvalidOperation):
        parser.exit(1, f"FAIL: {check} configuration, fixture, or response is invalid.\n")


if __name__ == "__main__":
    main()
