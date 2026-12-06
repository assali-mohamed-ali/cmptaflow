import {byId, control, dateLabel, element, entries, metrics, money, navIcon, number, optionsFrom, run, table} from "./workspace-ui.js";
let token = "";
let selectedCase = null;
let review = null;
let privacyReview = null;
let analysisReview = null;
let workbook = null;
let sourceUrl = null;
let coordinatorRun = null;
let verificationHandoff = null;
let handoffError = null;
let activeView = "dashboard";
let caseLoad = 0;
let cases = [];
let companies = [];
let profile = null;
let auditEvents = [];
let fraudReview = null;
let currentSourcePage = 0;
let sourcePreviewRequest;
let invoiceRequest;
let sourceReady = false;
let invoiceQueue = null;
const mobileNav = matchMedia("(max-width: 800px)");
const simpleMode = new URLSearchParams(location.search).get("advanced") !== "1";
document.body.classList.toggle("simple-mode", simpleMode);
let liveCursor = 0;
let liveBusy = false;
let liveCase = null;
const liveGroups = new Map();
const liveToolNames = {
  ocr_contrast_psm6:"OCR de secours · contraste",ocr_contrast_psm11:"OCR de secours · texte dispersé",
  select_parser: "Sélection de l’outil", parse_json: "Parseur JSON", parse_xml: "Parseur XML",
  extract_pdf: "Extraction PDF", extract_image: "OCR image", read_xlsx: "Lecture Excel", complete_verification: "Vérification des factures",
  screen_fraud: "Contrôle des anomalies", complete_fraud_review: "Décisions sur les anomalies",
  prepare_privacy: "Protection des données", prepare_analysis: "Préparation de la requête",
  dispatch_local_analysis: "Analyse locale", generate_workbook: "Génération du classeur",
  request_human_verification: "Validation humaine 1", inspect_findings: "Validation humaine 2",
  request_privacy_approval: "Protection à valider", request_human_approval: "Autorisation du modèle",
  request_report_approval: "Validation humaine 3", request_release: "Mise à disposition",
  request_cloud_dispatch: "Autorisation d’envoi externe", request_documents: "Pièces manquantes",
  inspect_missing_fields: "Contrôle des champs", suggest_source_candidate: "Proposition locale",
  finish: "Mission terminée", tesseract_ocr: "Tesseract OCR", pdf_text: "PyMuPDF · texte natif",
  normalize_invoice: "Normalisation comptable", intent_accounting_report: "Mission : rapport comptable",
  intent_fraud_review: "Mission : contrôle des anomalies", intent_invoice_review: "Mission : vérification des factures"
};
const toolDetails = {
  parse_json: "Format JSON détecté", parse_xml: "Format XML détecté",
  extract_pdf: "Signature PDF reconnue", extract_image: "Image PNG ou JPEG reconnue",
  read_xlsx: "Classeur XLSX reconnu",
  screen_fraud: "Factures vérifiées : contrôler les anomalies",
  prepare_privacy: "Contrôle terminé : minimiser et protéger les données",
  prepare_analysis: "Projection approuvée : préparer la requête",
  dispatch_local_analysis: "Requête locale autorisée",
  generate_workbook: "Résultat comptable validé",
  complete_verification: "Toutes les révisions requises sont confirmées",
  complete_fraud_review: "Décisions requises enregistrées",
  intent_accounting_report: "Instruction classée par le modèle local",
  intent_fraud_review: "Instruction classée par le modèle local",
  intent_invoice_review: "Instruction classée par le modèle local"
};
function simpleStage(state) {
  if (!state || ["intake", "review", "verified"].includes(state)) return 1;
  if (["report_review", "release_review", "released"].includes(state)) return 3;
  return 2;
}
function renderLivePlan(item) {
  const panel=byId("livePlan");
  panel.hidden=!item;
  if(!item)return;
  const state=item.state;
  const intent=item.assessed_intent;
  const files=item.intake_files||[];
  const failed=files.filter(file=>file.status==="failed"||file.status==="pending").length;
  const verified=item.invoices.filter(invoice=>invoice.verified).length;
  const post=!["intake","review"].includes(state);
  const screened=!["intake","review","verified"].includes(state);
  const checked=screened&&state!=="fraud_review";
  const prepared=checked&&state!=="fraud_complete";
  const authorized=state.startsWith("analysis_")&&!["analysis_review"].includes(state)||reportStates.has(state);
  const validated=state==="analysis_validated"||reportStates.has(state);
  const title={invoice_review:"Vérification des factures",fraud_review:"Contrôle des anomalies",accounting_report:"Rapport comptable complet"};
  byId("livePlanIntent").textContent=title[intent]||intent||"Mission";
  const steps=[
    ["Comprendre la demande","done","Intention enregistrée"],
    ["Identifier les pièces",item.missing_roles.length?"waiting":"done",item.missing_roles.length?item.missing_roles.map(x=>x==="purchase"?"Dépenses":"Charges").join(", ")+" manquant(s)":"Rôles requis présents"],
    ["Extraire les données",intakeBusy?"running":failed?"waiting":item.invoices.length?"done":"waiting",item.invoices.length+" facture(s) · "+failed+" fichier(s) non résolu(s)"],
    ["Vérifier les factures",post?"done":failed||intakeBusy?"pending":"waiting",verified+"/"+item.invoices.length+" confirmées"],
  ];
  if(intent!=="invoice_review")steps.push(["Détecter les anomalies",screened?"done":post?"running":"pending",screened?(fraudReview?.id===item.id?fraudReview.data.findings.length+" signalement(s)":"Contrôles enregistrés"):"Contrôles locaux"],["Décider des anomalies",checked?"done":screened?"waiting":"pending",screened?(fraudReview?.id===item.id?fraudReview.data.dispositions.length+" décision(s) enregistrée(s)":"Décisions enregistrées selon l’état du dossier"):"Expert-comptable"]);
  if(intent==="accounting_report")steps.push(["Protéger les données",prepared?"done":checked?"running":"pending","Projection minimale locale"],["Autoriser l’analyse",authorized?"done":prepared?"waiting":"pending","Destination et requête exactes"],["Analyser et contrôler",validated?"done":state==="analysis_sending"?"running":["analysis_invalid","analysis_uncertain"].includes(state)?"error":"pending","Vérification comptable indépendante"],["Préparer le classeur",reportStates.has(state)?"done":validated?"running":"pending","Excel"],["Valider le rapport",state==="released"?"done":reportStates.has(state)?"waiting":"pending","Approbation humaine"]);
  byId("livePlanSteps").replaceChildren(...steps.map(([name,status,detail])=>{
    const row=element("li",null,"live-plan-step");
    row.dataset.state=status;
    row.append(element("strong",name),element("small",detail));
    return row;
  }));
}

