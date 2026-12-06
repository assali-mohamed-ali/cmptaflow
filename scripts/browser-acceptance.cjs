const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");

async function main() {
  const browser = await chromium.launch({executablePath: process.env.DEMO_BROWSER});
  try {
    const page = await browser.newPage({acceptDownloads: true});
    await page.goto(process.env.DEMO_URL);
    await page.getByLabel("Session token").fill(process.env.DEMO_REVIEWER);
    await page.getByRole("button", {name: "Open workspace"}).click();
    await page.getByLabel("Client request").fill("Investigate suspicious invoices and generate a December Excel accounting report");
    await page.getByLabel("Reporting month").fill("2026-12");
    await page.getByLabel("Interpret the request with local Ollama").check();
    await page.getByRole("button", {name: "Create case"}).click();
    await page.getByText("Missing invoice roles: purchase, sale").waitFor();
    const resume = async () => {
      const response = page.waitForResponse((item) => item.request().method() === "POST" && new URL(item.url()).pathname.endsWith("/agent"));
      await page.getByRole("button", {name: "Run or resume coordinator"}).click();
      const result = await response;
      const body = await result.json();
      if (!result.ok() || body.error) throw new Error("Coordinator: " + JSON.stringify(body.error));
      console.log("Coordinator stage " + body.stage + " · " + (body.pending || "finished"));
    };
    const wait = (gate) => page.getByText("Waiting for " + gate, {exact: true}).waitFor({timeout: 20000});
    await resume();
    await page.getByText(/Waiting for (missing documents|invoice verification)/).waitFor();
    console.log("PASS: live coordinator interrupted at incomplete intake");

    async function upload(role, fixture, selected) {
      await page.getByLabel("Document role").selectOption(role);
      await page.getByLabel("Let Ollama select the extraction tool").check();
      await page.getByLabel("Invoice file").setInputFiles(fixture);
      await page.getByRole("button", {name: "Attach invoice"}).click();
      await page.getByText("Selected extraction tool: " + selected).waitFor();
      console.log("PASS: Ollama selected " + selected + " through the browser upload");
    }
    await upload("purchase", path.resolve(process.env.DEMO_FIXTURES, "scan-purchase.pdf"), "extract_pdf");
    await upload("sale", path.resolve("fixtures/sale-invoice.json"), "parse_json");
    await resume();
    await wait("invoice verification");
    for (const role of ["purchase", "sale"]) {
      await page.locator(".invoice").filter({hasText: role}).getByRole("button", {name: "Review source"}).click();
      await page.getByRole("button", {name: "Approve this revision"}).click();
      await page.locator(".invoice").filter({hasText: role}).getByText("revision 1 · verified", {exact: false}).waitFor();
    }
    await resume();
    await wait("privacy approval");
    await page.getByRole("button", {name: "Approve this projection"}).click();
    await page.getByRole("button", {name: "Prepare model request"}).waitFor();
    await resume();
    await wait("model and restoration approval");
    await page.getByLabel("Invoice reference", {exact: true}).check();
    await page.getByRole("button", {name: "Approve this model request"}).click();
    await page.getByRole("button", {name: "Send approved request"}).waitFor();
    await resume();
    await wait("report approval");
    await page.getByRole("button", {name: "Approve workbook"}).click();
    await page.getByRole("button", {name: "Release this exact workbook"}).waitFor();
    await resume();
    await wait("exact workbook release");
    await page.getByRole("button", {name: "Release this exact workbook"}).click();
    const downloading = page.waitForEvent("download");
    await page.getByRole("button", {name: "Download Excel workbook"}).click();
    const workbook = await downloading;
    assert.equal(workbook.suggestedFilename(), "comptaflow.xlsx");
    await workbook.saveAs(path.resolve(process.env.DEMO_SCRATCH, "agent-rehearsal.xlsx"));
    console.log("PASS: browser coordinator with simulated reviewer clicks reached approved XLSX download");

    await page.getByLabel("Client request").fill("Review invoices with low-confidence source fields");
    await page.getByLabel("Reporting month").fill("2026-12");
    await page.getByRole("button", {name: "Create case"}).click();
    await page.getByText("Missing invoice roles: purchase, sale").waitFor();
    await upload("sale", path.resolve(process.env.DEMO_FIXTURES, "image-sale.jpg"), "extract_image");
    await page.getByRole("button", {name: "Review source"}).click();
    await page.getByLabel("Field path").fill("/totals/net");
    await page.getByRole("button", {name: "Ask local model for a source candidate"}).click();
    await page.getByText(/Local model candidate: 200\.000.*verify against the source/).waitFor();
    await page.getByText("revision 1 · awaiting review", {exact: false}).waitFor();
    assert.equal(await page.getByLabel("New value").inputValue(), "");
    console.log("PASS: live OCR uncertainty produced an evidence-linked Ollama candidate without editing the invoice");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
