const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const {chromium} = require("playwright-core");

async function main() {
  const browser = await chromium.launch({executablePath: process.env.DEMO_BROWSER});
  try {
    const page = await browser.newPage({acceptDownloads: true, viewport: {width: 1440, height: 900}});
    page.setDefaultTimeout(55000);
    page.on("pageerror", error => console.error("Workspace JS:", error));
    const screenshots = process.env.DEMO_SCREENSHOTS;
    const axe = process.env.DEMO_ACCESSIBILITY === "1" ? require("axe-core") : null;
    const started = performance.now();
    const timings = {};
    const checks = new Set();
    const accessibility = async (name) => {
      if (!axe || checks.has(name)) return;
      checks.add(name);
      await page.evaluate(axe.source);
      const violations = await page.evaluate(async () => (await window.axe.run({
        runOnly: {type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]},
      })).violations.map(({id, nodes}) => ({id, targets: nodes.map((node) => node.target)})));
      assert.deepEqual(violations, [], name + " accessibility violations");
    };
    const shot = async (name) => {
      if (screenshots) await page.screenshot({path: path.join(screenshots, name + ".png"), animations: "disabled"});
      if (["01-authentication", "02-dashboard", "04-create-dossier", "08-ocr-verification", "12-analysis-authorization", "15-workbook-preview", "18-mobile"].includes(name)) {
        await accessibility(name);
      }
    };
    const nav = async (view) => {
      const button = page.locator(`#navigation [data-route="${view}"]`);
      if (!(await button.isVisible())) await page.locator("#toggleNav").click();
      await button.click();
    };
    await page.goto(process.env.DEMO_URL);
    await shot("01-authentication");
    await page.locator("#token").fill("invalid-synthetic-token");
    await page.locator("#login button").click();
    await page.locator("#status").filter({hasText: "Jeton refusé"}).waitFor();
    await page.locator("#token").fill(process.env.DEMO_EXPERT);
    await page.locator("#login button:not(#logout)").click();
    await page.locator("#dashboard").waitFor();
    timings.loginSeconds = Math.round((performance.now() - started) / 100) / 10;
    await shot("02-dashboard");
    await nav("dossiers");
    await shot("03-dossiers");
    await page.locator("#newCase").click();
    await page.locator("#composer").waitFor();
    assert.equal(await page.locator("#createCase").isEnabled(), false);
    assert.equal(await page.locator("#initialProvider").isVisible(), false);
    await page.locator("#companyForm input").fill("Société de validation");
    await page.locator("#companyForm button").click();
    await page.locator("#companyList option").nth(1).waitFor({state: "attached"});
    const gate = async (value) => {
      try {
        await page.locator(`#agentStatus[data-gate="${value}"]`).waitFor({state: "attached", timeout: value === "missing_documents" ? 140000 : 55000});
      } catch (error) {
        console.error("Expected gate:", value, "Current:", await page.locator("#agentStatus").textContent(),
          "Error:", await page.locator("#status").textContent(), "Findings:", await page.locator("#findings").textContent());
        throw error;
      }
    };
    const stage = async (value) => {
      try {
        await page.locator(`#agentStatus[data-stage="${value}"][data-gate=""]`).waitFor({state: "attached", timeout: 25000});
      } catch (error) {
        console.error("Expected stage:", value, "Current:", await page.locator("#agentStatus").textContent(),
          "Error:", await page.locator("#status").textContent(), "Findings:", await page.locator("#findings").textContent());
        throw error;
      }
    };
    const create = async (instruction, preset = "#taskReport") => {
      await page.locator("#newCase").click();
      await page.locator(preset).click();
      assert.ok(await page.locator("#create textarea").inputValue());
      if (instruction) await page.locator("#create textarea").fill(instruction);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

      await page.locator("#create input[type=month]").fill("2026-12");
      await shot(preset === "#taskReport" ? "04-create-dossier" : "04-create-" + preset.slice(5).toLowerCase());
      await page.locator("#createCase").click();
      await gate("missing_documents");
      await page.locator("#composer").waitFor({state: "hidden"});
      assert.match(await page.locator("#nextAction").textContent(), /importez vos premières factures/);
      assert.equal(await page.locator("#upload button").isVisible(), true);
    };
    const upload = async (role, fixture, tool) => {
      await page.locator("#upload select").selectOption(role);
      await page.locator("#upload input[type=file]").setInputFiles(fixture);
      const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/documents"));
      await page.locator("#upload button").click();
      const result = await response;
      assert.equal(result.ok(), true, await page.locator("#uploadResults").textContent());
      await page.locator(`#uploadResults li[data-tool="${tool}"]`).last().waitFor();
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
        const id = await form.locator("..").getAttribute("data-finding");
        await form.locator("select").selectOption(rule === "bank_change" || rule === "near_duplicate" ? "dismiss" : "exclude");
        await form.locator("input").fill("Contrôle des pièces synthétiques");
        const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/disposition"));
        await form.locator("button").click();
        assert.ok((await response).ok());
        await page.locator("#agentForm button:enabled").waitFor({state: "attached"});
        await page.waitForFunction((id) => !document.querySelector(`[data-finding="${CSS.escape(id)}"] form`), id);
      }
    };

    await create("Analyse ces factures, détecte les opérations suspectes et prépare le classeur comptable de décembre.");
    await nav("assistant");
    await shot("05-assistant");
    await nav("documents");
    await shot("06-upload");
    const scanned = path.resolve(process.env.DEMO_FIXTURES, "scan-purchase.pdf");
    const malformed = {name: "illisible.pdf", mimeType: "application/pdf", buffer: Buffer.from("malformed synthetic")};
    await upload("purchase", [{name: "achat.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(scanned)}, malformed, {name: "duplication.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(path.resolve(process.env.DEMO_FIXTURES, "native-purchase.pdf"))}], "extract_pdf");
    await page.locator("#uploadResults li").nth(2).waitFor();
    assert.equal(await page.locator('#uploadResults li[data-tool="extract_pdf"]').count(), 2);
    const inconsistent = JSON.parse(fs.readFileSync("fixtures/sale-invoice.json", "utf8"));
    inconsistent.reference = "DEMO-ECART-TVA";
    inconsistent.totals.vat = "39.000";
    await upload("sale", path.resolve("fixtures/sale-invoice.json"), "parse_json");
    await upload("sale", {name: "ecart-tva.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(inconsistent))}, "parse_json");
    await gate("invoice_verification");
    await shot("07-documents");
    await approve("purchase");
    await approve("purchase");
    await approve("sale");
    await approve("sale");
    await gate("fraud_dispositions");
    await page.locator('#findings [data-rule="duplicate"]').waitFor();
    await page.locator('.finding[data-rule="vat"]').first().waitFor();
    assert.equal(await page.locator('.finding[data-rule="vat"]').first().locator('option[value="dismiss"]').count(), 0);
    await shot("09-fraud-overview");
    const comparison = page.locator('.finding[data-rule="duplicate"] details').last();
    await comparison.locator("summary").click();
    await comparison.locator("tbody tr").nth(1).waitFor();
    await shot("10-fraud-comparison");
    await dispose();
    await gate("privacy_approval");
    await shot("11-privacy");
    await page.locator("#approvePrivacy").click();
    await gate("model_and_restoration_approval");
    await shot("12-analysis-authorization");
    await page.locator("#approveAnalysis summary").click();
    await page.locator("[name=restore][value=reference]").check();
    await page.locator("#approveAnalysis button").click();
    await gate("report_approval");
    await nav("assistant");
    await page.locator("#assistantAnalysis").click();
    await page.locator("#analysisSummary").getByText("Réussie").waitFor();
    await shot("13-analysis-results");
    await nav("reports");
    await shot("14-accounting-report");
    assert.equal(await page.getByRole("tab").count(), 7);
    await page.getByRole("tab", {name: "Tableau de bord"}).focus();
    await page.keyboard.press("ArrowRight");
    await page.getByRole("tab", {name: "Factures vérifiées", selected: true}).waitFor();
    await shot("15-workbook-preview");
    await page.locator("#approveWorkbook").click();
    await gate("exact_workbook_release");
    await page.locator("#releaseWorkbook").click();
    await page.locator("#workbookPanel").waitFor();
    const downloading = page.waitForEvent("download");
    await page.locator("#downloadWorkbook").click();
    await (await downloading).saveAs(path.resolve(process.env.DEMO_SCRATCH, "agent-rehearsal.xlsx"));
    await stage("released");
    timings.reportSeconds = Math.round((performance.now() - started) / 100) / 10;
    const reportCase = await page.locator("#caseList").inputValue();
    await nav("audit");
    await page.locator("#audit tbody tr").first().waitFor();
    await shot("16-audit");
    await page.locator("#auditPages").getByRole("button", {name: "Suivant"}).click();
    await page.locator("#auditPages").getByRole("status").filter({hasText: /Page 2 sur/}).waitFor();
    await page.locator("#auditPages").getByRole("button", {name: "Précédent"}).click();
    await nav("settings");
    await page.getByText("État des services").waitFor();
    await shot("17-settings");
    await nav("dossiers");
    await page.locator("#caseSearch").fill("aucun dossier comme celui-ci");
    await page.getByText(/Aucun dossier ne correspond/).waitFor();
    await page.locator("#caseSearch").fill("Société de validation");
    await page.locator("#caseTable tbody tr").first().waitFor();
    for (const [width, height] of [[1920, 1080], [1440, 900], [1366, 768], [1024, 768], [768, 1024], [390, 844]]) {
      await page.setViewportSize({width, height});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Page overflow at ${width}x${height}`);
    }
    await shot("18-mobile");
    await page.setViewportSize({width: 1440, height: 900});
    console.log("PASS A/D: real Ollama classification, routing, missing-document pause and approved accounting download");

    await create(null, "#taskInvoice");
    await upload("sale", path.resolve(process.env.DEMO_FIXTURES, "image-sale.jpg"), "extract_image");
    await gate("invoice_verification");
    await page.locator(".invoice button").click();
    await page.locator("#sourceImage").waitFor();
    await page.locator("#invoiceFields").getByRole("button", {name: "Montant HT", exact: true}).click();
    await page.locator("#sourceBox").waitFor();
    await shot("08-ocr-verification");
    assert.match(await page.locator("#invoiceFields").textContent(), /Montant HT/);
    assert.equal(await page.locator("#correction").isVisible(), false);
    await page.locator("#correctionOptions summary").click();
    await page.locator("#correction [name=field]").selectOption({label: "Montant HT"});
    await page.locator("#suggestCorrection").click();
    await page.locator("#candidate").filter({hasText: /200\.000.*preuve/i}).waitFor();
    assert.equal(await page.locator("#correction [name=value]").inputValue(), "");
    await page.locator("#correction [name=value]").fill("200.000");
    await page.locator("#correction [name=reason]").fill("Montant confirmé sur le JPEG synthétique");
    await page.locator("#correction button[type=submit], #correction button:not([type])").click();
    await page.locator("#correctionsHistory").getByText("Montant confirmé sur le JPEG synthétique").waitFor({state: "attached"});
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
    await create(null, "#taskInvoice");
    await upload("purchase", fixture("RIB-SYNTHETIQUE-ANCIEN", "2026-11-01", "ARCHIVE-01"), "parse_json");
    await gate("invoice_verification");
    await approve("purchase");
    await stage("verified");

    await create(null, "#taskFraud");
    await nav("assistant");
    await page.locator("#clarifyOptions summary").click();
    await page.locator("#clarify textarea").fill("Recherche les doublons et les changements suspects de RIB pour cette société.");
    await page.locator("#clarify button").click();
    await page.locator("#conversation").getByText(/pour cette société/).waitFor();
    await nav("documents");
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

    await page.locator("#newCase").click();
    if (!(await page.locator("#companyForm").isVisible())) await page.locator("#companyOptions summary").click();
    await page.locator("#companyForm input").fill("Société de contrôle des formats");
    await page.locator("#companyForm button").click();
    await page.locator("#companyList option").nth(2).waitFor({state: "attached"});
    await create(null, "#taskInvoice");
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
    await independent.locator("#dashboard").waitFor();
    assert.equal(await independent.locator("#caseList option").count(), 1);
    for (const path of [`/api/cases/${reportCase}`, `/api/cases/${reportCase}/workbook/download`]) {
      const denied = await independent.request.get(new URL(path, process.env.DEMO_URL).href, {
        headers: {Authorization: "Bearer " + process.env.DEMO_OTHER_EXPERT},
      });
      assert.equal(denied.status(), 403);
    }
    console.log("PASS E: all eight variants reached review and the other expert could not read or download the report");
    await nav("dashboard");
    await shot("02-dashboard");
    await nav("dossiers");
    await shot("03-dossiers");
    console.log("Acceptance timing (seconds):", JSON.stringify(timings));
    if (axe) console.log("Axe WCAG A/AA checks passed:", [...checks].join(", "));

  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