function refreshSimpleShell() {
  if (!simpleMode) return;
  const inMission = selectedCase && activeView !== "create" && activeView !== "dossiers";
  byId("missionMenu").open = false;
  byId("missionProgress").hidden = !inMission;
  const stage = simpleStage(inMission && selectedCase.state);
  Array.from(byId("missionProgress").children).forEach((node, index) => {
    node.dataset.current = String(index + 1 === stage);
    node.dataset.done = String(index + 1 < stage || selectedCase?.state === "released");
  });
  byId("extractedArtifact").hidden = !inMission || !selectedCase.invoices.length;
  if (!inMission || liveCase !== selectedCase.id) {
    byId("liveEvents").replaceChildren();
    liveGroups.clear();
    liveCursor = 0;
    liveCase = inMission ? selectedCase.id : null;
    byId("liveState").textContent = inMission ? "Lecture des opérations…" : "Prêt pour une mission";
  }
  renderLivePlan(inMission ? selectedCase : null);
  if (inMission) {
    byId("liveState").textContent = coordinatorRun ? "Traitement en cours" : stageLabel(selectedCase.state);
    refreshLive();
  }
}
async function refreshLive() {
  if (!simpleMode || !token || !liveCase || liveBusy) return;
  const id = liveCase;
  liveBusy = true;
  try {
    const events = await api("/api/cases/" + id + "/activity?after=" + liveCursor);
    if (liveCase !== id) return;
    const visible = events.filter(e => e.event.startsWith("agent.") || [
      "case.created", "document.uploaded", "invoice.approved", "invoice.corrected", "intake.registered", "intake.started", "intake.failed", "intake.excluded", "intake.manual_entered",
      "history.imported","history.screened","fraud.screened", "fraud.disposition", "analysis.local_identities", "privacy.tokenized", "privacy.approved",
      "analysis.approved", "workbook.approved", "workbook.released", "workbook.downloaded"
    ].includes(e.event));
    if (!events.length) return;
    liveCursor = events.at(-1).sequence;
    const list = byId("liveEvents");
    const nearEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 50;
    for (const e of visible) {
      const agent = e.event.startsWith("agent.");
      const state = agent ? e.event.split(".")[1] : "completed";
      const tool = agent ? (e.subject || "").split("/").at(-1) : "";
      const label = agent ? (liveToolNames[tool] || tool.replaceAll("_", " ") || "Assistant") : operationLabel(e.event);
      const status = {selected:"Décision · outil retenu",started:"En cours",completed:"Terminé",waiting:"Attente de l’expert",rejected:"Échec"}[state] || state;
      const stamp = new Date(e.at).toLocaleTimeString("fr-TN", {hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
      const key = agent && e.subject ? e.subject : String(e.sequence);
      let group = liveGroups.get(key);
      if (!group) {
        const line = element("li");
        const title = element("strong", label);
        const detail = element("small", "");
        const current = element("small", "");
        const history = element("details");
        history.append(element("summary", "Détail des étapes"));
        history.hidden = true;
        line.append(title, detail, current, history);
        group = {line, detail, current, history, count:0};
        liveGroups.set(key, group);
        line.dataset.key = key;
        list.append(line);
      }
      group.line.dataset.state = state;
      if (state === "selected" && toolDetails[tool]) group.detail.textContent = toolDetails[tool];
      group.detail.hidden = !group.detail.textContent;
      group.current.textContent = status + " · " + stamp;
      group.history.append(element("small", status + " · " + stamp));
      group.history.hidden = ++group.count < 2;
    }
    while (list.children.length > 100) {
      liveGroups.delete(list.firstElementChild.dataset.key);
      list.firstElementChild.remove();
    }
    if (nearEnd) list.scrollTop = list.scrollHeight;
    const progress=await api("/api/cases/"+id);
    if(liveCase===id && progress.id===selectedCase?.id && progress.version>=selectedCase.version) renderLivePlan(progress);
  } catch {
    if (liveCase === id) byId("liveState").textContent = "Activité momentanément indisponible";
  } finally { liveBusy = false; }
}
if (simpleMode) {
  const panel = byId("livePanel"), toggle = byId("liveToggle");
  function setActivityCollapsed(collapsed) {
    panel.dataset.collapsed = String(collapsed);
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.textContent = collapsed ? "Afficher" : "Réduire";
  }
  setActivityCollapsed(matchMedia("(max-width: 950px)").matches);
  toggle.addEventListener("click", () => setActivityCollapsed(panel.dataset.collapsed !== "true"));
  for (const [id, count, name] of [["draftPurchase","purchaseCount","Dépenses"],["draftSale","saleCount","Charges"]]) {
    const input = byId(id);
    input.setAttribute("webkitdirectory", "");
    input.addEventListener("change", () => {
      byId(count).textContent = input.files.length ? input.files.length + " fichier(s) sélectionné(s)" : "Choisir le dossier " + name;
      input.closest(".mission-folder").dataset.selected = String(input.files.length > 0);
    });
  }
  byId("fileMode").addEventListener("click", () => {
    const directory = byId("draftPurchase").hasAttribute("webkitdirectory");
    for (const id of ["draftPurchase","draftSale"]) {
      byId(id).value = "";
      byId(id).closest(".mission-folder").dataset.selected = "false";
      byId(id).toggleAttribute("webkitdirectory", !directory);
    }
    byId("purchaseCount").textContent = directory ? "Choisir les fichiers de dépenses" : "Choisir le dossier Dépenses";
    byId("saleCount").textContent = directory ? "Choisir les fichiers de charges" : "Choisir le dossier Charges";
    byId("fileMode").textContent = directory ? "Choisir des dossiers complets" : "Importer des fichiers séparés";
  });
  setInterval(refreshLive, 1200);
}
byId("missionHistory").addEventListener("click", () => navigate("dossiers"));
byId("menuNewCase").addEventListener("click", () => { byId("missionMenu").open = false; startComposer(); });
byId("missionLogout").addEventListener("click", () => changeSession());
byId("extractedArtifact").addEventListener("click", run(async () => {
  const id = selectedCase.id;
  const artifact = await api(casePath() + "/artifacts/extracted");
  if (selectedCase?.id !== id) return;
  byId("extractedMeta").textContent = artifact.name + " · version " + artifact.data.version + " · " + artifact.data.invoices.length + " pièces";
  byId("extractedContent").textContent = JSON.stringify(artifact.data, null, 2);
  byId("extractedDetails").hidden = false;
  byId("extractedDetails").open = true;
}));
byId("fraudArtifact").addEventListener("click", run(async () => {
  const id = selectedCase.id;
  const artifact = await api(casePath() + "/artifacts/fraud");
  if (selectedCase?.id !== id) return;
  byId("fraudContent").textContent = JSON.stringify(artifact.data, null, 2);
  byId("fraudDetails").hidden = false;
  byId("fraudDetails").open = true;
}));
for (const [button, content, filename] of [
  ["exportExtracted","extractedContent","extracted_invoices.json"],
  ["exportFraud","fraudContent","fraud_report.json"]
]) {
  byId(button).addEventListener("click", () => {
    const value = byId(content).textContent;
    if (!value) return;
    const url = URL.createObjectURL(new Blob([value], {type:"application/json"}));
    const link = document.createElement("a");
    link.href = url; link.download = filename; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}

const routes = {
  dashboard: ["Tableau de bord", "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"],
  dossiers: ["Dossiers comptables", "M3 6h8l2 2h8v12H3z"],
  assistant: ["Assistant IA", "M4 5h16v11H9l-5 4zM8 9h8m-8 3h5"],
  documents: ["Documents", "M6 3h8l4 4v14H6zM13 3v5h5M9 12h6m-6 4h6"],
  fraud: ["Contrôle de fraude", "M12 3l8 3v6c0 4-3 7-8 9-5-2-8-5-8-9V6zM12 8v4m0 4h.01"],
  reports: ["Rapports comptables", "M4 20h16M7 16v-5m5 5V5m5 11V8"],
  audit: ["Journal d’audit", "M6 4h12v16H6zM9 8h6m-6 4h6m-6 4h4"],
  settings: ["Paramètres", "M4 6h16M4 12h16M4 18h16M9 4v4m6 2v4m-5 2v4"],
  create: ["Nouveau dossier"], verification: ["Vérification documentaire"],
  privacy: ["Confidentialité"], analysis: ["Analyse comptable"], processing: ["Traitement de la mission"],
};

const pendingStages = new Set(["review", "fraud_review", "privacy_review", "analysis_review", "report_review", "release_review"]);
const dossierViews = new Set(["assistant", "documents", "verification", "fraud", "privacy", "analysis", "reports", "audit", "processing"]);
const reportStates = new Set(["report_review", "release_review", "released"]);
function syncView() {
  document.body.classList.toggle("invoice-review-mode", activeView === "verification");
  document.body.classList.toggle("hv2-mode", simpleMode && activeView === "fraud");
  document.body.classList.toggle("report-mode", simpleMode && activeView === "reports");
  if (simpleMode) updateMissionPresentation();
  byId("pageName").textContent = routes[activeView][0];
  byId("topContext").textContent = dossierViews.has(activeView) && selectedCase
    ? `${selectedCase.company_name} · ${selectedCase.period}` : "";
  byId("reportDirectory").hidden = Boolean(selectedCase && reportStates.has(selectedCase.state));
  const panels = Array.from(document.querySelectorAll("[data-view]"));
  for (const panel of panels) panel.classList.toggle("off-view", panel.dataset.view !== activeView);
  for (const button of byId("navigation").querySelectorAll("button")) {
    const current = button.dataset.route === activeView
      || (activeView === "verification" && button.dataset.route === "documents")
      || (["privacy", "analysis"].includes(activeView) && button.dataset.route === "assistant");
    if (current) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  const visible = panels.some((panel) => panel.dataset.view === activeView && !panel.hidden);
  const empty = byId("emptyView");
  empty.hidden = visible;
  empty.querySelector("h2").textContent = selectedCase ? "Aucune action à cette étape" : "Sélectionnez un dossier";
  empty.querySelector("p").textContent = selectedCase ? "Consultez l’assistant pour voir la prochaine étape du dossier."
    : "Ouvrez un dossier comptable pour voir ses documents, ses contrôles et son rapport.";
  byId("goDossiers").textContent = selectedCase ? "Ouvrir l’assistant" : "Voir mes dossiers";
  refreshSimpleShell();
}

function navigate(view, focus = true) {
  if (simpleMode && ["privacy", "analysis"].includes(view)) view = "fraud";
  if (view !== "verification") invoiceQueue = null;
  if (view !== "verification" && invoiceRequest) invalidateReview();
  activeView = view;
  byId("workspace").classList.remove("nav-open");
  byId("toggleNav").setAttribute("aria-expanded", String(!mobileNav.matches && !byId("workspace").classList.contains("compact")));
  syncView();
  if (focus) focusSection("main");
  if (view === "audit" && selectedCase) return loadAudit();
}

for (const [route, [label, path]] of Object.entries(routes)) {
  if (!path) continue;
  const button = control("", () => navigate(route), "");
  button.dataset.route = route;
  button.setAttribute("aria-label", label);
  button.title = label;
  button.append(navIcon(path), element("span", label));
  byId("navigation").append(button);
}
byId("goDossiers").addEventListener("click", run(() => navigate(selectedCase ? "assistant" : "dossiers")));
byId("toggleNav").addEventListener("click", () => {
  const shell = byId("workspace");
  const expanded = mobileNav.matches ? shell.classList.toggle("nav-open") : !shell.classList.toggle("compact");
  byId("toggleNav").setAttribute("aria-expanded", String(expanded));
  if (mobileNav.matches && expanded) byId("navigation").querySelector("button").focus();
});
byId("workspace").addEventListener("keydown", (event) => {
  if (event.key === "Escape" && byId("workspace").classList.contains("nav-open")) {
    byId("workspace").classList.remove("nav-open");
    byId("toggleNav").setAttribute("aria-expanded", "false");
    byId("toggleNav").focus();
  }
});
byId("compactNav").addEventListener("change", (event) => {
  byId("workspace").classList.toggle("compact", event.target.checked);
  localStorage.setItem("comptaflow.compact", String(event.target.checked));
});
byId("showToken").addEventListener("change", (event) => { byId("token").type = event.target.checked ? "text" : "password"; });


async function api(path, method = "GET", payload, headers = {}, signal) {
  const options = {signal, method, headers: {Authorization: "Bearer " + token, ...headers}};
  if (payload instanceof File) {
    options.body = payload;
  } else if (payload !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  const result = await fetch(path, options);
  const text = await result.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = null; }
  if (!result.ok) {
    const error = new Error(body?.error || (result.status >= 500
      ? "Le serveur local est momentanément indisponible. Réessayez dans un instant."
      : "La demande a échoué."));
    error.status = result.status;
    if (result.status === 409 && selectedCase && path.startsWith("/api/cases/" + selectedCase.id)
        && !/\/invoices\/[^/]+\/approve$/.test(path)) {
      const staleVersion = selectedCase.version;
      try { await refreshCases(selectedCase.id); } catch { /* keep the original error below */ }
      if (selectedCase && selectedCase.version !== staleVersion) {
        error.message = "Le dossier a été mis à jour. Vérifiez les données affichées puis réessayez votre action.";
      }
    }
    throw error;
  }
  return body;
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

const pageSize = 25;
const pageNumbers = new Map();

function pageRows(id, rows, rerender) {
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const page = Math.min(pageNumbers.get(id) || 1, pageCount);
  pageNumbers.set(id, page);
  const controls = byId(id + "Pages");
  controls.hidden = pageCount < 2;
  const previous = control("Précédent", () => turn(-1));
  const next = control("Suivant", () => turn(1));
  previous.disabled = page === 1;
  next.disabled = page === pageCount;
  const summary = element("span", `Page ${page} sur ${pageCount}`);
  summary.setAttribute("role", "status");
  summary.tabIndex = -1;
  controls.replaceChildren(previous, summary, next);
  function turn(offset) {
    pageNumbers.set(id, page + offset);
    rerender();
    controls.querySelector('[role="status"]').focus();
  }
  return rows.slice((page - 1) * pageSize, page * pageSize);
}

function workflowView(state) {
  if (["intake", "review"].includes(state)) return "documents";
  if (simpleMode && state === "verified") return "processing";
  if (simpleMode && (state === "privacy_review" || state === "privacy_approved" || state.startsWith("analysis_"))) return "fraud";
  if (["fraud_review", "fraud_complete"].includes(state)) return "fraud";
  if (state === "privacy_review") return "privacy";
  if (state === "privacy_approved" || state.startsWith("analysis_")) return "analysis";
  if (reportStates.has(state)) return "reports";
  return "assistant";
}

function canContinueVerification(item) {
  return Boolean(item && !intakeBusy && !unresolvedIntake(item).length && item.invoices.length
    && !item.missing_roles.length && item.invoices.every(invoice => invoice.verified)
    && (item.state === "review" || (item.state === "verified" && item.assessed_intent !== "invoice_review")));
}

// The last explicit approval is the only normal user action needed to leave HV1.
// LangGraph executes the existing deterministic completion and screening tools;
// server-side revision, role, scope and unresolved-intake guards remain authoritative.
async function continueAfterVerification(id) {
  if (!simpleMode || selectedCase?.id !== id || !canContinueVerification(selectedCase)) return false;
  if (verificationHandoff) return true;
  verificationHandoff = id;
  handoffError = null;
  navigate("processing");
  try {
    await coordinate({automatic:true, verificationComplete:true});
    if (selectedCase?.id === id && activeView === "processing") {
      if (canContinueVerification(selectedCase)) {
        handoffError = {id, message:"Le traitement n’a pas atteint l’étape suivante. Réessayez sans revalider les factures."};
      } else {
        navigate(workflowView(selectedCase.state));
      }
    }
  } catch (error) {
    if (selectedCase?.id === id) {
      handoffError = {id, message:"Les confirmations sont enregistrées. Le contrôle n’a pas pu démarrer : " + error.message};
      try {
        await refreshCases(id);
        if (!canContinueVerification(selectedCase) && activeView === "processing") navigate(workflowView(selectedCase.state));
      } catch { /* keep the recovery action visible */ }
    }
  } finally {
    verificationHandoff = null;
    if (selectedCase?.id === id) { updateMissionPresentation(); refreshSimpleShell(); }
  }
  return true;
}

function updateMissionPresentation() {
  const state = selectedCase?.state;
  const intent = selectedCase?.assessed_intent;
  const phase = state === "privacy_review" ? "privacy" : state === "privacy_approved" || state?.startsWith("analysis_") ? "analysis" : "findings";
  const hv2 = byId("hv2Workspace");
  hv2.hidden = !state || !["fraud_review","fraud_complete","privacy_review","privacy_approved"].includes(state) && !state.startsWith("analysis_");
  byId("hv2Progress").hidden = intent === "fraud_review";
  byId("hv2Subtitle").textContent = phase === "findings"
    ? "Examinez les écarts et indiquez les décisions à retenir."
    : phase === "privacy" ? "Les anomalies sont traitées. Vérifiez les données préparées."
    : state === "analysis_sending" ? "Analyse en cours. Aucune nouvelle autorisation n’est requise." : state === "analysis_validated" ? "Les contrôles comptables sont terminés." : "Les données sont protégées. Autorisez l’analyse pour préparer le rapport.";
  for (const step of byId("hv2Progress").children) step.dataset.current = String(step.dataset.phase === phase);
  byId("fraudPanel").hidden = hv2.hidden || phase !== "findings";
  byId("privacyPanel").hidden = hv2.hidden || phase !== "privacy";
  byId("analysisPanel").hidden = hv2.hidden || phase !== "analysis";
  const resume = byId("resumeFromDocuments");
  resume.hidden = !state || ["intake","review"].includes(state);
  if (!resume.hidden) resume.textContent = reportStates.has(state) ? "Revenir au rapport →" : state === "verified" ? "Reprendre la mission →" : "Revenir au contrôle des anomalies →";
  const processing = byId("missionProcessing");
  const continuing = canContinueVerification(selectedCase);
  const busy = verificationHandoff === selectedCase?.id || Boolean(coordinatorRun);
  const done = state === "verified" && intent === "invoice_review";
  const error = handoffError && selectedCase && handoffError.id === selectedCase.id ? handoffError.message : null;
  processing.hidden = state !== "verified" && !continuing;
  byId("processingTitle").textContent = done ? "Vérification terminée" : "Toutes les factures sont vérifiées";
  byId("processingDetail").textContent = done
    ? "Toutes les factures requises sont vérifiées. La mission est terminée."
    : busy ? (intent === "invoice_review" ? "Clôture de la vérification…" : "L’agent lance automatiquement le contrôle des anomalies…")
    : error || "Le traitement peut reprendre sans revalider les factures.";
  byId("resumeMission").hidden = !continuing || busy;
}
async function chooseCase(id, view) {
  if (!(await openCase(id))) return;
  byId("caseList").value = id;
  await navigate(view || workflowView(selectedCase.state));
  if (!view && simpleMode) await continueAfterVerification(id);
}

function renderCases() {
  const query = byId("caseSearch").value.toLocaleLowerCase().trim();
  const company = byId("companyFilter").value;
  const period = byId("periodFilter").value;
  const status = byId("caseStatusFilter").value;
  const visible = cases.filter((item) => (
    (!company || item.company_id === company) && (!period || item.period === period)
    && (!status || item.state === status)
    && `${item.company_name} ${item.period} ${item.mission} ${stageLabel(item.state)}`.toLocaleLowerCase().includes(query)
  ));
  const sort = byId("caseSort").value;
  if (sort === "company") visible.sort((a, b) => a.company_name.localeCompare(b.company_name, "fr"));
  if (sort === "period") visible.sort((a, b) => b.period.localeCompare(a.period));
  const page = pageRows("caseTable", visible, renderCases);
  const dossierLink = item => {
    const cell = element("div", null, "dossier-name");
    cell.append(control(item.company_name, () => chooseCase(item.id)), element("small", item.mission));
    return cell;
  };
  if (simpleMode) {
    const list = element("div", null, "mission-list");
    for (const item of page) {
      const row = element("article", null, "mission-row");
      row.dataset.caseId = item.id;
      const identity = element("div", null, "mission-identity");
      identity.append(element("strong", item.company_name), element("small", item.period + " · " + item.mission));
      const state = element("div", null, "mission-state");
      state.append(element("span", stageLabel(item.state)), element("small", item.verified_count + "/" + item.document_count + " factures vérifiées"));
      const action = control(item.state === "released" ? "Ouvrir le rapport" : "Reprendre", () => chooseCase(item.id));
      row.append(identity, state, action);
      list.append(row);
    }
    byId("caseTable").replaceChildren(page.length ? list : element("p", "Aucune mission ne correspond.", "muted"));
    return;
  }
  byId("caseTable").replaceChildren(page.length ? table(
    ["Société", "Période", "Pièces", "Vérifiées", "Alertes", "État", "Dernière activité", "Rapport"],
    page.map((item) => [
      dossierLink(item), item.period, item.document_count,
      `${item.verified_count}/${item.document_count}`, item.findings ?? "—", stageLabel(item.state),
      dateLabel(item.last_activity), reportStates.has(item.state) ? (item.state === "released" ? "Disponible" : "En attente") : "—",
    ]),
  ) : element("p", "Aucun dossier ne correspond. Vous pouvez créer un dossier ou modifier les filtres.", "muted"));
}

function dashboardList(id, items, empty, view) {
  byId(id).replaceChildren(...(items.length ? items.slice(0, 6).map((item) => {
    const button = control(item.company_name, () => chooseCase(item.id, view), "quiet list-item");
    const action = id === "pendingCases" ? ({
      review: "Vérifier les factures", fraud_review: "Examiner les signalements", privacy_review: "Examiner les données",
      analysis_review: "Autoriser la requête", report_review: "Vérifier le classeur", release_review: "Valider la diffusion"
    }[item.state] || stageLabel(item.state)) : stageLabel(item.state);
    button.append(element("small", `${item.period} · ${action}`));
    return button;
  }) : [element("p", empty, "muted")]));
}

function renderDashboard() {
  const pending = cases.filter((item) => pendingStages.has(item.state));
  metrics("stats", [
    ["Dossiers actifs", cases.filter((item) => !["released", "fraud_complete", "verified"].includes(item.state)).length],
    ["Documents traités", cases.reduce((count, item) => count + item.document_count, 0)],
    ["Factures à vérifier", cases.reduce((count, item) => count + item.document_count - item.verified_count, 0)],
    ["Alertes à traiter", cases.reduce((count, item) => count + (item.unresolved_findings || 0), 0)],
    ["Rapports à approuver", cases.filter((item) => item.state === "report_review").length],
    ["Rapports disponibles", cases.filter((item) => item.state === "released").length],
  ]);
  dashboardList("pendingCases", pending, "Aucune décision en attente.");
  dashboardList("recentCases", cases, "Vos premiers dossiers apparaîtront ici.");
  dashboardList("recentReports", cases.filter((item) => item.state === "released"), "Aucun rapport disponible.", "reports");
  const reports = cases.filter((item) => reportStates.has(item.state));
  byId("reportDirectoryList").replaceChildren(reports.length ? table(
    ["Société", "Période", "État du rapport", "Dernière activité"],
    reports.map((item) => [control(item.company_name, () => chooseCase(item.id, "reports")),
      item.period, stageLabel(item.state), dateLabel(item.last_activity)]),
  ) : element("p", "Les rapports apparaîtront ici après la validation comptable.", "muted"));
  byId("pendingLink").hidden = !pending.length;
  byId("pendingLink").textContent = pending.length + " en attente";
}
byId("pendingLink").addEventListener("click", run(() => navigate("dashboard")));
for (const id of ["caseSearch", "caseSort", "companyFilter", "periodFilter", "caseStatusFilter"]) {
  byId(id).addEventListener("input", () => {
    pageNumbers.delete("caseTable");
    renderCases();
  });
}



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
  const names = {
    invoice_review: "Vérification des factures", fraud_review: "Contrôle ciblé des anomalies",
    accounting_report: "Rapport comptable complet", verify: "Vérifier les pièces",
    tokenize: "Protéger les identifiants", screen_fraud: "Contrôler les anomalies",
    review_privacy: "Examiner les données protégées", approve_analysis: "Autoriser l’analyse",
    validate_analysis: "Contrôler les résultats comptables", review_workbook: "Examiner le classeur",
    release_workbook: "Valider la mise à disposition", request_documents: "Demander les pièces manquantes",
    request_human_verification: "Attendre la confirmation des factures", inspect_missing_fields: "Vérifier les champs manquants",
    complete_verification: "Clore la vérification", inspect_findings: "Préparer les signalements",
    complete_fraud_review: "Clore le contrôle", request_privacy_approval: "Attendre l’approbation des données",
    prepare_privacy: "Préparer les données protégées", prepare_analysis: "Préparer la requête",
    request_human_approval: "Attendre l’autorisation", dispatch_local_analysis: "Effectuer l’analyse locale",
    generate_workbook: "Générer le classeur", request_report_approval: "Attendre la validation du classeur",
    request_release: "Attendre la mise à disposition", finish: "Terminer la mission",
    suggest_source_candidate: "Chercher une valeur dans le texte OCR",
  };
  const flags = {waiting: "En attente", completed: "Terminé", rejected: "Échec"};
  byId("planOverview").replaceChildren(...((state.plan || []).map((step) => element("li", names[step] || label(step)))));
  byId("timeline").replaceChildren(...((state.history || []).map((operation) =>
    element("li", `${names[operation.tool] || label(operation.tool)} · ${flags[operation.status] || operation.status}` +
      (operation.at ? " · " + dateLabel(operation.at) : "")))));
  if (state.pending || state.error) {
    byId("conversation").append(element("p", byId("agentStatus").textContent));
  }
  // The frozen request is authoritative for display; a paused graph retains its original provider.
  updateMode(analysisReview?.mode || state.provider);
}

function renderAssistant(item) {
  byId("attachFromChat").hidden = !["intake","review"].includes(item.state);
  byId("assistantAnalysis").hidden = byId("analysisPanel").hidden;
  byId("assistantContext").textContent = `${item.company_name} · ${item.period}`;
  const purchases = item.invoices.filter((invoice) => invoice.direction === "purchase").length;
  const sales = item.invoices.length - purchases;
  const remaining = item.invoices.filter((invoice) => !invoice.verified).length;
  byId("assistantFiles").replaceChildren(...item.invoices.slice(0, 6).map(invoice =>
    control(invoice.filename || invoice.reference || "Voir la facture", () => openInvoice(invoice.id))));
  byId("assistantDocuments").textContent = `${purchases} achat(s) · ${sales} vente(s) · ${remaining} à vérifier`;
  const turns = item.conversation || [];
  const bubbles = turns.length ? turns.map(([role, message]) => element("p",
    (role === "clarification" ? "Instruction précisée · " : "") + message,
    role === "assistant" ? "" : "expert-message")) : [element("p", item.request, "expert-message")];
  if (item.invoices.length) bubbles.push(element("p", `${item.invoices.length} facture(s) extraite(s). ${remaining} à vérifier.`));
  if (fraudReview?.id === item.id) {
    const review = fraudReview.data;
    bubbles.push(element("p", `${review.findings.length} signalement(s), dont ${review.findings.length - review.dispositions.length} à traiter.`));
  }
  if (item.plan.clarification) bubbles.push(element("p", item.plan.clarification));
  else bubbles.push(element("p", byId("nextAction").textContent));
  if (remaining) {
    const next = item.invoices.find(invoice => !invoice.verified);
    bubbles.push(control("Vérifier " + (next.reference || next.filename || "la pièce suivante"), () => openInvoice(next.id)));
  } else if (["fraud_review","privacy_review","analysis_review","report_review","released"].includes(item.state)) {
    bubbles.push(control("Ouvrir " + stageLabel(item.state).toLocaleLowerCase(), () => navigate(workflowView(item.state))));
  }
  byId("conversation").replaceChildren(...bubbles);
  byId("clarifyOptions").hidden = !["intake", "review"].includes(item.state);
  if (!byId("clarifyOptions").open && !byId("clarifyOptions").hidden) byId("clarify").elements.request.value = item.request;
  const steps = [
    ["Collecte", ["intake"]], ["Vérification", ["review", "verified"]],
    ["Contrôle des anomalies", ["fraud_review", "fraud_complete"]],
    ["Confidentialité", ["privacy_review", "privacy_approved"]],
    ["Analyse", Object.keys(stages).filter((stage) => stage.startsWith("analysis_"))],
    ["Rapport", [...reportStates]],
  ];
  const count = {invoice_review: 2, fraud_review: 3}[item.assessed_intent] || steps.length;
  const selected = steps.findIndex(([, states]) => states.includes(item.state));
  byId("workflowSteps").replaceChildren(...steps.slice(0, count).map(([name], index) => {
    const step = element("li", name + (index < selected ? " · terminé" : index === selected ? " · étape actuelle" : ""));
    if (index === selected) step.setAttribute("aria-current", "step");
    return step;
  }));
}

function updateMode(provider) {
  const mode = provider || analysisReview?.mode || "local";
  byId("modeBadge").textContent = mode === "cloud" ? "Analyse en ligne · Groq" : "Analyse locale · Ollama";
  byId("modeBadge").classList.toggle("warning", mode === "cloud");
}

async function refreshCompanies(companyId) {
  const list = byId("companyList");
  const previous = companyId || list.value;
  companies = await api("/api/companies");
  list.replaceChildren(new Option("Sélectionner une société", ""));
  for (const company of companies) list.add(new Option(company.name, company.id));
  list.value = companies.some((company) => company.id === previous) ? previous : companies.length === 1 ? companies[0].id : "";
  byId("companyOptions").open = companies.length === 0;
  byId("companyHelp").textContent = companies.length ? "" : "Ajoutez la société dont vous allez traiter les factures.";
  byId("companyHelp").hidden = companies.length > 0;
  byId("createCase").disabled = companies.length === 0;
  const items = companies.map((company) => element("li", company.name));
  const lists = [byId("companies"), byId("companyOverview")];
  for (const parent of lists) {
    const list = element("ul");
    list.replaceChildren(...items.map((item) => item.cloneNode(true)));
    parent.replaceChildren(companies.length ? list : element("p", "Aucune société enregistrée.", "muted"));
  }
  optionsFrom("companyFilter", companies.map((item) => [item.id, item.name]), "Toutes les sociétés");
}

async function coordinate({automatic = false, verificationComplete = false} = {}) {
  const requiredHandoff = simpleMode && verificationComplete && canContinueVerification(selectedCase);
  if (!selectedCase || intakeBusy || unresolvedIntake(selectedCase).length || (automatic && !requiredHandoff && (byId("pauseAssistant").checked || byId("deterministicMode").checked))) return;
  const id = selectedCase.id;
  if (coordinatorRun) {
    await coordinatorRun.catch(() => {});
    if (selectedCase?.id === id) await coordinate({automatic, verificationComplete});
    return;
  }
  const form = byId("agentForm");
  const button = form.querySelector("button");
  const provider = form.elements.provider.value;
  button.disabled = true;
  byId("agentStatus").textContent = "L’assistant traite le dossier…";
  const progress = element("p", "L’assistant traite le dossier…");
  progress.setAttribute("role", "status");
  byId("conversation").append(progress);
  const poll = new AbortController();
  const pollProgress = async () => {
    if (poll.signal.aborted || selectedCase?.id !== id) return;
    try {
      const state = await api("/api/cases/" + id + "/agent", "GET", undefined, {}, poll.signal);
      if (!poll.signal.aborted && selectedCase?.id === id && state.stage) {
        progress.textContent = "Dernière étape enregistrée · " + stageLabel(state.stage);
      }
    } catch {
      // The authorized run returns its own success or error.
    }
    if (!poll.signal.aborted) setTimeout(pollProgress, 2000);
  };
  setTimeout(pollProgress, 2000);
  if (simpleMode) {
    byId("hv2Running").hidden = false;
    byId("resumeMission").disabled = true;
    byId("processingDetail").textContent = "L’agent poursuit le traitement.";
    byId("liveState").textContent = "Traitement en cours";
  }
  coordinatorRun = (async () => {
    const url = "/api/cases/" + id;
    const current = await api(url);
    const result = await api(url + "/agent", "POST", {expected_version: current.version, provider});
    if (selectedCase?.id === id) await refreshCases(id);
    if (verificationComplete && result?.error) throw new Error(assistantErrors[result.error] || "L’agent a interrompu le traitement.");
  })();
  try {
    await coordinatorRun;
  } finally {
    poll.abort();
    progress.remove();
    coordinatorRun = null;
    button.disabled = false;
    if (simpleMode) {
      byId("hv2Running").hidden = true;
      byId("resumeMission").disabled = false;
      if (selectedCase?.id === id) { updateMissionPresentation(); refreshSimpleShell(); }
    }
  }
}

const instructions = {
  verified: ["Les factures sont vérifiées. Le dossier ne demande plus d’action."],
  fraud_review: ["Choisissez une décision pour chaque signalement et indiquez pourquoi.", "fraudPanel", "Voir les signalements"],
  fraud_complete: ["Les décisions sont enregistrées. Le contrôle est terminé."],
  privacy_review: ["Examinez les données préparées, puis confirmez qu’elles peuvent servir à l’analyse.", "privacyPanel", "Examiner les données"],
  privacy_approved: ["Les données sont approuvées. La requête d’analyse peut être préparée.", "analysisPanel", "Voir l’analyse"],
  analysis_review: ["Vérifiez la destination et le contenu de la requête avant de l’approuver.", "analysisPanel", "Vérifier la requête"],
  analysis_approved: ["La requête est approuvée. Vérifiez le mode d’envoi dans la section Analyse.", "analysisPanel", "Voir l’analyse"],
  analysis_sending: ["L’analyse est en cours.", "analysisPanel", "Voir l’analyse"],
  analysis_invalid: ["Les résultats n’ont pas passé le contrôle comptable. Ouvrez l’analyse pour voir les actions disponibles.", "analysisPanel", "Voir l’analyse"],
  analysis_uncertain: ["Le résultat de l’analyse est indisponible. Consultez l’état de la requête.", "analysisPanel", "Voir l’analyse"],
  analysis_validated: ["Le contrôle comptable est terminé. Le classeur peut être préparé.", "analysisPanel", "Voir l’analyse"],
  report_review: ["Vérifiez les chiffres et le contenu du classeur, puis approuvez-le.", "workbookPanel", "Vérifier le classeur"],
  release_review: ["Le classeur est approuvé. Rendez-le disponible au téléchargement.", "workbookPanel", "Voir le classeur"],
  released: ["Le rapport est prêt. Vous pouvez télécharger le fichier Excel.", "workbookPanel", "Voir le rapport"],
};

function guideCase(item, remaining) {
  let instruction = instructions[item.state];
  if (!instruction || !item.invoices.length) {
    instruction = !item.invoices.length
      ? ["Sélectionnez Dépenses ou Charges, puis importez vos premières factures."]
      : remaining
        ? ["Ouvrez chaque facture à vérifier et comparez les valeurs avec la pièce d’origine.", "documentList", "Voir les factures à vérifier"]
        : item.missing_roles.length
          ? ["Importez les factures qui manquent pour poursuivre."]
          : ["Les pièces sont vérifiées. L’assistant peut poursuivre le dossier."];
  }
  if (item.state === "verified" && item.assessed_intent !== "invoice_review") {
    instruction = ["Les factures sont vérifiées. Le contrôle des anomalies peut commencer."];
  }
  if (item.state === "fraud_complete" && item.assessed_intent === "accounting_report") {
    instruction = ["Le contrôle est terminé. Les données du rapport peuvent être préparées.", "fraudPanel", "Voir le contrôle"];
  }
  const [text, target, label] = instruction;
  byId("nextAction").textContent = text;
  byId("documentTip").textContent = workflowView(item.state) === "documents" ? text : "Consultez les pièces et les valeurs extraites du dossier.";
  const button = byId("goToStep");
  button.hidden = !target;
  button.dataset.target = target || "";
  button.textContent = label || "";
}

function focusSection(id) {
  const section = byId(id);
  section.focus({preventScroll: true});
  section.scrollIntoView({block: "start"});
}

async function openCase(id) {
  invalidateReview();
  const sequence = ++caseLoad;
  const base = "/api/cases/" + id;
  const item = await api(base);
  if (sequence !== caseLoad) return false;
  const needsFraud = !["intake", "review", "verified"].includes(item.state);
  const needsAnalysis = item.state.startsWith("analysis_") || reportStates.has(item.state);
  const [agentView, fraudView, privacyView, analysisView, workbookView] = await Promise.all([
    api(base + "/agent"),
    needsFraud ? api(base + "/fraud") : null,
    item.state === "privacy_review" ? api(base + "/privacy") : null,
    needsAnalysis ? api(base + "/analysis") : null,
    reportStates.has(item.state) ? api(base + "/workbook") : null,
  ]);
  if (sequence !== caseLoad) return false;
  const previous = selectedCase;
  invalidateReview();
  selectedCase = item;
  if (invoiceQueue && (invoiceQueue.caseId !== id || item.state !== "review")) invoiceQueue = null;
  analysisReview = analysisView;
  privacyReview = privacyView;
  workbook = workbookView;
  if (previous?.id !== id || previous?.version !== item.version) {
    for (const id of ["extractedDetails", "fraudDetails"]) byId(id).hidden = true;
    byId("extractedContent").textContent = "";
    byId("fraudContent").textContent = "";
  }
  if (previous?.id !== id) {
    pageNumbers.delete("invoices");
    pageNumbers.delete("audit");
    byId("question").reset();
    byId("upload").reset();
    byId("uploadResults").replaceChildren();
  }
  const reviewer = item.role === "expert_comptable";
  byId("casePanel").hidden = false;
  byId("reviewPanel").hidden = true;
  byId("fraudPanel").hidden = true;
  byId("privacyPanel").hidden = true;
  byId("analysisPanel").hidden = true;
  byId("workbookPanel").hidden = true;
  byId("agentPanel").hidden = !reviewer;
  const canUpload = ["intake", "review"].includes(item.state);
  const remaining = item.invoices.filter((invoice) => !invoice.verified).length;
  byId("caseHeading").textContent = item.company_name;
  byId("caseSummary").textContent = `${item.period} · ${stageLabel(item.state)}`;
  byId("missing").textContent = canUpload && item.invoices.length > 0 && item.missing_roles.length
    ? "Factures manquantes : " + item.missing_roles.map((role) => ({purchase: "dépenses", sale: "charges"}[role])).join(", ") : "";
  byId("clarification").textContent = canUpload && remaining && item.plan?.missing_fields.length
    ? "Certaines valeurs extraites sont incertaines. Comparez-les à la pièce d’origine." : "";
  byId("upload").hidden = !canUpload;
  byId("reviewIntake").hidden = !canUpload;
  if (!simpleMode) byId("reviewIntake").open = true;
  else if (previous?.id !== id || previous?.version !== item.version) byId("reviewIntake").open = !item.invoices.length || item.missing_roles.length > 0;
  byId("uploadResults").hidden = !canUpload;
  byId("documentList").hidden = !item.invoices.length;
  if (previous?.id !== id || previous.state !== item.state) {
    byId("documentList").open = canUpload || item.state === "verified";
  }
  byId("invoiceCount").textContent = `${item.invoices.length} facture(s) · ${remaining} à vérifier`;
  guideCase(item, remaining);
  byId("finishReview").hidden = !reviewer || item.state !== "review";
  byId("startScreening").hidden = !reviewer || item.state !== "verified" || item.assessed_intent === "invoice_review";
  byId("finishReview").disabled = unresolvedIntake(item).length > 0 || item.missing_roles.length > 0 || item.invoices.some((invoice) => !invoice.verified);
  byId("showAudit").hidden = !reviewer;
  byId("documentsPage").hidden = false;
  byId("auditPage").hidden = false;
  if (fraudView) showFraud(fraudView);
  if (privacyView) {
    byId("privacyStatus").textContent = simpleMode ? "" : "Les noms et coordonnées restent dans l’espace local.";
    renderPrivacy(item, privacyView);
    byId("approvePrivacy").hidden = false;
    byId("privacyPanel").hidden = false;
  }
  if (needsAnalysis || item.state === "privacy_approved") showAnalysis();
  if (workbookView) showWorkbook();
  renderDocuments();
  renderAssistant(item);
  renderAgent(agentView);
  if (previous?.id === id && previous.state !== item.state
      && (activeView === workflowView(previous.state) || activeView === "verification")) {
    await navigate(workflowView(item.state));
  } else {
    syncView();
  }
  return true;
}

async function refreshCases(id) {
  const list = byId("caseList");
  cases = await api("/api/cases");
  list.replaceChildren(new Option("Choisir un dossier", ""));
  for (const item of cases) {
    list.add(new Option(`${item.company_name} · ${item.period} · ${stageLabel(item.state)} · ${item.id.slice(0, 8)}`, item.id));
  }
  list.value = id || "";
  optionsFrom("periodFilter", [...new Set(cases.map((item) => item.period))].sort().reverse().map((period) => [period, period]), "Toutes les périodes");
  optionsFrom("caseStatusFilter", [...new Set(cases.map((item) => item.state))].map((state) => [state, stageLabel(state)]), "Tous les statuts");
  renderCases();
  renderDashboard();
  if (id) await openCase(id);
}

let intakeBusy = false;
const unresolvedIntake = item => (item?.intake_files || []).filter(file => ["pending","failed"].includes(file.status));

async function openManualIntake(item, file, article) {
  if (intakeBusy || selectedCase?.id !== item.id || article.querySelector(".manual-intake")) return;
  const path="/api/cases/"+item.id+"/intake/"+file.id;
  const info=await api(path+"/manual");
  if(selectedCase?.id!==item.id || selectedCase.version!==info.version || !article.isConnected) return;
  const editor=element("section",null,"manual-intake");
  const header=element("div",null,"manual-heading");
  header.append(element("h3","Saisie manuelle de la facture"));
  let url=null, page=1, loading=false, closed=false;
  const dispose=()=>{closed=true;if(url)URL.revokeObjectURL(url);editor.remove();};
  header.append(control("Annuler",dispose));
  editor.append(header);
  const grid=element("div",null,"manual-grid");
  const viewer=element("div",null,"manual-preview");
  const image=document.createElement("img");image.alt="Pièce originale : "+file.filename;
  image.hidden=true;
  const message=element("p","Chargement de la pièce originale…","muted");
  const toolbar=element("div",null,"manual-toolbar");
  const counter=element("span","Page 1 / "+info.pages);
  const previous=control("Précédente",()=>load(page-1));
  const next=control("Suivante",()=>load(page+1));
  const zoom=control("Agrandir",()=>{image.classList.toggle("manual-zoom");});
  toolbar.append(previous,counter,next,zoom);
  if(info.pages===1){previous.hidden=true;next.hidden=true;counter.hidden=true;}
  viewer.append(toolbar,message,image);
  const form=document.createElement("form");form.className="manual-form";
  const field=(parent,name,label,{type="text",required=false,decimal=false}={})=>{
    const wrapper=element("label",label);
    const input=document.createElement("input");input.name=name;input.type=type;input.required=required;
    if(decimal){input.inputMode="decimal";input.placeholder="0,000";input.pattern="-?[0-9]+([.,][0-9]{1,6})?";}
    else if(type==="text")input.maxLength=512;
    wrapper.append(input);parent.append(wrapper);return input;
  };
  const identity=element("div",null,"manual-fields");
  field(identity,"reference","Référence",{required:true});
  field(identity,"issued_on","Date d’émission",{type:"date",required:true});
  const typeLabel=element("label","Type de document");
  const kind=document.createElement("select");kind.name="document_type";
  kind.add(new Option("Facture","invoice"));kind.add(new Option("Avoir","credit_note"));typeLabel.append(kind);identity.append(typeLabel);
  const origin=field(identity,"origin_reference","Facture d’origine (si connue)");
  origin.parentElement.hidden=true;
  kind.addEventListener("change",()=>{origin.parentElement.hidden=kind.value!=="credit_note";});
  form.append(element("p",(file.role==="purchase"?"Dépense":"Charge")+" · TND","muted"),identity);
  const parties=element("div",null,"manual-fields");
  for(const [key,title] of [["supplier","Fournisseur"],["customer","Client"]]){
    field(parties,key+"_name",title,{required:true});
    field(parties,key+"_fiscal",title+" · matricule fiscal");
    field(parties,key+"_bank",title+" · RIB");
  }
  form.append(element("h4","Parties"),parties);
  const lines=element("div",null,"manual-lines");
  function addLine(){
    if(lines.children.length>=200)return;
    const row=element("fieldset",null,"manual-line");
    const legend=element("legend","Ligne de facture");
    row.append(legend);
    const fields=element("div",null,"manual-fields");
    field(fields,"description","Désignation");
    for(const [key,label,required] of [["quantity","Quantité",true],["unit_price","PU HT",true],["discount","Remise",false],["vat_rate","TVA (%)",true],["net","HT déclaré",false],["vat","TVA déclarée",false],["gross","TTC déclaré",false]])field(fields,key,label,{required,decimal:true});
    row.append(fields);
    row.append(control("Supprimer la ligne",()=>{if(lines.children.length>1)row.remove();}));
    lines.append(row);
  }
  addLine();
  form.append(element("h4","Lignes de facture"),lines,control("Ajouter une ligne",addLine));
  const totals=element("div",null,"manual-fields");
  for(const [key,label] of [["net","Total HT"],["vat","Total TVA"],["gross","Total TTC"]])field(totals,"total_"+key,label,{required:true,decimal:true});
  const note=element("p","Recopiez les montants de la pièce tels qu’ils sont imprimés. Les valeurs non lisibles ne doivent pas être inventées.","help");
  const submit=element("button","Enregistrer la facture saisie");submit.type="submit";submit.disabled=true;
  form.append(element("h4","Totaux déclarés"),totals,note,submit);
  grid.append(viewer,form);editor.append(grid);article.append(editor);
  async function load(number){
    if(closed||loading||number<1||number>info.pages)return;
    loading=true;submit.disabled=true;previous.disabled=true;next.disabled=true;image.hidden=true;
    message.hidden=false;message.textContent="Chargement de la pièce…";
    try{
      const response=await fetch(path+"/preview/"+number,{headers:{Authorization:"Bearer "+token}});
      if(!response.ok)throw new Error("Impossible d’afficher cette page.");
      const blob=await response.blob();
      if(closed||!editor.isConnected)return;
      if(url)URL.revokeObjectURL(url);
      url=URL.createObjectURL(blob);image.src=url;await image.decode();
      if(closed||!editor.isConnected)return;
      page=number;counter.textContent="Page "+page+" / "+info.pages;image.hidden=false;message.hidden=true;submit.disabled=false;
    }catch(error){message.textContent=error.message;submit.disabled=true;}
    finally{loading=false;previous.disabled=page<=1;next.disabled=page>=info.pages;}
  }
  form.addEventListener("submit",run(async()=>{
    if(intakeBusy||closed||loading||image.hidden||selectedCase?.id!==item.id)return;
    const value=(parent,key)=>parent.querySelector('[name="'+key+'"]').value.trim();
    const number=(parent,key)=>value(parent,key).replace(",",".");
    const data={type:kind.value,direction:file.role,reference:value(form,"reference"),issued_on:value(form,"issued_on"),currency:"TND",lines:[],totals:{}};
    if(kind.value==="credit_note"&&origin.value.trim())data.origin_reference=origin.value.trim();
    for(const key of ["supplier","customer"]){
      data[key]={name:value(form,key+"_name")};
      for(const [suffix,field] of [["fiscal","fiscal_id"],["bank","bank_account"]])if(value(form,key+"_"+suffix))data[key][field]=value(form,key+"_"+suffix);
    }
    for(const row of lines.children){
      const line={};
      if(value(row,"description"))line.description=value(row,"description");
      for(const key of ["quantity","unit_price","discount","vat_rate","net","vat","gross"])if(value(row,key))line[key]=number(row,key);
      data.lines.push(line);
    }
    for(const key of ["net","vat","gross"])data.totals[key]=number(form,"total_"+key);
    intakeBusy=true;submit.disabled=true;
    try{
      await api(path+"/manual","POST",{expected_version:info.version,source_digest:info.source_digest,data});
      dispose();await refreshCases(item.id);
    }finally{intakeBusy=false;if(editor.isConnected)submit.disabled=false;else renderExtractionSummary();}
  }));
  await load(1);
}

function renderExtractionSummary() {
  const item = selectedCase;
  if (!item) return;
  const files = item.intake_files || [];
  const unresolved = unresolvedIntake(item);
  const excluded = files.filter(file => file.status === "excluded");
  const tracked = new Set(files.filter(file => file.status === "extracted").map(file => file.invoice_id));
  const total = files.length + item.invoices.filter(invoice => !tracked.has(invoice.id)).length;
  const uncertain = item.invoices.filter(invoice => invoice.uncertain_fields > 0).length;
  const manualCount = files.filter(file=>file.status==="extracted"&&file.manual).length;
  const remaining = item.invoices.filter(invoice => !invoice.verified).length;
  const editable = ["intake","review"].includes(item.state) && item.role === "expert_comptable";
  byId("referenceHistoryForm").hidden=!editable;
  byId("referenceHistoryStatus").textContent=item.reference_history?item.reference_history.count+" référence(s) importée(s) et conservée(s) localement.":"Aucun historique externe importé. Les anciens dossiers de cette société restent utilisés.";
  const summary = byId("extractionSummary");
  summary.hidden = !total && !intakeBusy;
  if(simpleMode)renderLivePlan(item);
  if(simpleMode) byId("uploadResults").hidden = !intakeBusy;
  byId("extractionHeading").textContent = intakeBusy ? "Extraction en cours" : "Bilan de l’extraction";
  byId("extractionCounts").textContent = total + " fichier(s) · " + item.invoices.length + " extrait(s) · " + uncertain + " avec champs à vérifier · " + files.filter(file=>file.status==="failed").length + " échec(s) · " + files.filter(file=>file.status==="pending").length + " en attente · " + excluded.length + " exclu(s)" + (manualCount?" · "+manualCount+" saisi(s) manuellement":"");
  const issues = byId("extractionIssues");
  issues.replaceChildren();
  for (const file of [...unresolved,...excluded]) {
    const article = element("article",null,"extraction-issue");
    article.dataset.intakeId = file.id;
    article.dataset.status = file.status;
    article.append(element("strong",file.filename),element("small", (file.role === "purchase" ? "Dépense" : "Charge") + " · " + (file.format || file.filename.split(".").at(-1) || "Format inconnu").toUpperCase()));
    article.append(element("p",file.reason || (file.status==="pending" ? "Extraction interrompue ou fichier non encore traité." : "Fichier non extrait.")));
    if(file.status==="excluded") article.append(element("p",file.decision_reason?"Exclu par l’expert : "+file.decision_reason:"Exclu par l’expert","muted"));
    const actions=element("div",null,"extraction-actions");
    const path="/api/cases/"+item.id+"/intake/"+file.id;
    const visual=file.has_source && (["jpeg","png","pdf","image"].includes(file.format)||/\.(jpe?g|png|pdf)$/i.test(file.filename));
    const secondary=editable&&file.status!=="excluded"&&visual ? element("div",null,"extraction-actions") : actions;
    if(file.has_source) secondary.append(control("Pièce originale",async()=>{
      const result=await fetch(path+"/source",{headers:{Authorization:"Bearer "+token}});
      if(!result.ok) throw new Error("La pièce originale est indisponible.");
      const url=URL.createObjectURL(await result.blob());
      const link=document.createElement("a"); link.href=url;link.download=file.filename;link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }));
    if(editable && file.status!=="excluded"){
      if(file.has_source) {
        const retry=control("Réessayer",()=>resolveIntake(item,file));
        retry.disabled=intakeBusy; secondary.append(retry);
      }
      const replace=element("label","Remplacer","intake-replace");
      const input=document.createElement("input");input.type="file";input.accept=".pdf,.jpg,.jpeg,.png,.json,.xml,.xlsx";
      input.setAttribute("aria-label","Remplacer "+file.filename);input.disabled=intakeBusy;
      input.addEventListener("change",run(async()=>{if(input.files[0])await resolveIntake(item,file,input.files[0]);}));
      replace.append(input);secondary.append(replace);
      if(visual){
        const manual=control("Voir et saisir manuellement",()=>openManualIntake(item,file,article),"");
        manual.disabled=intakeBusy;actions.append(manual);
      }
      const exclude=control("Exclure",async()=>{
        if(intakeBusy || selectedCase?.id!==item.id) return;
        intakeBusy=true;exclude.disabled=true;
        try{
          await api(path+"/exclude","POST",{expected_version:selectedCase.version});
          await refreshCases(item.id);
        }finally{intakeBusy=false;renderExtractionSummary();}
        if(selectedCase?.id===item.id&&!unresolvedIntake(selectedCase).length&&!selectedCase.invoices.some(invoice=>!invoice.verified)) {
          if(!await continueAfterVerification(item.id)) await coordinate({automatic:true});
        }
      });
      exclude.dataset.action="exclude";exclude.disabled=intakeBusy;actions.append(exclude);
    }
    article.append(actions);
    if(secondary!==actions){
      const options=element("details",null,"intake-secondary");
      options.append(element("summary","Autres options"),secondary);
      article.append(options);
    }
    issues.append(article);
  }
  const button=byId("startVerification");
  button.hidden=!editable||!remaining;
  button.disabled=intakeBusy||unresolved.length>0;
  button.textContent=item.invoices.some(invoice=>invoice.verified)?"Reprendre la vérification":"Commencer la vérification";
  byId("verificationHint").textContent=intakeBusy?"L’agent analyse les fichiers.":unresolved.length?"Résolvez ou excluez les fichiers non extraits avant de continuer.":remaining?remaining+" facture(s) restante(s) à vérifier.":item.invoices.length && item.missing_roles.length?"Toutes les factures extraites sont vérifiées. Ajoutez les pièces "+item.missing_roles.map(role=>role==="purchase"?"de dépenses":"de charges").join(" et ")+" manquantes.":item.invoices.length?"Toutes les factures extraites ont été vérifiées.":"Aucune facture exploitable.";
}

async function resolveIntake(item,file,replacement) {
  if(intakeBusy||selectedCase?.id!==item.id)return;
  if(replacement&&(!replacement.size||replacement.size>fileLimit))throw new Error("Choisissez un fichier de 1 octet à 5 Mio.");
  intakeBusy=true;renderExtractionSummary();
  try {
    const headers={"X-Case-Version":selectedCase.version,"X-Agent-Routing":byId("deterministicMode").checked?"0":"1"};
    if(replacement)headers["X-Document-Name"]=encodeURIComponent(replacement.name);
    await api("/api/cases/"+item.id+"/intake/"+file.id+"/retry","POST",replacement,headers);
  } finally {
    try{if(selectedCase?.id===item.id)await refreshCases(item.id);}
    finally{intakeBusy=false;renderExtractionSummary();}
  }
  if(selectedCase?.id===item.id&&!unresolvedIntake(selectedCase).length&&selectedCase.invoices.length&&!selectedCase.invoices.some(invoice=>!invoice.verified)) {
    if(!await continueAfterVerification(item.id)) await coordinate({automatic:true});
  }
}
byId("referenceHistoryForm").addEventListener("submit",run(async event=>{
  const item=selectedCase;
  const file=event.target.elements.file.files[0];
  if(!item||!file||intakeBusy)return;
  const button=event.target.querySelector("button");
  button.disabled=true;
  try{
    await api("/api/cases/"+item.id+"/reference-history","POST",file,{"X-Case-Version":item.version});
    if(selectedCase?.id===item.id)await refreshCases(item.id);
  }finally{button.disabled=false;}
}));
function renderDocuments() {
  if (!selectedCase) return;
  renderExtractionSummary();
  const query = byId("documentSearch").value.toLocaleLowerCase().trim();
  const status = byId("documentStatus").value;
  const matching = selectedCase.invoices.filter((invoice) =>
    (!status || invoice.verified === (status === "verified")) &&
    [invoice.filename, invoice.reference, invoice.supplier, invoice.customer].some((value) => (value || "").toLocaleLowerCase().includes(query)));
  const invoices = pageRows("invoices", matching, renderDocuments);
  if (!invoices.length) {
    byId("invoices").replaceChildren(element("p", query || status ? "Aucune facture ne correspond." : "Les factures importées apparaîtront ici.", "muted"));
    return;
  }
  const review = fraudReview?.id === selectedCase.id ? fraudReview.data : null;
  const grid = simpleMode ? table(["Facture", "Description", "HT", "TVA", "TTC", "Vérification"], invoices.map(invoice => {
    const summary = element("div", null, "invoice-summary");
    summary.append(
      control(invoice.filename || invoice.reference || "Ouvrir la facture", () => openInvoice(invoice.id)),
      element("small", [invoice.reference, invoice.id.slice(0,8)].filter(Boolean).join(" · ")),
      element("small", [invoice.direction === "purchase" ? "Dépense" : "Charge", (invoice.direction === "sale" ? invoice.customer : invoice.supplier), invoice.issued_on].filter(Boolean).join(" · "))
    );
    return [summary, invoice.description, money(invoice.totals.net), money(invoice.totals.vat), money(invoice.totals.gross),
      element("span", invoice.verified ? "Vérifiée" : "À vérifier", "invoice-state")];
  })) : table(["Fichier", "ID", "Description", "Référence", "Fournisseur", "Date", "HT", "TVA", "TTC", "État", "Alertes"], invoices.map((invoice) => [
    control(invoice.filename || (invoice.verified ? "Consulter la facture" : "Vérifier la facture"), () => openInvoice(invoice.id)),
    invoice.id.slice(0, 8), invoice.description, invoice.reference, (invoice.direction === "sale" ? invoice.customer : invoice.supplier), invoice.issued_on,
    money(invoice.totals.net), money(invoice.totals.vat), money(invoice.totals.gross),
    `Extraite · ${invoice.verified ? "Vérifiée" : "À vérifier"}`,
    review ? review.findings.filter((finding) => finding.invoices.some(([id]) => id === invoice.id)).length : "—",
  ]));
  for (const [index, row] of Array.from(grid.querySelectorAll("tbody tr")).entries()) {
    row.className = "invoice";
    row.dataset.direction = invoices[index].direction;
    row.dataset.verified = invoices[index].verified;
  }
  byId("invoices").replaceChildren(grid);
}
for (const id of ["documentSearch", "documentStatus"]) {
  byId(id).addEventListener("input", () => {
    pageNumbers.delete("invoices");
    renderDocuments();
  });
}
byId("assistantDocs").addEventListener("click", run(() => navigate("documents")));
byId("assistantAnalysis").addEventListener("click", run(() => navigate("analysis")));

let privacyChoiceCase = null;
function updatePrivacyChoice() {
  const cloud = byId("privacyProvider").value === "cloud";
  const protect = byId("privacyProtect");
  if (cloud) protect.checked = true;
  protect.disabled = cloud;
  byId("privacyPolicyHint").textContent = cloud
    ? "Protection obligatoire. La requête exacte devra être approuvée avant tout envoi externe."
    : protect.checked ? "Protection supplémentaire active. Analyse sur le modèle local uniquement."
    : "Les références et noms seront accessibles au modèle local. Aucun envoi externe prévu ; les RIB et pièces originales restent exclus.";
  byId("privacyComparison").hidden = !protect.checked;
  byId("privacyProjectionHint").textContent = protect.checked
    ? "Vérifiez la projection minimale et les montants qui servent au contrôle comptable."
    : "La projection technique reste utilisée pour relier les preuves et vérifier les écritures. La requête locale inclura aussi les références et noms.";
  byId("approvePrivacy").textContent = cloud ? "Préparer la requête cloud protégée" : protect.checked ? "Préparer l’analyse locale protégée" : "Préparer l’analyse locale sans pseudonymisation";
}
byId("privacyProvider").addEventListener("change", updatePrivacyChoice);
byId("privacyProtect").addEventListener("change", updatePrivacyChoice);
function updateRetryPrivacy() {
  const form = byId("prepareAnalysis");
  const cloud = form.elements.mode.value === "cloud";
  if (cloud) form.elements.pseudonymize.checked = true;
  form.elements.pseudonymize.disabled = cloud;
  byId("retryPrivacyHint").textContent = cloud ? "Protection obligatoire avant envoi externe." : "Protection facultative, traitement local uniquement.";
}
byId("prepareAnalysis").elements.mode.addEventListener("change", updateRetryPrivacy);

function renderPrivacy(item, review) {
  if (privacyChoiceCase !== item.id) {
    privacyChoiceCase = item.id;
    byId("privacyProvider").value = byId("agentForm").elements.provider.value || "local";
    byId("privacyProtect").checked = true;
  }
  updatePrivacyChoice();
  const data = JSON.parse(review.body);
  const excluded = data.invoices.filter((invoice) => invoice.category_code === "excluded").length;
  byId("privateSummary").replaceChildren(table(
    ["Référence", "Sens", "TTC"], item.invoices.map((invoice) =>
      [invoice.reference, invoice.direction === "purchase" ? "Dépense" : "Charge", money(invoice.totals.gross)]),
  ));
  entries("protectedSummary", [
    ["Factures incluses", data.invoices.length - excluded], ["Factures exclues", excluded],
    ["Pseudonymisés", "Identifiants de factures et références des preuves"],
    ["Retirés", "Pièces originales, identités, coordonnées bancaires et texte libre"],
    ["Contrôle de confidentialité", "Projection contrôlée lors de la préparation"],
    ["Destination", "À autoriser à l’étape suivante. Ollama local par défaut."],
    ["Correspondances", "Chiffrées dans le dossier local. Seuls les champs autorisés seront restaurés dans le classeur."],
    ["Empreinte de la projection", "SHA-256 " + review.digest],
  ]);
  byId("privacyBody").textContent = JSON.stringify(data, null, 2);
  const before=element("div",null,"privacy-side");
  const after=element("div",null,"privacy-side");
  before.append(element("h3","Sur cet ordinateur"),element("p","Originaux, noms, matricules et RIB conservés localement"));
  const sample=item.invoices.find(invoice=>invoice.id===review.local_comparison?.invoice_id);
  if(sample)before.append(element("p",sample.reference||sample.filename),element("p",sample.direction==="sale"?sample.customer:sample.supplier),element("p",money(sample.totals.gross)));
  after.append(element("h3","Projection protégée"),element("p","Identifiants pseudonymes, sens et montants nécessaires uniquement"));
  // Match the selected sample using the server-authenticated local comparison.
  const protectedSample=data.invoices.find(invoice=>invoice.token===review.local_comparison?.token);
  if(protectedSample)after.append(element("p",protectedSample.token),element("p","Identités et RIB : retirés"),element("p",protectedSample.lines.length+" ligne(s) protégée(s)"));
  byId("privacyComparison").replaceChildren(before,after);
  byId("privacyComparison").append(element("small","Même facture avant et après protection. Correspondance conservée localement ; aucun envoi à ce stade.","muted"));
}

const amounts = {net: "Montant HT", vat: "TVA", gross: "Montant TTC"};
const fields = {
  "/reference": "Référence", "/issued_on": "Date d’émission",
  "/totals/net": amounts.net, "/totals/vat": amounts.vat, "/totals/gross": amounts.gross,
};
const lineFields = {
  ...amounts, description: "Description", quantity: "Quantité", unit_price: "Prix unitaire",
  discount: "Remise", vat_rate: "Taux de TVA",
};
const fieldLabel = (path) => {
  const [, group, index, name] = path.split("/");
  if (group === "lines" && lineFields[name]) return `Ligne ${Number(index) + 1} · ${lineFields[name]}`;
  return fields[path];
};

const evidenceLabels = {observed: "Observé", missing: "Manquant", uncertain: "Incertain", corrected: "Corrigé"};

function fieldEvidence(invoice, path) {
  return invoice.evidence.find((item) => item.field === path);
}

async function focusEvidence(evidence) {
  if (!sourceReady || !review?.invoice.evidence.includes(evidence)) return;
  const field = byId("correction").elements.field;
  if (!byId("correctionOptions").hidden && Array.from(field.options).some((option) => option.value === evidence.field)) {
    field.value = evidence.field;
    showCorrectionHelp();
  }
  if (evidence.source.page && evidence.source.box) {
    byId("sourceAnchor").value = evidence.id;
    await showSourceAnchor();
  }
}

function renderInvoiceFields(invoice) {
  const rows = [
    ["Identification", null, null], [fields["/reference"], invoice.reference, "/reference"],
    [fields["/issued_on"], invoice.issued_on, "/issued_on"], ["Devise", invoice.currency, "/currency"],
    ["Parties et fiscalité", null, null], ["Fournisseur", invoice.supplier?.name, "/supplier/name"],
    ["Identifiants fiscaux du fournisseur", invoice.supplier?.fiscal_ids.map((item) => item.value).join(", "), "/supplier/fiscal_id"],
    ["Client facturé", invoice.customer?.name, "/customer/name"],
    ["Identifiants fiscaux du client", invoice.customer?.fiscal_ids.map((item) => item.value).join(", "), "/customer/fiscal_id"],
    ["Totaux", null, null],
    ...Object.entries(amounts).map(([key, label]) => [label, money(invoice.declared[key]), "/totals/" + key]),
  ];
  const content = document.createDocumentFragment();
  let group;
  const totalsIndex = rows.findIndex(([name, , field]) => name === "Totaux" && !field);
  const visibleRows = simpleMode && totalsIndex >= 0
    ? [...rows.slice(totalsIndex), ...rows.slice(0, totalsIndex)] : rows;
  for (const [name, value, field] of visibleRows) {
    if (!field) {
      group = element("dl");
      content.append(element("h4", name, "field-group"), group);
      continue;
    }
    const row = element("div");
    const term = element("dt");
    const link = fieldEvidence(invoice, field);
    if (link?.source.box) term.append(control(name, () => focusEvidence(link)));
    else term.textContent = name;
    row.dataset.status = link?.status || "";
    const status = link && (link.source.method==="manual" && link.status!=="missing" ? "Saisi manuellement" : evidenceLabels[link.status]);
    const alternative = link?.source.box && review?.source?.rows?.some(row =>
      row.recognizer === "local-arabic-glyphs" && row.page === link.source.page &&
      row.box.every((v, i) => Number(v) === Number(link.source.box[i])));
    const confidence = alternative ? " · lecture optique alternative à vérifier" : link?.confidence == null ? "" : ` · confiance OCR ${Math.round(Number(link.confidence) * 100)} %`;
    const source = link?.source.page ? ` · page ${link.source.page}` : "";
    const description = element("dd");
    description.append(element("span", value || "Non renseigné", "field-value"));
    if (status || confidence || source) description.append(element("small", [status, confidence.replace(/^ · /, ""), source.replace(/^ · /, "")].filter(Boolean).join(" · "), "field-evidence"));
    row.append(term, description);
    group.append(row);
  }
  byId("invoiceFields").replaceChildren(content);
  byId("invoiceLines").replaceChildren(invoice.lines.length ? table(
    ["Description", "Qté", "P. unitaire", "HT", "Taux TVA", "TVA", "TTC"],
    invoice.lines.map((line, index) => [
      ...["description", "quantity", "unit_price", "net", "vat_rate", "vat", "gross"].map((key) => {
        const label = ["unit_price", "net", "vat", "gross"].includes(key) ? money(line[key]) : line[key] ?? "—";
        const evidence = fieldEvidence(invoice, `/lines/${index}/${key}`);
        return evidence?.source.box ? control(label, () => focusEvidence(evidence)) : label;
      }),
    ]),
  ) : element("p", "Aucune ligne extraite.", "muted"));
  byId("invoiceVat").replaceChildren(invoice.declared.vat_by_rate.length ? table(
    ["Taux", "TVA"], invoice.declared.vat_by_rate.map((row) => [row.rate + " %", money(row.value)]),
  ) : element("p", "Ventilation de TVA indisponible.", "muted"));
  byId("correctionsHistory").replaceChildren(invoice.corrections.length ? table(
    ["Champ", "Avant", "Après", "Motif", "Par", "Date"], invoice.corrections.map((item) =>
      [fieldLabel(item.field) || item.field, item.original, item.revised, item.explanation, item.actor, dateLabel(item.corrected_at)]),
  ) : element("p", "Aucune correction enregistrée.", "muted"));
}

function showCorrectionHelp() {
  const field = byId("correction").elements.field.value;
  const original = field && review ? field.slice(1).split("/").reduce((value, key) =>
    value?.[key], {...review.invoice, totals: review.invoice.declared}) : null;
  byId("originalValue").textContent = field ? "Valeur extraite : " + (original ?? "Manquante") : "";
  byId("candidate").textContent = "";
  const source = review?.invoice.evidence.find((item) => item.field === field);
  const supported = source?.source.box && ["missing", "uncertain"].includes(source.status);
  byId("suggestCorrection").hidden = !supported || selectedCase.state !== "review";
  byId("valueHelp").textContent = field === "/issued_on" ? "Ex. 2026-12-05"
    : !field || field.endsWith("/description") || field === "/reference" ? "" : "Ex. 119.000. Laissez vide pour effacer la valeur.";
}

function invalidateReview() {
  invoiceRequest?.abort();
  invoiceRequest = null;
  review = null;
  sourceReady = false;
  byId("reviewPanel").hidden = true;
  byId("sourceImage").removeAttribute("src");
  byId("sourceImage").hidden = true;
  byId("sourceBox").hidden = true;
  byId("approve").disabled = true;
  sourcePreviewRequest?.abort();
  if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  sourceUrl = null;
  currentSourcePage = 0;
}

async function openInvoice(id) {
  if (selectedCase.state === "review" && (intakeBusy || unresolvedIntake(selectedCase).length)) throw new Error("Résolvez les fichiers non extraits avant de vérifier les factures.");
  if (invoiceQueue && invoiceQueue.caseId !== selectedCase?.id) invoiceQueue = null;
  invalidateReview();
  const generation = caseLoad;
  const dossier = selectedCase.id;
  const controller = new AbortController();
  invoiceRequest = controller;
  let item;
  try {
    item = await api(invoicePath(id), "GET", undefined, {}, controller.signal);
  } catch (error) {
    if (controller.signal.aborted) return;
    throw error;
  }
  if (controller.signal.aborted || generation !== caseLoad || selectedCase?.id !== dossier || item.invoice.id !== id) return;
  review = item;
  byId("previousInvoice").disabled = selectedCase.invoices[0].id === id;
  byId("nextInvoice").disabled = selectedCase.invoices.at(-1).id === id;
  byId("reviewIdentity").textContent = (item.invoice.reference || "Facture") + " · Révision " + item.invoice.revision;
  const invoiceSummary = selectedCase.invoices.find(invoice => invoice.id === id);
  byId("sourceLabel").textContent = invoiceSummary?.filename || "";
  byId("approve").textContent = "Confirmer cette facture";
  byId("approvalHint").textContent = "Comparez les valeurs avec la pièce originale.";
  byId("queueHint").hidden = !invoiceQueue;
  byId("queueHint").textContent = invoiceQueue ? invoiceQueue.ids.length + " facture(s) restante(s) · Vérifiez la pièce puis confirmez." : "";
  const uncertain = review.invoice.evidence.filter(link =>
    ["missing", "uncertain"].includes(link.status) && fieldLabel(link.field));
  byId("uncertainCount").textContent = uncertain.length + " champ(s) à vérifier";
  let cursor = -1;
  for (const [name, delta] of [["nextUncertain", 1], ["previousUncertain", -1]]) {
    const button = byId(name);
    button.disabled = !uncertain.length;
    button.onclick = run(async () => {
      if (!sourceReady || !uncertain.length) return;
      cursor = (Math.max(cursor, delta < 0 ? 0 : -1) + delta + uncertain.length) % uncertain.length;
      const link = uncertain[cursor];
      byId("correctionOptions").open = true;
      await focusEvidence(link);
      if (review === item) byId("correction").elements.field.focus();
    });
  }
  const positioned = review.invoice.evidence.filter((item) => item.source.page && item.source.box);
  const sourceDetails = document.createElement("details");
  sourceDetails.open = positioned.length === 0;
  const sourceLabel = document.createElement("summary");
  sourceLabel.textContent = "Voir le contenu de la pièce";
  const sourceText = document.createElement("pre");
  sourceText.textContent = typeof review.source?.content === "string" ? review.source.content : JSON.stringify(review.source, null, 2);
  sourceDetails.append(sourceLabel, sourceText);
  byId("source").replaceChildren(sourceDetails);
  byId("revision").textContent = JSON.stringify(review.invoice, null, 2);
  const correction = byId("correction");
  correction.reset();
  const editable = [...new Set(review.invoice.evidence.map((item) => item.field))].filter(fieldLabel);
  correction.elements.field.replaceChildren(new Option("Choisissez un champ", ""), ...editable.map((field) =>
    new Option(fieldLabel(field), field)));
  byId("correctionOptions").open = false;
  byId("correctionOptions").hidden = !editable.length || ["analysis_sending", "released"].includes(selectedCase.state);
  showCorrectionHelp();
  renderInvoiceFields(review.invoice);
  byId("approve").disabled = true;
  byId("reviewPanel").hidden = false;
  const selection = byId("sourceAnchor");
  selection.replaceChildren(new Option("Sélectionner un repère", ""), ...positioned.map((item) =>
    new Option(`${fieldLabel(item.field) || item.field} · page ${item.source.page}`, item.id)));
  const pageSelect = byId("sourcePage");
  pageSelect.replaceChildren(...Array.from({length: review.pages}, (_, index) => new Option("Page " + (index + 1), index + 1)));
  byId("sourceVisual").hidden = review.pages === 0;
  byId("sourceBox").hidden = true;
  byId("sourceZoom").value = simpleMode ? "page" : "width";
  setZoom();
  navigate("verification");
  if (review.pages) await loadSourcePage(1);
  else {
    // Structured formats present their source directly, with no visual page.
    setReviewReady(item);
  }
}

function setReviewReady(active) {
  if (review !== active) return;
  sourceReady = true;
  byId("invoiceFields").inert = false;
  byId("reviewPanel").setAttribute("aria-busy", "false");
  byId("correction").inert = false;
  const invoice = selectedCase?.invoices.find(row => row.id === active.invoice.id);
  byId("approve").disabled = selectedCase?.state !== "review" || !invoice || invoice.verified || intakeBusy || unresolvedIntake(selectedCase).length > 0;
  byId("approvalHint").textContent = invoice?.verified ? "Cette révision est déjà confirmée." : "Comparez les valeurs avec la pièce originale.";
}
let requestedSourcePage = 1;
byId("retryPreview").addEventListener("click", run(() => loadSourcePage(requestedSourcePage)));

async function loadSourcePage(page) {
  if (!review || !Number.isInteger(page) || page < 1 || page > review.pages) return;
  if (sourceReady && sourceUrl && page === currentSourcePage) return;
  requestedSourcePage = page;
  sourcePreviewRequest?.abort();
  const controller = new AbortController();
  sourcePreviewRequest = controller;
  const active = review;
  sourceReady = false;
  byId("invoiceFields").inert = true;
  byId("reviewPanel").setAttribute("aria-busy", "true");
  byId("sourceImage").removeAttribute("src");
  byId("sourceImage").hidden = true;
  byId("sourceBox").hidden = true;
  if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  sourceUrl = null;
  byId("previewState").hidden = false;
  byId("previewMessage").textContent = "Chargement de la pièce…";
  byId("retryPreview").hidden = true;
  byId("approvalHint").textContent = "La confirmation sera disponible après affichage de la pièce.";
  byId("approve").disabled = true;
  byId("correction").inert = true;
  currentSourcePage = 0;
  try {
    const binding = new URLSearchParams({document: active.document_id, source: active.source_digest, revision: active.digest});
    const response = await fetch(invoicePath(active.invoice.id) + "/page/" + page + "?" + binding, {
      signal: controller.signal, headers: {Authorization: "Bearer " + token},
    });
    if (!response.ok) throw new Error(response.status === 409
      ? "La révision a changé. Retournez aux factures et ouvrez la nouvelle révision."
      : "Aperçu indisponible (HTTP " + response.status + "). Réessayez.");
    const blob = await response.blob();
    if (blob.type !== "image/png") throw new Error("Le serveur n’a pas renvoyé une image valide.");
    if (controller.signal.aborted) return;
    if (sourceUrl) URL.revokeObjectURL(sourceUrl);
    sourceUrl = URL.createObjectURL(blob);
    const img = byId("sourceImage");
    img.src = sourceUrl;
    await img.decode();
    if (controller.signal.aborted || review !== active) return;
    img.hidden = false;
    byId("previewState").hidden = true;
    setReviewReady(active);
    currentSourcePage = page;
    byId("sourcePage").value = page;

  } catch (error) {
    if (!controller.signal.aborted && review === active) {
      byId("sourceImage").hidden = true;
      byId("sourceImage").removeAttribute("src");
      if (sourceUrl) URL.revokeObjectURL(sourceUrl);
      sourceUrl = null;
      byId("reviewPanel").setAttribute("aria-busy", "false");
      byId("previewState").hidden = false;
      byId("previewMessage").textContent = error.message || "Aperçu indisponible.";
      byId("retryPreview").hidden = false;
      byId("approvalHint").textContent = "Confirmation indisponible : affichez d’abord la pièce originale.";
    }
  }
}

async function showSourceAnchor() {
  const id = byId("sourceAnchor").value;
  const active = review;
  if (!active) return;
  const anchor = review.invoice.evidence.find((item) => item.id === id)?.source;
  const marker = byId("sourceBox");
  marker.hidden = true;
  if (!anchor?.box) return;
  await loadSourcePage(anchor.page);
  if (review !== active || !sourceReady || byId("sourceAnchor").value !== id) return;
  marker.hidden = false;
  const [left, top, right, bottom] = anchor.box.map(Number);
  Object.assign(marker.style, {
    left: `${100 * left}%`, top: `${100 * top}%`,
    width: `${100 * (right - left)}%`, height: `${100 * (bottom - top)}%`,
  });
}
function setZoom() {
  const zoom = byId("sourceZoom").value;
  byId("sourceVisual").dataset.zoom = zoom;
  byId("sourceImage").style.maxWidth = zoom === "125" || zoom === "175" ? "none" : "";
}
byId("sourceAnchor").addEventListener("change", run(showSourceAnchor));
byId("sourcePage").addEventListener("change", run(async (event) => {
  byId("sourceAnchor").value = "";
  byId("sourceBox").hidden = true;
  await loadSourcePage(Number(event.target.value));
}));
byId("sourceZoom").addEventListener("change", setZoom);
byId("sourceImage").addEventListener("click", run(async (event) => {
  const rect = event.target.getBoundingClientRect();
  const point = [(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height];
  const link = review.invoice.evidence.find((item) => {
    if (item.source.page !== currentSourcePage || !item.source.box) return false;
    const [left, top, right, bottom] = item.source.box.map(Number);
    return left <= point[0] && point[0] <= right && top <= point[1] && point[1] <= bottom;
  });
  if (link) await focusEvidence(link);
}));

const fraudRules = {
  duplicate: "Doublon exact", arithmetic: "Écart arithmétique", vat: "Incohérence de TVA",
  near_duplicate: "Doublon potentiel", bank_change: "Changement de RIB",
  abnormal_amount: "Montant inhabituel", supplier_behavior: "Fréquence inhabituelle du fournisseur",
  outside_period: "Facture hors période", incomplete_data: "Contrôle incomplet", credit_without_origin: "Avoir sans origine vérifiée",
  below_threshold:"Montant proche du seuil",unknown_supplier:"Fournisseur hors registre",related_party:"Partie liée",
};

function showFraud(data) {
  fraudReview = {id: selectedCase.id, data};
  optionsFrom("fraudRule", [...new Set(data.findings.map((item) => item.rule))].map((rule) => [rule, fraudRules[rule]]), "Toutes les règles");
  renderFraud();
}

function renderFraud() {
  if (fraudReview?.id !== selectedCase?.id) return;
  const report = fraudReview.data;
  const rule = byId("fraudRule").value;
  const status = byId("fraudStatus").value;
  const decisions = new Map(report.dispositions.map((decision) => [decision.finding_id, decision]));
  const pending = selectedCase.state === "fraud_review";
  const findings = byId("findings");
  findings.replaceChildren();
  byId("historyStatus").textContent =
    `${report.findings.length} signalement(s) · ${report.insufficient_history.length} contrôle(s) avec historique insuffisant`;
  metrics("fraudMetrics", simpleMode ? [
    ["À traiter", report.findings.length - decisions.size], ["Traités", decisions.size], ["Signalements", report.findings.length],
  ] : [
    ["Signalements", report.findings.length], ["Risque élevé", report.findings.filter((item) => item.risk === "high").length],
    ["Risque modéré", report.findings.filter((item) => item.risk === "medium").length],
    ["À traiter", report.findings.length - decisions.size], ["Factures exclues", new Set(report.findings
      .filter((item) => decisions.get(item.id)?.decision === "exclude").map((item) => item.invoices[0][0])).size],
  ]);
  const groups = new Map();
  for (const finding of report.findings) {
    const id = finding.invoices[0][0];
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(finding);
  }
  const shownGroups = [...groups].filter(([, group]) =>
    (!rule || group.some(finding => finding.rule === rule)) &&
    (!status || group.every(finding => decisions.has(finding.id)) === (status === "resolved")));
  const shown = shownGroups.flatMap(([, group]) => group);
  const cards = new Map();
  if (!shown.length) findings.append(element("p", report.findings.length ? "Aucun signalement ne correspond aux filtres." : "Aucune anomalie détectée par les contrôles réalisés.", "fraud-empty"));
  if (report.findings.length && !simpleMode) findings.prepend(element("p", "Ces signalements indiquent des écarts à vérifier.", "help"));
  for (const finding of shown) {
    const invoiceId = finding.invoices[0][0];
    if (!cards.has(invoiceId)) {
      const groupCard = element("article", null, "flagged-invoice");
      groupCard.dataset.invoiceId = invoiceId;
      const invoice = selectedCase.invoices.find(row => row.id === invoiceId);
      groupCard.append(element("h3", invoice?.filename || invoice?.reference || "Facture signalée"));
      if (invoice) {
        groupCard.append(element("p", [invoice.reference, (invoice.direction === "sale" ? invoice.customer : invoice.supplier), money(invoice.totals.gross)].filter(Boolean).join(" · "), "finding-context"));
        groupCard.append(control("Consulter la facture", () => openInvoice(invoiceId)));
      }
      findings.append(groupCard);
      cards.set(invoiceId, groupCard);
    }
    const item = document.createElement("div");
    item.dataset.rule = finding.rule;
    item.dataset.finding = finding.id;
    item.className = "finding";
    const title = document.createElement("h3");
    title.textContent = (fraudRules[finding.rule] || finding.rule) + " · " +
      ({low: "faible", medium: "modéré", high: "élevé"}[finding.risk] || finding.risk);
    const detail = document.createElement("p");
    detail.textContent = explainFinding(finding);
    const evidence = document.createElement("details");
    const label = document.createElement("summary");
    label.textContent = "Références des preuves";
    const references = document.createElement("pre");
    references.textContent = finding.evidence_ids.join("\n");
    evidence.append(label, references);
    item.dataset.risk = finding.risk;
    item.dataset.resolved = String(decisions.has(finding.id));
    item.append(title, detail);
    item.append(evidence);
    const comparison = element("details");
    comparison.append(element("summary", "Comparer les factures concernées"));
    const facts = element("div");
    comparison.append(facts);
    comparison.addEventListener("toggle", run(async () => {
      if (!comparison.open || facts.childElementCount) return;
      const rows = await api(casePath() + "/fraud/comparison?finding=" + encodeURIComponent(finding.id));
      if (finding.rule === "abnormal_amount" && rows.length > 1) {
        const amounts = rows.map(row => Number(row.gross));
        const maximum = Math.max(...amounts);
        if (amounts.every(Number.isFinite) && maximum > 0) {
          const chart = element("figure");
          chart.append(element("figcaption", "Montants TTC comparés"));
          rows.forEach((row, index) => {
            const bar = document.createElement("meter");
            bar.min = 0;
            bar.max = maximum;
            bar.value = amounts[index];
            bar.setAttribute("aria-label", row.reference || "Facture");
            const line = element("p", (row.issued_on || "") + " · " + money(row.gross) + " ");
            line.append(bar);
            chart.append(line);
          });
          facts.append(chart);
        }
      }
      if (rows.length && ["duplicate","near_duplicate"].includes(finding.rule)) {
        facts.append(element("p", "Facture visée par la décision : " +
          (rows.find(row => row.id === finding.invoices[0][0])?.reference || "Référence manquante")));
      }
      facts.append(rows.length ? table(
        ["Facture", "Date", "Contrepartie", "TTC", ...(finding.rule === "bank_change" ? ["RIB masqué"] : [])],
        rows.map((invoice) => [
          selectedCase.invoices.some((row) => row.id === invoice.id)
            ? control(invoice.reference || "Facture du dossier", () => openInvoice(invoice.id)) : invoice.reference,
          invoice.issued_on, (invoice.direction === "sale" ? invoice.customer : invoice.supplier), money(invoice.gross), ...(finding.rule === "bank_change" ? [invoice.bank] : []),
        ]),
      ) : element("p", "Les révisions liées ne sont plus disponibles."));
    }));
    item.append(comparison);
    if (finding.blocks_posting && pending) item.append(element("p", "Incohérence comptable : la facture doit être corrigée ou rejetée.", "help"));
    const decision = decisions.get(finding.id);
    if (decision) item.append(element("p", decision.decision === "exclude" ? "Signalement retenu" : "Signalement écarté", "muted"));
    cards.get(invoiceId).append(item);
  }
  for (const [invoiceId, group] of shownGroups) {
    const card = cards.get(invoiceId);
    const remaining = group.filter(finding => !decisions.has(finding.id));
    const rejected = group.some(finding => decisions.get(finding.id)?.decision === "exclude");
    if (!remaining.length) {
      card.append(element("p", rejected ? "Facture rejetée · exclue du rapport" : "Facture approuvée", "invoice-decision-status"));
      continue;
    }
    if (!pending) continue;
    const actions = element("div", null, "fraud-decision-actions");
    const incomplete=selectedCase.assessed_intent==="accounting_report" && selectedCase.invoices.find(row=>row.id===invoiceId)?.posting_inputs_complete===false;
    const blocked = rejected || incomplete || group.some(finding => finding.blocks_posting);
    async function decide(decision) {
      const dossier = selectedCase.id;
      for (const button of actions.querySelectorAll("button")) button.disabled = true;
      try {
        await api(casePath() + "/fraud/invoice-decision", "POST", {
          expected_version: report.version, invoice_id: invoiceId, decision,
        });
        if (selectedCase?.id !== dossier || !await openCase(dossier)) return;
        if (!simpleMode && fraudReview?.data.dispositions.length === fraudReview?.data.findings.length) {
          await coordinate({automatic:true});
        }
      } catch (error) {
        if (actions.isConnected) {
          approve.disabled = blocked;
          reject.disabled = false;
        }
        throw error;
      }
    }
    const approve = control("Approuver la facture", () => decide("approve"), "approve-fraud");
    approve.dataset.decision = "approve";
    approve.disabled = blocked;
    const reject = control("Rejeter la facture", () => decide("reject"), "quiet reject-fraud");
    reject.dataset.decision = "reject";
    actions.append(approve, reject);
    if (blocked) card.append(element("p", incomplete?"Avertissement : données nécessaires à la comptabilisation manquantes. Consultez la pièce pour la corriger ou rejetez-la.":"L’approbation est indisponible tant que l’incohérence comptable n’est pas corrigée.", "help"));
    card.append(actions);
  }
  byId("finishFraud").hidden = !pending;
  byId("finishFraud").disabled = decisions.size !== report.findings.length;
  if (simpleMode) {
    byId("finishFraud").textContent = selectedCase.assessed_intent === "fraud_review" ? "Valider le contrôle" : "Valider les anomalies et continuer";
    byId("fraudNextHint").textContent = pending
      ? decisions.size === report.findings.length ? "Les décisions sont enregistrées. Vous pouvez continuer." : "Approuvez ou rejetez chaque facture signalée."
      : "Le contrôle des anomalies est terminé.";
    byId("preparePrivacy").textContent = "Continuer vers l’analyse";
  }
  byId("preparePrivacy").hidden = selectedCase.state !== "fraud_complete" || selectedCase.assessed_intent === "fraud_review";
  byId("fraudPanel").hidden = false;
}
byId("fraudRule").addEventListener("change", renderFraud);
byId("fraudStatus").addEventListener("change", renderFraud);

function explainFinding(finding) {
  const {rule, observed, expected} = finding;
  if (rule === "outside_period") return "Date de la pièce : " + observed + " · période demandée : " + expected;
  if (rule === "below_threshold") return "Montant "+money(observed)+" · seuil déclaré "+money(expected);
  if (["unknown_supplier","related_party"].includes(rule)) return observed+" · "+expected;
  if (rule === "incomplete_data" || rule === "credit_without_origin") return observed + " · " + expected;
  if (rule === "duplicate" && observed === "duplicate sales reference") return "Ce numéro de vente est déjà utilisé.";
  if (rule === "duplicate") return observed === "document digest"
    ? "Les deux fichiers ont la même empreinte numérique."
    : "Le fournisseur, la référence, la devise et le montant TTC correspondent.";
  if (rule === "bank_change") return "Les coordonnées bancaires diffèrent de celles de la dernière facture vérifiée du fournisseur.";
  if (rule === "near_duplicate") return observed.replace("days=", "Écart en jours : ")
    .replace("gross delta=", "écart TTC : ").replace("reference similarity=", "similarité des références : ");
  if (rule === "abnormal_amount") return "Montant de la facture : " + money(observed) + ". Seuil : " +
    expected.replace("at most 3 × median", "trois fois la médiane de");
  if (rule === "supplier_behavior") return observed.replace(" invoices on ", " factures le ") + " · historique : " +
    expected.replace("one per day across ", "une par jour sur ").replace(" prior active days", " jours actifs précédents");
  if (["vat", "arithmetic"].includes(rule) && [observed, expected].every(value => /^-?\d+(?:\.\d+)?$/.test(value))) {
    return "Montant déclaré : " + money(observed) + " · calculé : " + money(expected) +
      " · écart : " + money(Number(observed) - Number(expected));
  }
  return "Les informations de la pièce sont insuffisantes pour vérifier ce calcul.";
}

function showAnalysis() {
  const state = reportStates.has(selectedCase.state) ? "analysis_validated" : selectedCase.state;
  byId("analysisPanel").hidden = false;
  byId("analysisEnvelope").hidden = !analysisReview;
  byId("analysisEnvelope").open = state === "analysis_review" && (!simpleMode || analysisReview?.mode === "cloud" || analysisReview?.pseudonymized === false);
  byId("analysisStatus").textContent = analysisReview
    ? simpleMode ? stageLabel(state) : `${stageLabel(state)} · tentative ${analysisReview.attempt} · ${analysisReview.model} · ${analysisReview.destination}`
    : "Choisir où effectuer l’analyse.";
  entries("analysisSummary", analysisReview ? [
    ["Mode", analysisReview.mode === "cloud" ? "Externe · Groq" : "Local · Ollama"],
    ["Protection", analysisReview.pseudonymized === false ? "Contexte nominatif limité au modèle local" : "Pseudonymisation et minimisation"],
    ["Modèle", analysisReview.model], ["Destination", analysisReview.destination],
    ["Réponse", analysisReview.response_digest ? "Reçue et enregistrée" : "Aucune réponse enregistrée"],
    ["Validation comptable", state === "analysis_validated" ? "Réussie" : state === "analysis_invalid" ? "Échec du contrôle indépendant" : "En attente"],
    ...(state === "analysis_uncertain" ? [["Reprise", "Vérifiez l’accès au fournisseur. Un nouvel envoi exige une nouvelle approbation."]] : []),
  ] : [["Local", "Ollama · aucune transmission externe"], ["Externe", "Groq · données protégées et envoi explicite"]]);
  if (analysisReview) {
    byId("analysisBody").textContent = JSON.stringify(JSON.parse(analysisReview.body), null, 2);
    byId("analysisDigest").textContent = "SHA-256 " + analysisReview.digest;
  }
  updateRetryPrivacy();
  byId("prepareAnalysis").hidden = state !== "privacy_approved" &&
    !(analysisReview?.can_retry && ["analysis_invalid", "analysis_uncertain"].includes(state));
  byId("approveAnalysis").reset();
  if (simpleMode && state === "analysis_review") {
    for (const choice of byId("approveAnalysis").querySelectorAll("[name=restore]")) choice.checked = true;
    byId("approveAnalysis").querySelector("button").textContent = analysisReview?.mode === "cloud" ? "Autoriser cette requête protégée" : "Autoriser et lancer l’analyse locale";
  }
  byId("approveAnalysis").hidden = state !== "analysis_review";
  byId("runAnalysis").hidden = state !== "analysis_approved";
  byId("runAnalysis").textContent = analysisReview?.mode === "cloud" ? "Envoyer à Groq" : "Lancer l’analyse locale";
  byId("recoverAnalysis").hidden = state !== "analysis_sending";
  byId("prepareWorkbook").hidden = selectedCase.state !== "analysis_validated";
}

function showWorkbook() {
  const state = selectedCase.state;
  byId("workbookPanel").hidden = false;
  byId("workbookDigest").textContent = workbook ? "SHA-256 " + workbook.digest : "";
  byId("workbookSummary").textContent = "7 feuilles · États financiers provisoires";
  byId("workbookDecision").textContent = stageLabel(state) + (workbook ? " · Empreinte " + workbook.digest.slice(0,12) : "");
  const sheets = byId("workbookSheets");
  const names = ["Tableau de bord", "Factures vérifiées", "Journal comptable", "Grand livre",
    "Balance générale", "États financiers", "Fraude et audit"];
  const workbookSheets = workbook?.sheets || [];
  const overview = new Map(workbookSheets[0]?.rows.slice(1) || []);
  const statements = new Map((workbookSheets[5]?.rows.slice(1) || []).map(([, label, value]) => [label, value]));
  const totals = [
    ["Charges HT", statements.get("Produits facturés TND")], ["Dépenses HT", statements.get("Achats facturés TND")],
    ["TVA collectée", statements.get("TVA collectée TND")], ["TVA déductible", statements.get("TVA déductible TND")],
    ["TVA nette", statements.get("TVA nette TND")], ["Résultat sur factures", overview.get("invoice_profit")],
    ["Total débité", overview.get("total_debits")], ["Total crédité", overview.get("total_credits")],
  ];
  const reportValues = totals.map(([label, value]) => [label, money(value)]).concat([
    ["Factures exclues", overview.get("Factures exclues") ?? (workbookSheets[1]?.truncated ? "—" :
      workbookSheets[1]?.rows.slice(1).filter((row) => row[2] === "excluded").length ?? "—")],
  ]);
  const primaryLabels = ["Résultat sur factures", "Charges HT", "Dépenses HT", "TVA nette"];
  metrics("reportMetrics", simpleMode ? primaryLabels.map(label => reportValues.find(row => row[0] === label)) : reportValues);
  if (simpleMode) entries("reportSecondary", reportValues.filter(row => !primaryLabels.includes(row[0])));
  if (simpleMode) byId("workbookDecision").textContent = state === "released" ? "Classeur validé et disponible" : "Vérifiez les chiffres avant de valider le classeur.";
  const tabs = element("div", null, "sheet-tabs");
  tabs.setAttribute("role", "tablist");
  tabs.setAttribute("aria-label", "Feuilles du classeur");
  const preview = element("div");
  preview.id = "sheetPreview";
  preview.tabIndex = 0;
  preview.setAttribute("role", "tabpanel");
  let requestNumber = 0;
  const report = workbook;
  const dossier = selectedCase.id;
  const showSheet = async (index, focus = false, page = 1, size = 20, query = "") => {
    const request = ++requestNumber;
    for (const [position, tab] of Array.from(tabs.children).entries()) {
      tab.setAttribute("aria-selected", String(position === index));
      tab.tabIndex = position === index ? 0 : -1;
    }
    const sheet = workbookSheets[index];
    const button = tabs.children[index];
    preview.setAttribute("aria-labelledby", button.id);
    const accountingLabels = {purchase: "Dépense", sale: "Charge", included: "Incluse", excluded: "Exclue",
      duplicate: "Doublon", vat: "TVA", arithmetic: "Écart de calcul", high: "Élevé", medium: "Modéré",
      Finding: "Signalement", exclude: "Exclure", dismiss: "Écarté", total_debits: "Total débité",
      total_credits: "Total crédité", invoice_profit: "Résultat sur factures"};
    const [headers] = sheet.rows;
    let values = sheet.rows.slice(1);
    let count = values.length;
    if (sheet.truncated) {
      preview.textContent = "Chargement de la feuille…";
      try {
        const data = await api("/api/cases/" + dossier + "/workbook/sheet", "POST",
          {digest: report.digest, sheet: index, page, size, query});
        if (request !== requestNumber || workbook !== report) return;
        values = data.rows;
        count = data.count;
      } catch (error) {
        if (request === requestNumber) preview.textContent = error.message;
        return;
      }
    }
    const grid = headers ? table(headers.map((header) => header || ""), values.map((row) =>
      row.map((cell, column) => typeof cell === "number" && /TND|valeur/i.test(headers[column] || "") ? number.format(cell) :
        ((index === 0 && column === 0 || index === 1 && [1, 2].includes(column) || index === 6 && column < 4) ? accountingLabels[cell] || cell : cell)))) :
      element("p", "Cette feuille est vide.");
    grid.classList.add("workbook-table");
    preview.replaceChildren(grid);
    if (sheet.truncated) {
      const pages = Math.max(1, Math.ceil(count / size));
      const previous = control("Précédente", () => showSheet(index, false, page - 1, size, query));
      const next = control("Suivante", () => showSheet(index, false, page + 1, size, query));
      previous.disabled = page === 1;
      next.disabled = page === pages;
      const limit = document.createElement("select");
      limit.setAttribute("aria-label", "Lignes par page");
      for (const n of [20, 50, 100]) limit.add(new Option(n + " lignes", n, false, n === size));
      limit.onchange = () => showSheet(index, false, 1, Number(limit.value), query);
      const search = element("form", null, "actions");
      const input = document.createElement("input");
      input.type = "search";
      input.setAttribute("aria-label", "Chercher dans toute la feuille");
      input.placeholder = "Chercher dans toute la feuille";
      input.maxLength = 128;
      input.value = query;
      search.append(input, element("button", "Rechercher"));
      search.onsubmit = event => {
        event.preventDefault();
        showSheet(index, false, 1, size, input.value.trim());
      };
      preview.prepend(search);
      preview.append(previous, element("span", ` Page ${page} sur ${pages} · ${count} lignes `), next, limit);
    }
    if (focus) button.focus();
  };
  for (const [index, sheet] of workbookSheets.entries()) {
    const button = control(names[index] || sheet.name, () => showSheet(index));
    button.id = `sheet-tab-${index}`;
    button.setAttribute("role", "tab");
    button.setAttribute("aria-controls", preview.id);
    tabs.append(button);
    button.addEventListener("keydown", (event) => {
      const target = {ArrowRight: (index + 1) % workbookSheets.length, ArrowLeft: (index + workbookSheets.length - 1) % workbookSheets.length,
        Home: 0, End: workbookSheets.length - 1}[event.key];
      if (target !== undefined) {
        event.preventDefault();
        showSheet(target, true);
      }
    });
  }
  sheets.replaceChildren(tabs, preview);
  if (workbookSheets.length) showSheet(0);
  byId("approveWorkbook").hidden = state !== "report_review";
  byId("releaseWorkbook").hidden = state !== "release_review";
  byId("downloadWorkbook").hidden = state !== "released";
  byId("simpleApproveFinal").hidden = !simpleMode || !["report_review","release_review"].includes(state);
}

async function loadHealth() {
  const response = await fetch("/health/readiness", {cache: "no-store"});
  const services = await response.json();
  byId("localStatus").textContent = services.local_model ? "Ollama · modèle disponible" : "Ollama · modèle indisponible";
  entries("serviceInfo", [
    ["Application", "En cours d’exécution"], ["Stockage", services.storage ? "Disponible" : "Indisponible"],
    ["Ollama", services.local_model ? "Empreinte du modèle vérifiée" : "Modèle non disponible"],
    ["OCR", services.ocr ? "Disponible · anglais, français, arabe" : "Vérifiez Poppler et les langues Tesseract"],
    ["Groq", services.cloud === "disabled" ? "Clé absente dans cet espace" : "Clé configurée · accès non vérifié"],
  ]);
}
byId("refreshHealth").addEventListener("click", run(loadHealth));
let automaticSession = false;
async function openWorkspace() {
  profile = await api("/api/profile");
  await refreshCompanies();
  await refreshCases();
  byId("sidebarExpert").textContent = profile.expert + " · Expert-comptable";
  byId("workspaceName").textContent = profile.workspace;
  entries("profileInfo", [["Expert-comptable", profile.expert], ["Espace", profile.workspace]]);
  byId("compactNav").checked = localStorage.getItem("comptaflow.compact") === "true";
  byId("workspace").classList.toggle("compact", byId("compactNav").checked);
  byId("localBoot").hidden = true;
  byId("auth").hidden = true;
  byId("workspace").hidden = false;
  if (simpleMode) startComposer();
  else await navigate("dashboard");
  if (automaticSession) {
    byId("logout").textContent = "Changer de session";
    byId("missionLogout").textContent = "Changer de session";
  }
  loadHealth().catch(() => { byId("localStatus").textContent = "Services · vérification indisponible"; });
  if (cases.length) {
    api("/api/cases/" + cases[0].id + "/audit").then(recentActivity).catch(() => {});
  } else recentActivity([]);
}
byId("login").addEventListener("submit", run(async () => {
  const button = byId("signIn");
  button.disabled = true;
  token = byId("token").value.trim();
  automaticSession = false;
  try {
    await openWorkspace();
  } catch (error) {
    token = "";
    throw new Error(error.status === 403 ? "Jeton refusé. Vérifiez le jeton expert et réessayez." : error.message);
  } finally {
    byId("token").value = "";
    byId("token").type = "password";
    byId("showToken").checked = false;
    button.disabled = false;
  }
}));
function manualLogin() {
  byId("localBoot").hidden = true;
  byId("auth").hidden = false;
}
function bootFailure(message) {
  token = "";
  automaticSession = false;
  byId("auth").hidden = true;
  byId("workspace").hidden = true;
  byId("localBoot").hidden = false;
  byId("bootMessage").textContent = message;
  byId("bootActions").hidden = false;
}
async function bootWorkspace() {
  if (new URLSearchParams(location.search).get("login") === "1") {
    manualLogin();
    return;
  }
  byId("auth").hidden = true;
  byId("bootActions").hidden = true;
  byId("bootMessage").textContent = "Ouverture de ComptaFlow…";
  try {
    const result = await fetch("/api/local-session", {
      method: "POST", headers: {"X-ComptaFlow-Local": "1"}, cache: "no-store"
    });
    if (result.status === 404) {
      bootFailure("La session locale n’est pas configurée. Vérifiez la configuration du serveur.");
      return;
    }
    if (!result.ok) throw new Error("Session locale indisponible.");
    const session = await result.json();
    token = session.token;
    automaticSession = true;
    await openWorkspace();
  } catch (error) {
    bootFailure("Impossible d’ouvrir ComptaFlow. Vérifiez le serveur local.");
  }
}
byId("bootRetry").addEventListener("click", run(bootWorkspace));
function changeSession() {
  token = "";
  location.assign(simpleMode ? "/?login=1" : "/?advanced=1&login=1");
}
byId("logout").addEventListener("click", changeSession);

function startComposer(showCompany = false) {
  byId("composer").hidden = false;
  if (showCompany) byId("companyOptions").open = true;
  navigate("create");
}
byId("newCase").addEventListener("click", () => startComposer());
byId("addCompany").addEventListener("click", () => startComposer(true));
byId("caseList").addEventListener("change", run((event) => {
  if (event.target.value) return chooseCase(event.target.value);
  return navigate("dossiers");
}));
for (const example of document.querySelectorAll("[data-task]")) {
  example.addEventListener("click", () => {
    byId("create").elements.request.value = example.dataset.task;
    for (const choice of document.querySelectorAll("[data-task]")) {
      choice.setAttribute("aria-pressed", String(choice === example));
    }
  });
}
byId("goToStep").addEventListener("click", (event) => {
  const id = event.currentTarget.dataset.target;
  const view = {documentList: "documents", fraudPanel: "fraud", privacyPanel: "privacy",
    analysisPanel: "analysis", workbookPanel: "reports"}[id];
  if (view) navigate(view);
});
byId("closeInvoice").addEventListener("click", () => {
  byId("reviewPanel").hidden = true;
  navigate("documents");
});
byId("correction").elements.field.addEventListener("change", showCorrectionHelp);
byId("companyForm").addEventListener("submit", run(async (event) => {
  const company = await api("/api/companies", "POST", Object.fromEntries(new FormData(event.target)));
  event.target.reset();
  await refreshCompanies(company.id);
}));
byId("create").addEventListener("submit", run(async (event) => {
  const data = new FormData(event.target);
  const form = Object.fromEntries(["company_id", "period", "request"].map((key) => [key, data.get(key)]));
  const button = byId("createCase");
  button.disabled = true;
  button.textContent = "Création du dossier…";
  let item;
  try {
    item = await api("/api/cases", "POST", form, {
      "X-Agent-Intake": byId("deterministicMode").checked ? "0" : "1",
    });
  } finally {
    button.disabled = false;
    button.textContent = simpleMode ? "Lancer l’agent" : "Créer et lancer le dossier";
  }
  byId("composer").hidden = true;
  await refreshCases(item.id);
  navigate("documents");
  const uploads = [
    ...Array.from(byId("draftPurchase").files, (file) => ({file, role: "purchase"})),
    ...Array.from(byId("draftSale").files, (file) => ({file, role: "sale"})),
  ];
  byId("draftPurchase").value = "";
  byId("draftSale").value = "";
  for (const id of ["draftPurchase","draftSale"]) byId(id).closest(".mission-folder").dataset.selected = "false";
  byId("purchaseCount").textContent = "Choisir le dossier Dépenses";
  byId("saleCount").textContent = "Choisir le dossier Charges";
  if (uploads.length) {
    if (simpleMode) {
      byId("reviewIntake").open = false;
      byId("liveState").textContent = "Extraction des documents en cours";
    }
    if (!await importFiles(selectedCase, uploads) && simpleMode) byId("reviewIntake").open = true;
  }
  byId("agentForm").elements.provider.value = byId("initialProvider").value;
  await coordinate({automatic: true});
}));
const uploadInput = byId("upload").elements.file;
const fileLimit = 5 * 1024 * 1024;
const fileSize = (file) => Math.ceil(file.size / 1024) + " Kio";

function uploadQueue(files) {
  const results = byId("uploadResults");
  results.replaceChildren(...files.map((file) => element("li", `${file.name} · ${fileSize(file)} · À importer`)));
  return Array.from(results.children);
}

uploadInput.addEventListener("change", () => uploadQueue(Array.from(uploadInput.files)));
const dropZone = byId("dropZone");
dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropZone.classList.add("dragging");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragging"));
dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropZone.classList.remove("dragging");
  if (uploadInput.disabled) return;
  uploadInput.files = event.dataTransfer.files;
  uploadQueue(Array.from(uploadInput.files));
});

async function importFiles(item, uploads) {
  if(intakeBusy)throw new Error("Une extraction est déjà en cours.");
  if(uploads.length>500)throw new Error("Importez au maximum 500 fichiers à la fois.");
  intakeBusy=true;
  const entries=uploadQueue(uploads.map(({file})=>file));
  let version=item.version,accepted=false;
  const registered=[];
  try{
    renderExtractionSummary();
    // Register the whole selection atomically before extracting any file.
    const manifest=await api("/api/cases/"+item.id+"/intake/register","POST",{
      expected_version:version,files:uploads.map(({file,role})=>({filename:file.name,role,bytes:file.size}))
    });
    version=manifest.version;registered.push(...manifest.ids);
    for(const [index,{file,role}] of uploads.entries()){
      const entry=entries[index];
      const direction=role==="purchase"?"Dépense":"Charge";
      entry.textContent=file.name+" · "+direction+" · Extraction en cours…";
      if(!file.size||file.size>fileLimit){entry.textContent=file.name+" · Échec · Taille non autorisée";continue;}
      try{
        const result=await api("/api/cases/"+item.id+"/intake/"+registered[index]+"/retry","POST",file,{
          "X-Case-Version":version,"X-Document-Role":role,"X-Document-Name":encodeURIComponent(file.name),
          "X-Agent-Routing":byId("deterministicMode").checked?"0":"1"
        });
        version=result.version;
        if(result.status==="extracted"){
          accepted=true;
          entry.textContent=file.name+" · "+direction+" · "+result.format.toUpperCase()+" · Extraite, à vérifier";
          if(result.agent_tool)entry.dataset.tool=result.agent_tool;
        }else entry.textContent=file.name+" · Échec · "+result.reason;
      }catch(error){
        entry.textContent=file.name+" · Traitement interrompu · "+error.message;
        // Recover authoritative version; the registered file stays visible and blocks validation.
        version=(await api("/api/cases/"+item.id)).version;
      }
    }
    return accepted;
  }finally{
    try{if(selectedCase?.id===item.id)await refreshCases(item.id);}
    finally{intakeBusy=false;renderExtractionSummary();}
  }
}

byId("upload").addEventListener("submit", run(async (event) => {
  const upload = event.target;
  const button = upload.querySelector("button");
  const files = Array.from(uploadInput.files);
  const role = upload.elements.role.value;
  const item = selectedCase;
  uploadInput.disabled = true;
  button.disabled = true;
  try {
    const accepted = await importFiles(item, files.map((file) => ({file, role})));
    uploadInput.value = "";
    if (selectedCase?.id === item.id) {
      await refreshCases(item.id);
      if (accepted) await coordinate({automatic: true});
    }
  } finally {
    uploadInput.disabled = false;
    button.disabled = false;
  }
}));
byId("agentForm").addEventListener("submit", run(() => coordinate()));
byId("correction").addEventListener("submit", run(async (event) => {
  if (!sourceReady || !review) return;
  const form = Object.fromEntries(new FormData(event.target));
  const active = review;
  const id = review.invoice.id;
  await api(invoicePath(id) + "/correct", "POST", {
    ...form, value: form.value || null, expected_version: review.case_version, revision: review.invoice.revision,
  });
  if (review !== active) return;
  if (await openCase(selectedCase.id)) await openInvoice(id);
}));
byId("approve").addEventListener("click", run(async () => {
  if (!sourceReady || !review || intakeBusy || unresolvedIntake(selectedCase).length) return;
  const active = review;
  const button = byId("approve");
  button.disabled = true;
  button.textContent = "Confirmation…";
  try {
    await api(invoicePath(active.invoice.id) + "/approve", "POST", {
      expected_version: active.case_version, revision: active.invoice.revision, digest: active.digest,
    });
  } catch (error) {
    if (review === active) {
      button.textContent = "Confirmer cette facture";
      if (error.status === 409) {
        const caseId = selectedCase.id;
        if (await openCase(caseId) && selectedCase?.id === caseId) await openInvoice(active.invoice.id);
        byId("approvalHint").textContent = "La facture a changé. Vérifiez la nouvelle version avant de confirmer.";
      } else {
        setReviewReady(active);
        byId("approvalHint").textContent = "Confirmation non enregistrée. Réessayez.";
      }
    }
    throw error;
  }
  if (review !== active) return;
  button.textContent = "Facture confirmée";
  const dossier = selectedCase.id;
  const queue = invoiceQueue;
  if (queue?.caseId === dossier) queue.ids = queue.ids.filter(id=>id!==active.invoice.id);
  if (!await openCase(dossier)) return;
  if (invoiceQueue === queue && queue && selectedCase?.id === dossier && selectedCase.state === "review") {
    queue.ids = selectedCase.invoices.filter(invoice=>!invoice.verified).map(invoice=>invoice.id);
    if (queue.ids.length) {
      await openInvoice(queue.ids[0]);
      return;
    }
  }
  invoiceQueue = null;
  if (simpleMode && await continueAfterVerification(dossier)) return;
  await coordinate({automatic: true});
  if (selectedCase?.id === dossier && activeView === "verification") navigate(workflowView(selectedCase.state));
}));
byId("suggestCorrection").addEventListener("click", run(async () => {
  if (!sourceReady || !review) return;
  const form = byId("correction");
  const field = new FormData(form).get("field");
  const active = review;
  const result = await api(invoicePath(review.invoice.id) + "/suggest", "POST", {field});
  if (active !== review || field !== form.elements.field.value) return;
  byId("candidate").textContent = result.candidate
    ? `${fieldLabel(field)} · Proposition Ollama locale : ${result.candidate.value} · Preuve ${result.candidate.evidence_id} · Vérifiez la pièce avant d’enregistrer.`
    : "Le modèle local n’a confirmé aucune valeur à partir de cette pièce.";
}));
byId("startVerification").addEventListener("click",run(async()=>{
  const item=selectedCase;
  if(!item||item.state!=="review"||intakeBusy||unresolvedIntake(item).length)return;
  const ids=item.invoices.filter(invoice=>!invoice.verified).map(invoice=>invoice.id);
  if(!ids.length)return;
  invoiceQueue={caseId:item.id,ids};
  await openInvoice(ids[0]);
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
  const item = selectedCase;
  if (!item || !privacyReview || item.state !== "privacy_review") return;
  const mode = byId("privacyProvider").value;
  const pseudonymize = mode === "cloud" || byId("privacyProtect").checked;
  const button = byId("approvePrivacy");
  button.disabled = true;
  try {
    const base = "/api/cases/" + item.id;
    const approved = await api(base + "/privacy/approve", "POST", {
      expected_version: privacyReview.version, digest: privacyReview.digest,
    });
    if (selectedCase?.id !== item.id) return;
    byId("agentForm").elements.provider.value = mode;
    byId("prepareAnalysis").elements.mode.value = mode;
    byId("prepareAnalysis").elements.pseudonymize.checked = pseudonymize;
    updateMode(mode);
    await api(base + "/analysis", "POST", {
      expected_version: approved.version, mode, pseudonymize,
    });
  } finally {
    button.disabled = false;
    if (selectedCase?.id === item.id) await refreshCases(item.id);
  }
  if (selectedCase?.id === item.id) await coordinate({automatic:true});
}));
byId("prepareAnalysis").addEventListener("submit", run(async (event) => {
  await api(casePath() + "/analysis", "POST", {
    expected_version: selectedCase.version, mode: event.target.elements.mode.value,
    pseudonymize: event.target.elements.mode.value === "cloud" || event.target.elements.pseudonymize.checked,
  });
  byId("agentForm").elements.provider.value = event.target.elements.mode.value;
  updateMode(event.target.elements.mode.value);
  await refreshCases(selectedCase.id);
  await coordinate({automatic:true});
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
byId("simpleApproveFinal").addEventListener("click", run(async () => {
  if (!selectedCase || !workbook || !["report_review","release_review"].includes(selectedCase.state)) return;
  const id = selectedCase.id, digest = workbook.digest;
  const button = byId("simpleApproveFinal");
  button.disabled = true;
  try {
    // The explicit combined decision authorizes both operations for this exact file.
    const base = "/api/cases/" + id;
    if (selectedCase.state === "report_review") {
      await api(base + "/workbook/approve", "POST", {expected_version: workbook.version, digest});
    }
    const confirmed = await api(base + "/workbook");
    if (selectedCase?.id !== id || confirmed.digest !== digest) throw new Error("Le classeur a changé. Vérifiez-le à nouveau.");
    await api(base + "/workbook/release", "POST", {expected_version: confirmed.version, digest});
    if (selectedCase?.id === id) {
      await refreshCases(id);
      byId("downloadWorkbook").click();
    }
  } finally { button.disabled = false; }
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
  if (!result.ok) {
    const text = await result.text();
    let message = "Le téléchargement a échoué.";
    try { message = JSON.parse(text).error || message; } catch { /* keep default message */ }
    throw new Error(message);
  }
  const url = URL.createObjectURL(await result.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "comptaflow.xlsx";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}));
function eventSource(event) {
  if (event.startsWith("agent.")) return "agent";
  if (/\.(approved|corrected|disposition|released|downloaded|uploaded|created|clarified)$/.test(event)) return "expert";
  return "system";
}

const operationLabels = {
  "case.created": "Dossier créé", "document.uploaded": "Document extrait",
  "intake.registered":"Fichiers enregistrés","intake.started":"Extraction lancée","intake.failed":"Échec d’extraction","intake.excluded":"Fichier exclu par l’expert","intake.manual_entered":"Facture saisie par l’expert",
  "invoice.approved": "Facture approuvée", "invoice.corrected": "Facture corrigée",
  "fraud.screened": "Contrôle des anomalies", "fraud.disposition": "Décision sur un signalement",
  "privacy.tokenized": "Données protégées", "privacy.approved": "Données protégées approuvées", "analysis.approved": "Requête approuvée",
  "workbook.approved": "Classeur approuvé", "workbook.released": "Classeur mis à disposition",
  "workbook.downloaded": "Classeur téléchargé", "agent.completed": "Action de l’assistant terminée",
  "agent.waiting": "Action de l’assistant en attente", "agent.rejected": "Action refusée",
};
const operationLabel = (value) => operationLabels[value] || value.replaceAll(".", " · ");

function recentActivity(events) {
  const list = element("ol", null, "activity-timeline");
  list.append(...events.slice(-4).reverse().map(event => {
    const line = element("li");
    const stamp = element("time", dateLabel(event.at));
    stamp.dateTime = event.at;
    line.append(element("strong", operationLabel(event.event)), stamp);
    return line;
  }));
  byId("recentActivity").replaceChildren(events.length ? list : element("p", "Aucune opération enregistrée.", "muted"));
}

function renderAudit() {
  const query = byId("auditSearch").value.toLowerCase().trim();
  const kind = byId("auditKind").value;
  const rows = auditEvents.filter((event) => (!kind || eventSource(event.event) === kind)
    && [event.actor, operationLabel(event.event), event.subject, event.digest].some((value) => (value || "").toLowerCase().includes(query)));
  const page = pageRows("audit", rows, renderAudit);
  byId("audit").replaceChildren(page.length ? table(
    ["Date", "Origine", "Acteur", "Opération", "Référence", "Empreinte"],
    page.map((event) => [
      dateLabel(event.at), {agent: "Assistant", system: "Système", expert: "Expert"}[eventSource(event.event)],
      event.actor, operationLabel(event.event), event.subject, event.digest,
    ]),
  ) : element("p", "Aucune opération ne correspond.", "muted"));
}

async function loadAudit() {
  if (!selectedCase) return;
  const dossier = selectedCase.id;
  const events = await api(casePath() + "/audit");
  if (dossier !== selectedCase?.id) return;
  auditEvents = events;
  renderAudit();
  recentActivity(auditEvents);
}
byId("showAudit").addEventListener("click", run(loadAudit));
for (const id of ["auditSearch", "auditKind"]) {
  byId(id).addEventListener("input", () => {
    pageNumbers.delete("audit");
    renderAudit();
  });
}
byId("clarify").addEventListener("submit", run(async (event) => {
  const button = event.target.querySelector("button");
  button.disabled = true;
  try {
    const item = selectedCase;
    await api(casePath() + "/instruction", "POST", {
      request: event.target.elements.request.value, expected_version: item.version,
    });
    byId("clarifyOptions").open = false;
    await refreshCases(item.id);
    await coordinate({automatic: true});
  } finally {
    button.disabled = false;
  }
}));

byId("attachFromChat").addEventListener("click", () => navigate("documents"));
byId("question").addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    event.currentTarget.requestSubmit();
  }
});
byId("question").addEventListener("submit", run(async event => {
  const form = event.target;
  const item = selectedCase;
  const button = form.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  try {
    await api(casePath() + "/question", "POST", {question: form.elements.question.value, expected_version: item.version});
    if (selectedCase.id !== item.id) return;
    form.reset();
    await openCase(item.id);
  } finally {
    button.disabled = false;
  }
}));

for (const [id, delta] of [["previousInvoice", -1], ["nextInvoice", 1]]) {
  byId(id).addEventListener("click", run(async () => {
    const invoices = selectedCase.invoices;
    const index = invoices.findIndex(item => item.id === review?.invoice.id);
    if (index >= 0 && invoices[index + delta]) await openInvoice(invoices[index + delta].id);
  }));
}
byId("filterToggle").addEventListener("click", event => {
  const expanded = event.currentTarget.getAttribute("aria-expanded") !== "true";
  event.currentTarget.setAttribute("aria-expanded", String(expanded));
  byId("dossierFilters").classList.toggle("expanded", expanded);
});

byId("focusConversation").addEventListener("click", event => {
  const expanded = event.currentTarget.getAttribute("aria-pressed") !== "true";
  event.currentTarget.setAttribute("aria-pressed", String(expanded));
  byId("assistantLayout").classList.toggle("focused", expanded);
});

byId("splitWidth").addEventListener("input", event => {
  byId("reviewPanel").style.setProperty("--source-width", event.target.value + "%");
});

if (simpleMode) {
  const content = byId("hv2Content");
  for (const id of ["fraudPanel","privacyPanel","analysisPanel"]) {
    const panel = byId(id);
    panel.dataset.view = "fraud";
    content.append(panel);
  }
  byId("hv2Documents").addEventListener("click", () => navigate("documents"));
  byId("resumeFromDocuments").addEventListener("click", () => {
    if (selectedCase) navigate(workflowView(selectedCase.state));
  });
  byId("processingDocuments").addEventListener("click", () => navigate("documents"));
  byId("resumeMission").addEventListener("click", run(() => selectedCase && continueAfterVerification(selectedCase.id)));
  byId("fraudStatus").value = "pending";
}
bootWorkspace();
