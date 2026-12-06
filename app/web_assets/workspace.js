"use strict";

const byId = (id) => document.getElementById(id);
let token = "";
let selectedCase = null;
let review = null;
let privacyReview = null;
let analysisReview = null;
let workbook = null;
let sourceUrl = null;
let coordinatorRun = null;

async function api(path, method = "GET", payload, headers = {}) {
  const options = {method, headers: {Authorization: "Bearer " + token, ...headers}};
  if (payload instanceof File) {
    options.body = payload;
  } else if (payload !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  const result = await fetch(path, options);
  const body = await result.json();
  if (!result.ok) throw new Error(body.error || "The request failed.");
  return body;
}

function run(action) {
  return async (event) => {
    event.preventDefault();
    byId("status").textContent = "";
    try {
      await action(event);
    } catch (error) {
      byId("status").textContent = error.message;
    }
  };
}

const casePath = () => "/api/cases/" + selectedCase.id;
const invoicePath = (id) => casePath() + "/invoices/" + id;

const stages = {
  intake: "Collecte des pièces", review: "Vérification documentaire", verified: "Factures vérifiées",
  fraud_review: "Contrôle de fraude", fraud_complete: "Contrôle de fraude terminé",
  privacy_review: "Données protégées à examiner", privacy_approved: "Données protégées approuvées",
  analysis_review: "Requête à approuver", analysis_approved: "Requête approuvée",
  analysis_sending: "Analyse en cours", analysis_invalid: "Résultat non validé",
  analysis_uncertain: "Résultat indisponible", analysis_validated: "Résultat validé",
  report_review: "Classeur à approuver", release_review: "Mise à disposition à valider", released: "Rapport disponible",
};
const gates = {
  missing_documents: "pièces manquantes", invoice_verification: "vérification des factures",
  fraud_dispositions: "décisions sur les anomalies", privacy_approval: "approbation des données protégées",
  model_and_restoration_approval: "approbation de la requête et des champs à restaurer",
  report_approval: "approbation du classeur", exact_workbook_release: "mise à disposition du classeur",
  explicit_cloud_dispatch: "envoi explicite à Groq", dispatch_recovery: "récupération de l’envoi", explicit_retry: "nouvel essai",
};
const assistantErrors = {
  action_limit: "Limite d’actions atteinte. Reprenez depuis le dossier.",
  invalid_local_action: "Le modèle local n’a pas produit d’action valide.",
  unavailable_action: "L’action du modèle est indisponible à cette étape.",
  backend_rejected_action: "Le dossier a refusé l’opération. Vérifiez son état avant de reprendre.",
};
const stageLabel = (value) => stages[value] || value;


function renderAgent(state) {
  const label = (value) => value?.replaceAll("_", " ");
  const choices = byId("agentForm").elements.provider;
  if (state.provider) choices.value = state.provider;
  choices.disabled = Boolean(state.pending);
  byId("agentStatus").dataset.gate = state.pending || "";
  byId("agentStatus").dataset.stage = state.stage || "";
  byId("agentStatus").textContent = state.error ? assistantErrors[state.error] || label(state.error)
    : state.pending ? "Décision ou information attendue : " + (gates[state.pending] || label(state.pending))
    : state.stage ? "Étape actuelle : " + stageLabel(state.stage) : "Prêt.";
  byId("agentDetails").hidden = !state.run_id;
  const names = {
    invoice_review: "Vérification des factures", fraud_review: "Contrôle ciblé des anomalies",
    accounting_report: "Rapport comptable complet", verify: "Vérifier les pièces",
    tokenize: "Protéger les identifiants", screen_fraud: "Contrôler les anomalies",
    review_privacy: "Examiner les données protégées", approve_analysis: "Autoriser l’analyse",
    validate_analysis: "Contrôler les résultats comptables", review_workbook: "Examiner le classeur",
    release_workbook: "Valider la mise à disposition",
  };
  const list = byId("agentTrace");
  list.replaceChildren();
  for (const step of [state.intent, ...(state.plan || [])].filter(Boolean)) {
    const entry = document.createElement("li");
    entry.textContent = names[step] || label(step);
    list.append(entry);
  }
  for (const operation of state.history || []) {
    const entry = document.createElement("li");
    entry.textContent = `${names[operation.tool] || label(operation.tool)} · ${{waiting: "en attente", completed: "terminé", rejected: "refusé"}[operation.status] || operation.status}`;
    list.append(entry);
  }
}

async function refreshCompanies(companyId) {
  const list = byId("companyList");
  const previous = companyId || list.value;
  const companies = await api("/api/companies");
  list.replaceChildren(new Option("Sélectionner une société", ""));
  for (const company of companies) list.add(new Option(company.name, company.id));
  list.value = companies.some((company) => company.id === previous) ? previous : "";
}

async function coordinate({automatic = false} = {}) {
  if (!selectedCase || (automatic && (byId("pauseAssistant").checked || byId("deterministicMode").checked))) return;
  const id = selectedCase.id;
  if (coordinatorRun) {
    await coordinatorRun.catch(() => {});
    if (selectedCase?.id === id) await coordinate({automatic});
    return;
  }
  const form = byId("agentForm");
  const button = form.querySelector("button");
  const provider = form.elements.provider.value;
  button.disabled = true;
  byId("agentStatus").textContent = "L’assistant traite le dossier…";
  coordinatorRun = (async () => {
    const url = "/api/cases/" + id;
    const current = await api(url);
    const result = await api(url + "/agent", "POST", {expected_version: current.version, provider});
    if (selectedCase?.id === id) {
      await refreshCases(id);
      renderAgent(result);
    }
  })();
  try {
    await coordinatorRun;
  } finally {
    coordinatorRun = null;
    button.disabled = false;
  }
}

async function openCase(id) {
  selectedCase = await api("/api/cases/" + id);
  const item = selectedCase;
  const reviewer = item.role === "expert_comptable";
  byId("casePanel").hidden = false;
  byId("reviewPanel").hidden = true;
  byId("fraudPanel").hidden = true;
  byId("privacyPanel").hidden = true;
  byId("analysisPanel").hidden = true;
  byId("workbookPanel").hidden = true;
  byId("audit").hidden = true;
  byId("agentPanel").hidden = !reviewer;
  byId("caseSummary").textContent = `${item.company_name} · ${item.period} · ${stageLabel(item.state)} · ${item.request}`;
  byId("missing").textContent = item.missing_roles.length
    ? "Pièces manquantes : " + item.missing_roles.map((role) => ({purchase: "achats", sale: "ventes"}[role])).join(", ") : "";;
  byId("clarification").textContent = item.plan?.clarification || "";
  byId("upload").hidden = !["intake", "review"].includes(item.state);
  byId("finishReview").hidden = !reviewer || item.state !== "review";
  byId("startScreening").hidden = !reviewer || item.state !== "verified" || item.assessed_intent === "invoice_review";
  byId("finishReview").disabled = item.missing_roles.length > 0 || item.invoices.some((invoice) => !invoice.verified);
  byId("showAudit").hidden = !reviewer;
  byId("invoices").replaceChildren();
  for (const invoice of item.invoices) {
    const row = document.createElement("div");
    row.className = "invoice";
    row.dataset.direction = invoice.direction;
    row.dataset.verified = invoice.verified;
    const summary = document.createElement("span");
    summary.textContent = `${invoice.direction === "purchase" ? "Achat" : "Vente"} · ${invoice.reference || "Référence absente"} · revision ${invoice.revision} · ${invoice.verified ? "vérifiée" : "à vérifier"}`;
    row.append(summary);
    if (reviewer) {
      const button = document.createElement("button");
      button.textContent = "Vérifier la pièce";
      button.addEventListener("click", run(() => openInvoice(invoice.id)));
      row.append(button);
    }
    byId("invoices").append(row);
  }
  if (reviewer && ["fraud_review", "fraud_complete", "privacy_review", "privacy_approved"].includes(item.state)) {
    await showFraud();
  }
  if (reviewer && ["privacy_review", "privacy_approved"].includes(item.state)) {
    privacyReview = await api(casePath() + "/privacy");
    byId("privacyStatus").textContent = `SHA-256 ${privacyReview.digest}`;
    byId("privacyBody").textContent = JSON.stringify(JSON.parse(privacyReview.body), null, 2);
    byId("approvePrivacy").hidden = item.state !== "privacy_review";
    byId("privacyPanel").hidden = false;
  }
  if (reviewer && (item.state === "privacy_approved" || item.state.startsWith("analysis_"))) await showAnalysis();
  if (item.state === "released" || (reviewer && ["report_review", "release_review"].includes(item.state))) {
    await showWorkbook(reviewer);
  }
  if (reviewer) renderAgent(await api("/api/cases/" + id + "/agent"));
}

async function refreshCases(id) {
  const list = byId("caseList");
  const cases = await api("/api/cases");
  list.replaceChildren(new Option("Choisir un dossier", ""));
  for (const item of cases) {
    list.add(new Option(`${item.company_name} · ${item.period} · ${stageLabel(item.state)} · ${item.id.slice(0, 8)}`, item.id));
  }
  list.value = id || "";
  if (id) await openCase(id);
}

async function openInvoice(id) {
  review = await api(invoicePath(id));
  byId("source").textContent = JSON.stringify(review.source, null, 2);
  byId("revision").textContent = JSON.stringify(review.invoice, null, 2);
  byId("correction").reset();
  byId("candidate").textContent = "";
  byId("approve").disabled = selectedCase.state !== "review" ||
    selectedCase.invoices.find((invoice) => invoice.id === id).verified;
  byId("reviewPanel").hidden = false;
  const selection = byId("sourceAnchor");
  const positioned = review.invoice.evidence.filter((item) => item.source.page && item.source.box);
  selection.replaceChildren(...positioned.map((item) =>
    new Option(`${item.field} · page ${item.source.page} · ${item.status}`, item.id)));
  byId("sourceVisual").hidden = positioned.length === 0;
  if (positioned.length) await showSourceAnchor();
}

async function showSourceAnchor() {
  const id = byId("sourceAnchor").value;
  const anchor = review.invoice.evidence.find((item) => item.id === id).source;
  const response = await fetch(invoicePath(review.invoice.id) + "/page/" + anchor.page, {
    headers: {Authorization: "Bearer " + token},
  });
  if (!response.ok) throw new Error((await response.json()).error);
  if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  sourceUrl = URL.createObjectURL(await response.blob());
  byId("sourceImage").src = sourceUrl;
  const [left, top, right, bottom] = anchor.box.map(Number);
  Object.assign(byId("sourceBox").style, {
    left: `${100 * left}%`, top: `${100 * top}%`,
    width: `${100 * (right - left)}%`, height: `${100 * (bottom - top)}%`,
  });
}
byId("sourceAnchor").addEventListener("change", run(showSourceAnchor));

async function showFraud() {
  const report = await api(casePath() + "/fraud");
  const decisions = new Map(report.dispositions.map((decision) => [decision.finding_id, decision]));
  const pending = selectedCase.state === "fraud_review";
  const findings = byId("findings");
  findings.replaceChildren();
  byId("historyStatus").textContent =
    `${report.findings.length} signalement(s) · ${report.insufficient_history.length} contrôle(s) avec historique insuffisant`;
  for (const finding of report.findings) {
    const item = document.createElement("article");
    item.dataset.rule = finding.rule;
    const title = document.createElement("h3");
    const rules = {duplicate: "Doublon", near_duplicate: "Doublon potentiel", bank_change: "Changement de RIB",
      abnormal_amount: "Montant inhabituel", supplier_behavior: "Activité inhabituelle du fournisseur"};
    title.textContent = (rules[finding.rule] || finding.rule.replaceAll("_", " ")) + " · " +
      ({low: "faible", medium: "modéré", high: "élevé"}[finding.risk] || finding.risk);
    const detail = document.createElement("p");
    detail.textContent = `Observé : ${finding.observed}. Attendu : ${finding.expected}.`;
    const evidence = document.createElement("details");
    const label = document.createElement("summary");
    label.textContent = "Références des preuves";
    const references = document.createElement("pre");
    references.textContent = finding.evidence_ids.join("\n");
    evidence.append(label, references);
    item.append(title, detail, evidence);
    const decision = decisions.get(finding.id);
    if (decision) {
      const text = document.createElement("p");
      text.textContent = `${decision.decision === "exclude" ? "Facture exclue" : "Signalement écarté"} · ${decision.reviewer} · ${decision.reason}`;
      item.append(text);
    } else if (pending) {
      const form = document.createElement("form");
      const choice = document.createElement("select");
      choice.setAttribute("aria-label", "Disposition");
      if (!finding.blocks_posting) choice.add(new Option("Écarter le signalement", "dismiss"));
      choice.add(new Option("Exclure la facture", "exclude"));
      const reason = document.createElement("input");
      reason.placeholder = "Motif de l’expert-comptable";
      reason.setAttribute("aria-label", "Motif de l’expert-comptable");
      reason.required = true;
      reason.maxLength = 512;
      const button = document.createElement("button");
      button.textContent = "Enregistrer la décision";
      form.append(choice, reason, button);
      form.addEventListener("submit", run(async () => {
        await api(casePath() + "/fraud/disposition", "POST", {
          expected_version: report.version, finding_id: finding.id, decision: choice.value, reason: reason.value,
        });
        await openCase(selectedCase.id);
        if (report.dispositions.length + 1 === report.findings.length) {
          await coordinate({automatic: true});
        }
      }));
      item.append(form);
    }
    findings.append(item);
  }
  byId("finishFraud").hidden = !pending;
  byId("finishFraud").disabled = decisions.size !== report.findings.length;
  byId("preparePrivacy").hidden = selectedCase.state !== "fraud_complete" || selectedCase.assessed_intent === "fraud_review";
  byId("fraudPanel").hidden = false;
}

async function showAnalysis() {
  const state = selectedCase.state;
  analysisReview = state === "privacy_approved" ? null : await api(casePath() + "/analysis");
  byId("analysisPanel").hidden = false;
  byId("analysisBody").hidden = !analysisReview;
  byId("analysisStatus").textContent = analysisReview
    ? `${stageLabel(state)} · tentative ${analysisReview.attempt} · ${analysisReview.model} · ${analysisReview.destination} · SHA-256 ${analysisReview.digest}`
    : "Choisir où effectuer l’analyse.";
  if (analysisReview) byId("analysisBody").textContent = JSON.stringify(JSON.parse(analysisReview.body), null, 2);
  byId("prepareAnalysis").hidden = state !== "privacy_approved" &&
    !(analysisReview?.can_retry && ["analysis_invalid", "analysis_uncertain"].includes(state));
  byId("approveAnalysis").reset();
  byId("approveAnalysis").hidden = state !== "analysis_review";
  byId("runAnalysis").hidden = state !== "analysis_approved";
  byId("recoverAnalysis").hidden = state !== "analysis_sending";
  byId("prepareWorkbook").hidden = state !== "analysis_validated";
}

async function showWorkbook(reviewer) {
  const state = selectedCase.state;
  workbook = reviewer ? await api(casePath() + "/workbook") : null;
  byId("workbookPanel").hidden = false;
  byId("workbookDigest").textContent = workbook ? "SHA-256 " + workbook.digest : "The reviewer released the workbook.";
  const sheets = byId("workbookSheets");
  sheets.replaceChildren();
  for (const sheet of workbook?.sheets || []) {
    const details = document.createElement("details");
    const title = document.createElement("summary");
    title.textContent = sheet.name + (sheet.truncated ? " · first 20 rows" : "");
    const preview = document.createElement("pre");
    preview.textContent = sheet.rows.map((row) => row.map((cell) => cell ?? "").join("  |  ")).join("\n");
    details.append(title, preview);
    sheets.append(details);
  }
  byId("approveWorkbook").hidden = state !== "report_review";
  byId("releaseWorkbook").hidden = state !== "release_review";
  byId("downloadWorkbook").hidden = state !== "released";
}

byId("login").addEventListener("submit", run(async () => {
  token = byId("token").value.trim();
  byId("token").value = "";
  byId("casePanel").hidden = true;
  byId("reviewPanel").hidden = true;
  byId("fraudPanel").hidden = true;
  byId("privacyPanel").hidden = true;
  byId("analysisPanel").hidden = true;
  byId("workbookPanel").hidden = true;
  byId("intake").hidden = true;
  byId("logout").hidden = true;
  await refreshCompanies();
  await refreshCases();
  byId("intake").hidden = false;
  byId("logout").hidden = false;
}));
byId("logout").addEventListener("click", () => location.reload());
byId("caseList").addEventListener("change", run(async (event) => {
  if (event.target.value) {
    await openCase(event.target.value);
    return;
  }
  byId("casePanel").hidden = true;
  byId("reviewPanel").hidden = true;
  byId("fraudPanel").hidden = true;
  byId("privacyPanel").hidden = true;
  byId("analysisPanel").hidden = true;
  byId("workbookPanel").hidden = true;
}));
byId("companyForm").addEventListener("submit", run(async (event) => {
  const company = await api("/api/companies", "POST", Object.fromEntries(new FormData(event.target)));
  event.target.reset();
  await refreshCompanies(company.id);
}));
byId("create").addEventListener("submit", run(async (event) => {
  const form = Object.fromEntries(new FormData(event.target));
  const item = await api("/api/cases", "POST", form, {
    "X-Agent-Intake": byId("deterministicMode").checked ? "0" : "1",
  });
  event.target.elements.request.value = "";
  await refreshCases(item.id);
  byId("agentForm").elements.provider.value = byId("initialProvider").value;
  await coordinate({automatic: true});
}));
byId("upload").addEventListener("submit", run(async (event) => {
  const upload = event.target;
  const button = upload.querySelector("button");
  const form = new FormData(upload);
  const item = selectedCase;
  let version = item.version;
  let accepted = false;
  const results = byId("uploadResults");
  results.replaceChildren();
  button.disabled = true;
  try {
    for (const file of form.getAll("file")) {
      const entry = document.createElement("li");
      try {
        const result = await api("/api/cases/" + item.id + "/documents", "POST", file, {
          "X-Case-Version": version, "X-Document-Role": form.get("role"),
          "X-Agent-Routing": byId("deterministicMode").checked ? "0" : "1",
        });
        accepted = true;
        version += 1;
        entry.textContent = `${file.name} · Importé${result.agent_tool ? " · " + result.agent_tool : ""}`;
      } catch (error) {
        entry.textContent = `${file.name} · ${error.message}`;
      }
      results.append(entry);
    }
    upload.elements.file.value = "";
    if (selectedCase?.id === item.id) {
      await refreshCases(item.id);
      if (accepted) await coordinate({automatic: true});
    }
  } finally {
    button.disabled = false;
  }
}));
byId("agentForm").addEventListener("submit", run(() => coordinate()));
byId("correction").addEventListener("submit", run(async (event) => {
  const form = Object.fromEntries(new FormData(event.target));
  const id = review.invoice.id;
  await api(invoicePath(id) + "/correct", "POST", {
    ...form, value: form.value || null, expected_version: review.case_version, revision: review.invoice.revision,
  });
  await openCase(selectedCase.id);
  await openInvoice(id);
}));
byId("approve").addEventListener("click", run(async () => {
  await api(invoicePath(review.invoice.id) + "/approve", "POST", {
    expected_version: review.case_version, revision: review.invoice.revision, digest: review.digest,
  });
  await openCase(selectedCase.id);
  await coordinate({automatic: true});
}));
byId("suggestCorrection").addEventListener("click", run(async () => {
  const form = byId("correction");
  const field = new FormData(form).get("field");
  const result = await api(invoicePath(review.invoice.id) + "/suggest", "POST", {field});
  byId("candidate").textContent = result.candidate
    ? `${field} · Proposition Ollama locale : ${result.candidate.value} · Preuve ${result.candidate.evidence_id} · Vérifiez la pièce avant d’enregistrer.`
    : "Le modèle local n’a confirmé aucune valeur à partir de cette pièce.";
}));
byId("finishReview").addEventListener("click", run(async () => {
  await api(casePath() + "/verify", "POST", {expected_version: selectedCase.version});
  await refreshCases(selectedCase.id);
  await coordinate({automatic: true});
}));
byId("startScreening").addEventListener("click", run(async () => {
  await api(casePath() + "/fraud", "POST", {expected_version: selectedCase.version});
  await refreshCases(selectedCase.id);
}));
byId("finishFraud").addEventListener("click", run(async () => {
  await api(casePath() + "/fraud/complete", "POST", {expected_version: selectedCase.version});
  await refreshCases(selectedCase.id);
  await coordinate({automatic: true});
}));
byId("preparePrivacy").addEventListener("click", run(async () => {
  await api(casePath() + "/privacy", "POST", {expected_version: selectedCase.version});
  await refreshCases(selectedCase.id);
}));
byId("approvePrivacy").addEventListener("click", run(async () => {
  await api(casePath() + "/privacy/approve", "POST", {
    expected_version: privacyReview.version, digest: privacyReview.digest,
  });
  await refreshCases(selectedCase.id);
  await coordinate({automatic: true});
}));
byId("prepareAnalysis").addEventListener("submit", run(async (event) => {
  await api(casePath() + "/analysis", "POST", {
    expected_version: selectedCase.version, mode: new FormData(event.target).get("mode"),
  });
  await refreshCases(selectedCase.id);
}));
byId("approveAnalysis").addEventListener("submit", run(async (event) => {
  await api(casePath() + "/analysis/approve", "POST", {
    expected_version: analysisReview.version, digest: analysisReview.digest,
    restore_fields: new FormData(event.target).getAll("restore"),
  });
  await refreshCases(selectedCase.id);
  await coordinate({automatic: true});
}));
byId("runAnalysis").addEventListener("click", run(async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  byId("status").textContent = "Attente de la réponse du modèle…";
  try {
    await api(casePath() + "/analysis/run", "POST", {expected_version: analysisReview.version});
    await refreshCases(selectedCase.id);
    await coordinate({automatic: true});
    byId("status").textContent = "";
  } finally {
    button.disabled = false;
  }
}));
byId("recoverAnalysis").addEventListener("click", run(async () => {
  await api(casePath() + "/analysis/recover", "POST", {expected_version: analysisReview.version});
  await refreshCases(selectedCase.id);
}));
byId("prepareWorkbook").addEventListener("click", run(async () => {
  await api(casePath() + "/workbook", "POST", {expected_version: selectedCase.version});
  await refreshCases(selectedCase.id);
}));
for (const [id, action] of [["approveWorkbook", "approve"], ["releaseWorkbook", "release"]]) {
  byId(id).addEventListener("click", run(async () => {
    await api(casePath() + "/workbook/" + action, "POST", {expected_version: workbook.version, digest: workbook.digest});
    await refreshCases(selectedCase.id);
    await coordinate({automatic: true});
  }));
}
byId("downloadWorkbook").addEventListener("click", run(async () => {
  const result = await fetch(casePath() + "/workbook/download", {headers: {Authorization: "Bearer " + token}});
  if (!result.ok) throw new Error((await result.json()).error);
  const url = URL.createObjectURL(await result.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "comptaflow.xlsx";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}));
byId("showAudit").addEventListener("click", run(async () => {
  const events = await api(casePath() + "/audit");
  byId("audit").replaceChildren(...events.map((event) => {
    const entry = document.createElement("li");
    entry.textContent = [event.at, event.event.replaceAll(".", " "), event.actor, event.subject, event.digest]
      .filter(Boolean).join(" · ");
    return entry;
  }));
  byId("audit").hidden = false;
}));
