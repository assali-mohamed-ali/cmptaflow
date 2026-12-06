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
      const original = page.viewportSize();
      for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[1024,768],[768,1024],[390,844]]) {
        await page.setViewportSize({width,height});
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
          `Débordement sur ${name} à ${width}px`);
      }
      await page.setViewportSize(original);
      if (screenshots) await page.screenshot({path: path.join(screenshots, name + ".png"), animations: "disabled"});
      {
        await accessibility(name);
      }
    };
    const nav = async (view) => {
      const button = page.locator(`#navigation [data-route="${view}"]`);
      if (!(await button.isVisible())) await page.locator("#toggleNav").click();
      await button.click();
    };
    await page.goto(new URL("/?advanced=1&login=1", process.env.DEMO_URL).href);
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
      const response = page.waitForResponse(r => r.request().method() === "POST" && /\/intake\/[^/]+\/retry$/.test(r.url()));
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
      while (await page.locator("#findings .fraud-decision-actions").count()) {
        const card = page.locator("#findings .flagged-invoice").filter({has:page.locator(".fraud-decision-actions")}).first();
        const id = await card.getAttribute("data-invoice-id");
        const reject = await card.locator('[data-rule="duplicate"]').count() || await card.locator('[data-decision="approve"]').isDisabled();
        const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/invoice-decision"));
        await card.locator(reject ? '[data-decision="reject"]' : '[data-decision="approve"]').click();
        assert.ok((await response).ok());
        await page.waitForFunction(id => !document.querySelector(`[data-invoice-id="${CSS.escape(id)}"] .fraud-decision-actions`),id);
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
    const bad = page.locator("#extractionIssues .extraction-issue[data-status=failed]");
    await bad.waitFor();
    assert.equal(await page.locator("#startVerification").isDisabled(), true);
    await bad.locator("summary").click();
    await bad.locator("input[required]").fill("Fichier de test illisible");
    await bad.locator("button[type=submit]").click();
    await page.locator("#extractionIssues [data-status=excluded]").waitFor();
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
    assert.equal(await page.locator('.flagged-invoice').filter({has:page.locator('.finding[data-rule="vat"]')}).first().locator('[data-decision="approve"]').isDisabled(), true);
    assert.equal(await page.locator("#findings input").count(), 0);
    await shot("09-fraud-overview");
    // Inspect the same persisted dossier in simple mode at each real backend gate.
    const compact = await browser.newPage({viewport:{width:1440,height:900}});
    const compactCaseId = await page.locator("#caseList").inputValue();
    const compactPhase = async (panel, name) => {
      await compact.goto(process.env.DEMO_URL);
      await compact.locator("#composer").waitFor();
      await compact.locator("#missionHistory").click();
      await compact.locator(`[data-case-id="${compactCaseId}"] button`).click();
      await compact.locator(panel).waitFor();
      if (panel !== "#workbookPanel") {
        assert.equal(await compact.locator("#hv2Workspace").isVisible(), true);
        assert.equal(await compact.locator("#hv2Content>section:not([hidden])").count(), 1);
        assert.equal(await compact.locator(panel).evaluate(e=>e.closest("#hv2Workspace") !== null), true);
      }
      for (const [width,height] of [[1440,900],[1024,768],[390,844]]) {
        await compact.setViewportSize({width,height});
        assert.ok(await compact.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name + " overflows");
        if (screenshots) await compact.screenshot({path:path.join(screenshots,name+"-"+width+".png"),animations:"disabled",fullPage:true});
      }
      await compact.setViewportSize({width:1440,height:900});
    };
    await compactPhase("#fraudPanel","21-simple-fraud");
    await compact.locator("#hv2Documents").click();
    await compact.locator("#documentsPage").waitFor();
    await compact.locator("#resumeFromDocuments").click();
    await compact.locator("#fraudPanel").waitFor();
    const comparison = page.locator('.finding[data-rule="duplicate"] details').last();
    await comparison.locator("summary").click();
    await comparison.locator("tbody tr").nth(1).waitFor();
    await shot("10-fraud-comparison");
    await dispose();
    await gate("privacy_approval");
    await shot("11-privacy");
    await compactPhase("#privacyPanel","22-simple-privacy");
    await compact.locator("#privacyProvider").selectOption("cloud");
    assert.equal(await compact.locator("#privacyProtect").isChecked(),true);
    assert.equal(await compact.locator("#privacyProtect").isDisabled(),true);
    await compact.locator("#privacyProvider").selectOption("local");
    assert.equal(await compact.locator("#privacyProtect").isDisabled(),false);
    await compact.locator("#privacyProtect").uncheck();
    assert.equal(await compact.locator("#privacyComparison").isVisible(),false);
    assert.equal(await compact.locator("#fraudPanel").isVisible(), false);
    await page.locator("#approvePrivacy").click();
    await gate("model_and_restoration_approval");
    await shot("12-analysis-authorization");
    await compactPhase("#analysisPanel","23-simple-analysis");
    assert.equal(await compact.locator("#privacyPanel").isVisible(), false);
    assert.equal(await compact.locator("#approveAnalysis [name=restore]:checked").count(), 5);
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
    await compactPhase("#workbookPanel","24-simple-report");
    assert.equal(await compact.locator("#hv2Workspace").isVisible(), false);
    assert.equal(await compact.locator("#reportMetrics .metric").count(), 4);
    assert.equal(await compact.getByRole("tab").count(), 7);
    assert.equal(await compact.locator("#simpleApproveFinal").isVisible(), true);
    await compact.close();
    assert.equal(await page.getByRole("tab").count(), 7);
    await page.getByRole("tab", {name: "Tableau de bord"}).focus();
    await page.keyboard.press("ArrowRight");
    await page.getByRole("tab", {name: "Factures vérifiées", selected: true}).waitFor();
    await page.getByRole("tab", {name: "Fraude et audit"}).click();
    const pageSize = page.getByRole("combobox", {name: "Lignes par page"});
    if (await pageSize.count() || await page.locator("#sheetPreview").getByText("Chargement de la feuille…").count()) {
      await pageSize.waitFor();
      await page.locator("#sheetPreview").getByRole("button", {name: "Suivante"}).click();
      await page.locator("#sheetPreview").getByText(/Page 2 sur/).waitFor();
      await pageSize.selectOption("50");
      await page.locator("#sheetPreview").getByPlaceholder("Chercher dans toute la feuille").fill("invoice");
      await page.locator("#sheetPreview").getByRole("button", {name: "Rechercher"}).click();
      await page.locator("#sheetPreview tbody tr").first().waitFor();
    }
    await page.getByRole("tab", {name: "Factures vérifiées"}).click();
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
    await page.locator("#reviewPanel[aria-busy=false] #sourceImage").waitFor();
    await page.locator("#invoiceFields").getByRole("button", {name: "Montant HT", exact: true}).click();
    await page.locator("#sourceBox").waitFor();
    const verifySale = async () => {
      await page.waitForFunction(() => document.querySelector("#sourceImage").naturalWidth > 0 &&
        !document.querySelector("#approve").disabled);
      const digest = await page.locator("#sourceImage").evaluate(async image => {
        await image.decode();
        const canvas = document.createElement("canvas");
        canvas.width = image.naturalWidth;
        canvas.height = image.naturalHeight;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(image, 0, 0);
        const bytes = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
        return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
          n => n.toString(16).padStart(2, "0")).join("");
      });
      assert.equal(digest, process.env.DEMO_SALE_PREVIEW_SHA);
      assert.match(await page.locator("#invoiceFields").textContent(), /DEMO-DOC-002/);
    };
    await verifySale();
    for (const zoom of ["125", "175", "width"]) {
      await page.locator("#sourceZoom").selectOption(zoom);
      const aligned = await page.evaluate(() => {
        const image = document.querySelector("#sourceImage").getBoundingClientRect();
        const box = document.querySelector("#sourceBox");
        const actual = box.getBoundingClientRect();
        const x = parseFloat(box.style.left) / 100;
        const y = parseFloat(box.style.top) / 100;
        return Math.abs(actual.left - image.left - image.width*x) < 2 &&
          Math.abs(actual.top - image.top - image.height*y) < 2;
      });
      assert.ok(aligned, "Evidence must track decoded image coordinates at zoom " + zoom);
    }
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
    let release;
    let signal;
    const delayed = new Promise(resolve => { signal = resolve; });
    const hold = new Promise(resolve => { release = resolve; });
    await page.route(/\/page\/1\?/, async route => {
      signal();
      await hold;
      await route.continue().catch(() => {});
    }, {times: 1});
    await page.getByRole("button", {name: "image-purchase.png", exact: true}).click();
    await delayed;
    assert.equal(await page.locator("#approve").isDisabled(), true);
    assert.equal(await page.locator("#sourceImage").getAttribute("src"), null);
    await nav("documents");
    await page.getByRole("button", {name: "image-sale.jpg", exact: true}).click();
    await verifySale();
    release();
    await verifySale();
    await nav("documents");
    await page.route(/\/page\/1\?/, route => route.fulfill({status: 503, body: ""}), {times: 1});
    await page.getByRole("button", {name: "image-purchase.png", exact: true}).click();
    await page.locator("#previewMessage").filter({hasText: /indisponible/}).waitFor();
    assert.equal(await page.locator("#sourceImage").isVisible(), false);
    assert.equal(await page.locator("#approve").isDisabled(), true);
    assert.equal(await page.locator("#correction").evaluate(form => form.inert), true);
    await page.locator("#retryPreview").click();
    await page.locator("#sourceImage").waitFor();
    await page.locator("#approve:enabled").waitFor();
    await nav("assistant");
    await page.locator("#question textarea").fill("Quelles factures restent à vérifier ?");
    await page.locator("#question textarea").press("Control+Enter");
    await page.locator("#conversation").getByText(/Prochaine pièce/).waitFor();
    await nav("documents");
    let openGate;
    const gateOpened = new Promise(resolve => { openGate = resolve; });
    let unblock;
    const waitMetadata = new Promise(resolve => { unblock = resolve; });
    await page.route(/\/invoices\/[a-f0-9-]+$/, async route => {
      openGate();
      await waitMetadata;
      await route.continue().catch(() => {});
    }, {times: 1});
    await page.getByRole("button", {name: "image-purchase.png", exact: true}).click();
    await gateOpened;
    await nav("dossiers");
    await page.locator("#caseList").selectOption(reportCase);
    unblock();
    await page.locator("#workbookPanel").waitFor();
    assert.equal(await page.locator("#reviewPanel").isVisible(), false);
    const independent = await browser.newPage();
    await independent.goto(new URL("/?advanced=1&login=1", process.env.DEMO_URL).href);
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
    const duration = await page.evaluate(() => performance.getEntriesByType("resource").map(entry =>
      ({url: new URL(entry.name, location.href).pathname, ms: Math.round(entry.duration)})));
    for (const [label, pattern] of Object.entries({source: /\/page\/1$/, workbook: /\/workbook$/, agent: /\/agent$/})) {
      const sample = duration.filter(e => pattern.test(e.url)).map(e => e.ms).sort((a,b) => a-b);
      if (sample.length) console.log("Resource timing (ms):", label, "samples", sample.length, "median", sample[Math.floor(sample.length/2)]);
    }
    // Exercise the default single-workspace UI using actual directory inputs.
    const simple = await browser.newPage({viewport: {width: 1440, height: 900}});
    // A disabled automatic session must not resurrect the old token screen.
    await simple.route("**/api/local-session", route => route.fulfill({
      status:404, contentType:"application/json", body:JSON.stringify({error:"disabled"})
    }));
    await simple.goto(process.env.DEMO_URL);
    await simple.locator("#bootActions").waitFor();
    assert.equal(await simple.locator("#auth").isVisible(), false);
    await simple.unroute("**/api/local-session");
    await simple.locator("#bootRetry").click();
    await simple.locator("#composer").waitFor();
    assert.equal(await simple.locator("#auth").isVisible(), false);
    assert.equal(await simple.locator("#localBoot").isVisible(), false);
    if (screenshots) await simple.screenshot({path:path.join(screenshots,"19-direct-local-mission.png"),animations:"disabled"});
    assert.equal(await simple.locator("#sidebar").isVisible(), false);
    assert.equal(await simple.locator("#livePanel").isVisible(), true);
    for (const [width,height] of [[1440,900],[1024,768],[390,844]]) {
      await simple.setViewportSize({width,height});
      assert.ok(await simple.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Mission workspace overflows");
    }
    await simple.setViewportSize({width:1440,height:900});
    const purchaseDir = path.join(process.env.DEMO_SCRATCH, "Achats");
    const saleDir = path.join(process.env.DEMO_SCRATCH, "Ventes");
    fs.mkdirSync(purchaseDir, {recursive:true});
    fs.mkdirSync(saleDir, {recursive:true});
    fs.copyFileSync(path.resolve("fixtures/purchase-invoice.json"), path.join(purchaseDir,"achat.json"));
    fs.copyFileSync(path.resolve("fixtures/sale-invoice.json"), path.join(saleDir,"vente.json"));
    fs.writeFileSync(path.join(saleDir,"illisible.pdf"),"invalid fixture");
    assert.equal(await simple.locator("#draftPurchase").getAttribute("webkitdirectory"), "");
    await simple.locator("#draftPurchase").setInputFiles(purchaseDir);
    await simple.locator("#draftSale").setInputFiles(saleDir);
    await simple.locator("#purchaseCount").filter({hasText:"1 fichier(s) sélectionné(s)"}).waitFor();
    await simple.locator("#companyList").selectOption({index:1});
    await simple.locator("#create input[name=period]").fill("2026-12");
    await simple.locator("#create textarea").fill("Analyse les factures d’achats et de ventes, détecte les anomalies et prépare le bilan comptable Excel.");
    await simple.locator("#createCase").click();
    await simple.locator("#liveEvents").getByText("Parseur JSON", {exact:true}).first().waitFor({timeout:140000});
    await simple.locator("#invoices tbody tr").nth(1).waitFor({timeout:140000});
    const failedFile = simple.locator("#extractionIssues [data-status=failed]");
    await failedFile.waitFor();
    assert.equal(await simple.locator("#startVerification").isDisabled(),true);
    if(screenshots) await simple.screenshot({path:path.join(screenshots,"19-extraction-failure.png"),animations:"disabled"});
    await failedFile.locator("summary").click();
    await failedFile.locator("input[required]").fill("Pièce synthétique invalide");
    await failedFile.locator("button[type=submit]").click();
    await simple.locator("#extractionIssues [data-status=excluded]").waitFor();
    await simple.locator("#startVerification:enabled").waitFor();
    await simple.locator("#extractedArtifact").click();
    await simple.locator("#extractedDetails").waitFor();
    const artifact = JSON.parse(await simple.locator("#extractedContent").textContent());
    assert.equal(artifact.invoices.length,2);
    assert.ok(artifact.invoices.every(row=>row.id && row.document_id));
    if (screenshots) await simple.screenshot({path:path.join(screenshots,"19-simple-mission.png"), animations:"disabled"});
    // Guided review cannot approve an invoice by itself; each source requires explicit confirmation.
    assert.equal(await simple.locator(".invoice-validate").count(), 0);
    assert.equal(await simple.locator("#selectAllInvoices").count(), 0);
    const approvals = [];
    simple.on("request", request => {
      if (request.method() === "POST" && /\/invoices\/[^/]+\/approve$/.test(request.url())) approvals.push(request.url());
    });
    await simple.locator("#startVerification").click();
    await simple.locator("#reviewPanel").waitFor();
    assert.equal(approvals.length, 0);
    await simple.locator("#queueHint").filter({hasText:"2 facture(s)"}).waitFor();
    assert.equal(await simple.locator("#invoiceFields .field-group").first().textContent(), "Totaux");
    for (const [width,height] of [[1440,900],[1024,768],[390,844]]) {
      await simple.setViewportSize({width,height});
      assert.ok(await simple.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Invoice review overflows");
    }
    await simple.setViewportSize({width:1440,height:900});
    if (screenshots) await simple.screenshot({path:path.join(screenshots,"20-simple-invoice-review.png"),animations:"disabled"});
    await simple.locator("#approve:enabled").click();
    await simple.locator("#queueHint").filter({hasText:"1 facture(s)"}).waitFor({timeout:140000});
    assert.equal(approvals.length, 1);
    // Even a deterministic intake option must not leave the expert stranded after HV1.
    await simple.locator("#deterministicMode").evaluate(input => {input.checked=true;});
    await simple.locator("#approve:enabled").click();
    await simple.locator("#reviewPanel").waitFor({state:"hidden",timeout:140000});
    assert.equal(approvals.length, 2);
    assert.notEqual(approvals[0], approvals[1]);
    await simple.locator("#hv2Workspace").waitFor({timeout:140000});
    const completedCase=await simple.locator("#caseList").inputValue();
    const audit=await simple.evaluate(async id=>{
      const session=await fetch("/api/local-session",{method:"POST",headers:{"X-ComptaFlow-Local":"1"}});
      const {token}=await session.json();
      const response=await fetch("/api/cases/"+id+"/audit",{headers:{Authorization:"Bearer "+token}});
      return response.json();
    },completedCase);
    assert.equal(audit.filter(row=>row.event==="case.verified").length,1);
    assert.equal(audit.filter(row=>row.event==="fraud.screened").length,1);
    assert.equal(await simple.locator("#resumeMission").isVisible(),false);
    if(screenshots)await simple.screenshot({path:path.join(screenshots,"25-automatic-hv2.png"),animations:"disabled"});

    await simple.close();
    console.log("PASS: simplified workspace folder intake, consolidated artifact and real activity events");
    console.log("Acceptance timing (seconds):", JSON.stringify(timings));
    if (axe) console.log("Axe WCAG A/AA checks passed:", [...checks].join(", "));

  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
