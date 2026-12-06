const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const {chromium} = require("playwright-core");

async function main() {
  const browser = await chromium.launch({executablePath: process.env.DEMO_BROWSER});
  try {
    const page = await browser.newPage({acceptDownloads: true});
    page.setDefaultTimeout(55000);
    page.on("pageerror", error => console.error("Workspace JS:", error));
    await page.goto(process.env.DEMO_URL);
    await page.locator("#token").fill(process.env.DEMO_EXPERT);
    await page.locator("#login button:not(#logout)").click();
    await page.locator("#companyForm input").fill("Société de validation");
    await page.locator("#companyForm button").click();
    await page.locator("#companyList option").nth(1).waitFor({state: "attached"});
    const gate = async (value) => {
      try {
        await page.locator(`#agentStatus[data-gate="${value}"]`).waitFor({timeout: value === "missing_documents" ? 140000 : 55000});
      } catch (error) {
        console.error("Expected gate:", value, "Current:", await page.locator("#agentStatus").textContent(),
          "Error:", await page.locator("#status").textContent(), "Findings:", await page.locator("#findings").textContent());
        throw error;
      }
    };
    const stage = async (value) => {
      try {
        await page.locator(`#agentStatus[data-stage="${value}"][data-gate=""]`).waitFor({timeout: 25000});
      } catch (error) {
        console.error("Expected stage:", value, "Current:", await page.locator("#agentStatus").textContent(),
          "Error:", await page.locator("#status").textContent(), "Findings:", await page.locator("#findings").textContent());
        throw error;
      }
    };
    const create = async (instruction) => {
      await page.locator("#create textarea").fill(instruction);
      await page.locator("#create input[type=month]").fill("2026-12");
      await page.locator("#create button").click();
      await gate("missing_documents");
    };
    const upload = async (role, fixture, tool) => {
      await page.locator("#upload select").selectOption(role);
      await page.locator("#upload input[type=file]").setInputFiles(fixture);
      const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/documents"));
      await page.locator("#upload button").click();
      const result = await response;
      assert.equal(result.ok(), true, await page.locator("#uploadResults").textContent());
      await page.locator("#uploadResults li").filter({hasText: tool}).waitFor();
      await page.locator("#upload button:enabled").waitFor({state: "attached"});
    };
    const approve = async (role) => {
      const invoice = page.locator(`.invoice[data-direction="${role}"][data-verified=false]`).first();
      await invoice.locator("button").click();
      const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/approve"));
      await page.locator("#approve").click();
      assert.ok((await response).ok());
      await page.locator("#reviewPanel").waitFor({state: "hidden"});
      await page.locator("#agentForm button:enabled").waitFor({state: "attached"});
    };
    const dispose = async () => {
      await page.locator("#fraudPanel").waitFor();
      while (await page.locator("#findings form").count()) {
        const form = page.locator("#findings form").first();
        const rule = await form.locator("..").getAttribute("data-rule");
        await form.locator("select").selectOption(rule === "bank_change" || rule === "near_duplicate" ? "dismiss" : "exclude");
        await form.locator("input").fill("Contrôle des pièces synthétiques");
        const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/disposition"));
        await form.locator("button").click();
        assert.ok((await response).ok());
        await page.locator("#agentForm button:enabled").waitFor({state: "attached"});
        await page.waitForFunction((rule) => !document.querySelector(`[data-rule="${rule}"] form`), rule);
      }
    };

    await create("Analyse ces factures, détecte les opérations suspectes et prépare le classeur comptable de décembre.");
    const scanned = path.resolve(process.env.DEMO_FIXTURES, "scan-purchase.pdf");
    const malformed = {name: "illisible.pdf", mimeType: "application/pdf", buffer: Buffer.from("malformed synthetic")};
    await upload("purchase", [{name: "achat.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(scanned)}, malformed, {name: "duplication.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(path.resolve(process.env.DEMO_FIXTURES, "native-purchase.pdf"))}], "extract_pdf");
    await page.locator("#uploadResults li").nth(2).waitFor();
    assert.equal(await page.locator("#uploadResults li").filter({hasText: "extract_pdf"}).count(), 2);
    await upload("sale", path.resolve("fixtures/sale-invoice.json"), "parse_json");
    await gate("invoice_verification");
    await approve("purchase");
    await approve("purchase");
    await approve("sale");
    await gate("fraud_dispositions");
    await page.locator('#findings [data-rule="duplicate"]').waitFor();
    await dispose();
    await gate("privacy_approval");
    await page.locator("#approvePrivacy").click();
    await gate("model_and_restoration_approval");
    await page.locator("[name=restore][value=reference]").check();
    await page.locator("#approveAnalysis button").click();
    await gate("report_approval");
    await page.locator("#approveWorkbook").click();
    await gate("exact_workbook_release");
    await page.locator("#releaseWorkbook").click();
    const downloading = page.waitForEvent("download");
    await page.locator("#downloadWorkbook").click();
    await (await downloading).saveAs(path.resolve(process.env.DEMO_SCRATCH, "agent-rehearsal.xlsx"));
    await stage("released");
    const reportCase = await page.locator("#caseList").inputValue();
    console.log("PASS A/D: real Ollama classification, routing, missing-document pause and approved accounting download");

    await create("Vérifie les informations de cette facture.");
    await upload("sale", path.resolve(process.env.DEMO_FIXTURES, "image-sale.jpg"), "extract_image");
    await gate("invoice_verification");
    await page.locator(".invoice button").click();
    await page.locator("#correction [name=field]").fill("/totals/net");
    await page.locator("#suggestCorrection").click();
    await page.locator("#candidate").filter({hasText: /200\.000.*preuve/i}).waitFor();
    assert.equal(await page.locator("#correction [name=value]").inputValue(), "");
    await page.locator("#approve").click();
    await stage("verified");
    assert.equal(await page.locator("#workbookPanel").isVisible(), false);
    console.log("PASS B: evidence-linked Ollama suggestion and single-invoice review completed without a report");

    const seed = JSON.parse(fs.readFileSync("fixtures/purchase-invoice.json", "utf8"));
    const fixture = (bank, date, reference) => ({
      name: "rib-synthetique.json", mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify({...seed, issued_on: date, reference,
        supplier: {...seed.supplier, bank_account: bank}})),
    });
    await create("Vérifie les informations de cette facture.");
    await upload("purchase", fixture("RIB-SYNTHETIQUE-ANCIEN", "2026-11-01", "ARCHIVE-01"), "parse_json");
    await gate("invoice_verification");
    await approve("purchase");
    await stage("verified");

    await create("Recherche les doublons et les changements suspects de RIB.");
    await upload("purchase", fixture("RIB-SYNTHETIQUE-NOUVEAU", "2026-12-03", "ARCHIVE-01"), "parse_json");
    await gate("invoice_verification");
    await approve("purchase");
    await gate("fraud_dispositions");
    await page.locator('#findings [data-rule="bank_change"]').waitFor();
    await page.locator('#findings [data-rule="duplicate"]').waitFor();
    await dispose();
    await stage("fraud_complete");
    assert.equal(await page.locator("#privacyPanel").isVisible(), false);
    assert.equal(await page.locator("#workbookPanel").isVisible(), false);
    console.log("PASS C: fraud-only request reached expert fraud review without inference dispatch or workbook");

    await page.locator("#companyForm input").fill("Société de contrôle des formats");
    await page.locator("#companyForm button").click();
    await page.locator("#companyList option").nth(2).waitFor({state: "attached"});
    await create("Vérifie les informations de cette facture.");
    for (const [role, directory, fixtureName, parser] of [
      ["purchase", ".", "fixtures/purchase-invoice.json", "parse_json"],
      ["purchase", ".", "fixtures/purchase-invoice-cf.xml", "parse_xml"],
      ["sale", ".", "fixtures/ubl-invoice.xml", "parse_xml"],
      ["sale", ".", "fixtures/cii-invoice.xml", "parse_xml"],
      ["purchase", process.env.DEMO_FIXTURES, "native-purchase.pdf", "extract_pdf"],
      ["purchase", process.env.DEMO_FIXTURES, "scan-purchase.pdf", "extract_pdf"],
      ["purchase", process.env.DEMO_FIXTURES, "image-purchase.png", "extract_image"],
      ["sale", process.env.DEMO_FIXTURES, "image-sale.jpg", "extract_image"],
    ]) {
      await upload(role, path.resolve(directory, fixtureName), parser);
    }
    assert.equal(await page.locator(".invoice").count(), 8);
    const independent = await browser.newPage();
    await independent.goto(process.env.DEMO_URL);
    await independent.locator("#token").fill(process.env.DEMO_OTHER_EXPERT);
    await independent.locator("#login button:not(#logout)").click();
    await independent.locator("#intake").waitFor();
    assert.equal(await independent.locator("#caseList option").count(), 1);
    for (const path of [`/api/cases/${reportCase}`, `/api/cases/${reportCase}/workbook/download`]) {
      const denied = await independent.request.get(new URL(path, process.env.DEMO_URL).href, {
        headers: {Authorization: "Bearer " + process.env.DEMO_OTHER_EXPERT},
      });
      assert.equal(denied.status(), 403);
    }
    console.log("PASS E: all eight variants reached review and the other expert could not read or download the report");

  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
