"""Rehearse the local coordinator with an isolated synthetic database."""

import argparse
from hashlib import sha256
from io import BytesIO
from PIL import Image
from app.document_formats import preview_page
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from wsgiref.simple_server import WSGIRequestHandler, make_server

from openpyxl import load_workbook

from app.reports import SHEETS
from app.web import WorkspaceServer, make_app
from app.workflow import Workflow
from scripts.render_invoice_fixtures import generate


class QuietRequests(WSGIRequestHandler):
    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True, help="Chrome or Chromium executable")
    parser.add_argument("--output", type=Path, default=Path("data/browser-acceptance"))
    parser.add_argument("--screenshots", type=Path, help="Save screenshots from the isolated synthetic rehearsal")
    parser.add_argument("--accessibility", action="store_true", help="Run axe-core checks in Chromium")
    args = parser.parse_args()
    screenshot_settings = {"DEMO_ACCESSIBILITY": "1" if args.accessibility else "0"}
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
        screenshot_settings["DEMO_SCREENSHOTS"] = str(args.screenshots.resolve())
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as directory:
        scratch = Path(directory)
        generate(scratch / "fixtures")
        workflow = Workflow(scratch / "acceptance.sqlite", os.urandom(32))
        expert = workflow.provision(workspace="synthetic-demo", actor="synthetic expert")
        other = workflow.provision(workspace="separate-firm", actor="separate expert")
        with make_server("127.0.0.1", 0, make_app(workflow, local_token=expert), WorkspaceServer, QuietRequests) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(
                    ["node", str(Path(__file__).with_name("browser-acceptance.cjs").resolve())],
                    env=os.environ | screenshot_settings | {
                        "DEMO_EXPERT": expert, "DEMO_OTHER_EXPERT": other, "DEMO_BROWSER": str(args.browser.resolve()),
                        "DEMO_URL": f"http://127.0.0.1:{server.server_port}",
                        "DEMO_SALE_PREVIEW_SHA": sha256(Image.open(BytesIO(preview_page(
                            (scratch / "fixtures/image-sale.jpg").read_bytes(), "image", 1))).convert("RGBA").tobytes()).hexdigest(),
                        "DEMO_SCRATCH": directory, "DEMO_FIXTURES": str(scratch / "fixtures"),
                    },
                    timeout=360, check=True,
                )
            finally:
                server.shutdown()
        workbook_file = scratch / "agent-rehearsal.xlsx"
        workbook = load_workbook(workbook_file, read_only=True)
        try:
            overview = dict(workbook["Overview"].values)
            if tuple(workbook.sheetnames) != SHEETS or (
                overview["total_debits"], overview["total_credits"], overview["invoice_profit"]
            ) != (357, 357, 100):
                raise ValueError("The downloaded report does not match the accounting oracle")
            invoice_rows = tuple(workbook["Verified invoices"].values)[1:]
            posted = {(net, vat, gross) for _, _, _, net, vat, gross, *_ in invoice_rows if net is not None}
            if len(invoice_rows) != 4 or sum(row[3] is None for row in invoice_rows) != 2 or posted != {(100, 19, 119), (200, 38, 238)} or not any(
                measure == "TVA nette TND" and value == 19
                for _, measure, value in tuple(workbook["Statements"].values)[1:]
            ):
                raise ValueError("The workbook amounts or net VAT do not match the accounting oracle")
            if any(cell.data_type == "f" for sheet in workbook for row in sheet for cell in row):
                raise ValueError("The downloaded report contains a formula")
        finally:
            workbook.close()
        workbook_file.replace(destination / workbook_file.name)
        print("Workbook verified against the synthetic TND oracle.", flush=True)


if __name__ == "__main__":
    main()
