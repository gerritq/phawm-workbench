"use strict";

const preview = Boolean(window.PHAWM_PREVIEW);
const auditStorageKey = preview ? "phawm-v2-demo" : "phawm-v2";
const app = document.querySelector("#app");
const editor = document.querySelector("#editor");
const identity = document.querySelector("#identity");
let state = { records: [], reports: [], files: [], schema: {} };
let participant = null;
let auditId = localStorage.getItem(auditStorageKey);
let search = "";
let statusFilter = "all";
let toastTimer;
let syncTimer;

const names = { request: "Evaluation request", tool: "Tool", audit: "Evaluation workspace", observation: "Observation", evidence: "Evidence", effect: "Effect", thread: "Discussion", comment: "Comment", criterion: "Evaluation criterion", evaluation: "Human assessment", finding: "Finding", recommendation: "Recommendation", response: "Response", flag: "Content report" };
const nav = [
  ["overview", "◫", "Overview"], ["observations", "▤", "Observations"],
  ["evaluations", "▥", "Evaluations"], ["reports", "▦", "Reports"],
];
const sections = {
  observations: { observations: "Observations", evidence: "Evidence", discussions: "Discussions", effects: "Benefits & harms" },
  evaluations: { evaluations: "Requests", criteria: "Criteria", assessments: "Assessments", conversations: "Discussions", findings: "Findings", actions: "Recommendations", history: "Activity" },
};
function sectionFor(page) {
  return Object.keys(sections).find(key => page in sections[key]) || page;
}

function sectionLinks(page) {
  const section = sections[sectionFor(page)];
  if (!section) return "";
  return `<nav class="tabs" aria-label="${sectionFor(page)}">${Object.entries(section).map(([key, title]) =>
    `<a href="#${key}" ${key === page ? 'aria-current="page"' : ""}>${title}</a>`).join("")}</nav>`;
}

const views = {
  observations: { title: "Observations", subtitle: "Record something noticed, experienced or worth investigating. Evidence and effects can be added later.", kinds: ["observation"], create: "observation" },
  evidence: { title: "Evidence", subtitle: "Sources, outputs and examples that help others inspect an observation.", kinds: ["evidence"], create: "evidence" },
  discussions: { title: "Discussions", subtitle: "Make room for context, alternative interpretations and disagreement.", kinds: ["thread"], create: "thread" },
  effects: { title: "Benefits & harms", subtitle: "Describe an actual or possible impact of an observation. You can assess that impact against a criterion in Evaluations.", kinds: ["effect"], create: "effect" },
  evaluations: { title: "Evaluation requests", subtitle: "Ask others to evaluate the selected tool or open a request to contribute.", kinds: ["request"], create: "request" },
  conversations: { title: "Evaluation discussions", subtitle: "Discuss a request or a human assessment.", kinds: ["thread"], create: "thread" },
  assessments: { title: "Human assessments", subtitle: "Apply a criterion and explain your judgement. Cite evidence where available.", kinds: ["evaluation"], create: "evaluation" },
  criteria: { title: "Evaluation criteria", subtitle: "Define meaningful criteria and record human assessments against them.", kinds: ["criterion"], create: "criterion" },
  findings: { title: "Findings", subtitle: "Bring observations and evidence together, keeping uncertainty and dissent visible.", kinds: ["finding"], create: "finding" },
  actions: { title: "Recommendations & responses", subtitle: "Propose an action, record a response and follow what happens next.", kinds: ["recommendation", "response"], create: "recommendation" },
};

const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const get = id => state.records.find(r => r.id === id);
const hidden = r => r.data.moderation === "hidden";
const demoPrefix = () => state.records.find(r => r.kind === "audit")?.id === auditId ? "audit" : "second";
const currentAudit = () => get(auditId);
const currentRecords = () => state.records.filter(r => r.audit_id === auditId && !hidden(r));
const ofKind = kind => currentRecords().filter(r => r.kind === kind);
const route = () => location.hash.slice(1) || "overview";
const date = value => new Date(value).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const dateTime = value => new Date(value).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
const clip = (text, length = 185) => String(text || "").length > length ? String(text).slice(0, length) + "…" : String(text || "");
const newButton = (kind, label, defaults = {}, primary = false) => preview ? "" : `<button class="${primary ? "primary" : ""}" data-new="${kind}" data-defaults="${esc(JSON.stringify(defaults))}">${esc(label || `Add ${names[kind].toLowerCase()}`)}</button>`;
const badge = (text, color = "") => `<span class="tag ${color}">${esc(text)}</span>`;
const visibleLink = id => {
  const r = get(id);
  return r && !hidden(r) ? `<a href="#record/${esc(id)}">${esc(r.data.title)}</a>` : `<span class="subtle">Unavailable record</span>`;
};

async function api(path, options = {}) {
  if (preview) return window.PHAWM_PREVIEW.request(path, options);
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", "X-Workbench-Request": "1", ...options.headers },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The request could not be completed");
  return data;
}

function toast(message) {
  const element = document.querySelector("#toast");
  element.textContent = message;
  element.style.display = "block";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { element.style.display = "none"; }, 5000);
}

async function refresh() {
  state = await api("/api/state");
  const audits = state.records.filter(r => r.kind === "audit" && !hidden(r));
  if (!audits.some(r => r.id === auditId)) auditId = audits[0]?.id || null;
  if (auditId) localStorage.setItem(auditStorageKey, auditId);
  render();
  watchSync();
}

function watchSync() {
  clearTimeout(syncTimer);
  if (!state.wikibase?.running && !state.wikibase?.restoring) return;
  syncTimer = setTimeout(async () => {
    try {
      const status = await api("/api/wikibase/status");
      state.wikibase = status;
      const box = document.querySelector("#wikibase-status");
      if (box) box.innerHTML = connectionStatus();
      if (route().startsWith("record/") && !editor.open) render();
      if (status.running || status.restoring) watchSync();
      else { await refresh(); toast(status.error || status.progress); }
    } catch (error) { toast(error.message); }
  }, 1500);
}

const uploadsDisabled = () => state.wikibase?.checked?.uploads_enabled === false || state.wikibase?.error?.includes("uploaddisabled");

function connectionStatus() {
  const wb = state.wikibase;
  if (!wb) return '<p class="subtle">Restart the server to load the Wikibase connector.</p>';
  return `<div class="status-line">${badge(wb.connected ? `Connected as ${wb.account}` : "Not authenticated", wb.connected ? "green" : "amber")}${badge(`${wb.pending} pending`)}</div><p role="status" aria-live="polite">${esc(wb.progress)}</p>${wb.error ? `<p class="error">${esc(uploadsDisabled() ? "This sandbox disables file uploads at site level. Changing bot permissions cannot enable uploads. Attachments remain saved locally; shared files need a separate host." : wb.error)}</p>` : ""}${wb.credential_error ? `<p class="error">${esc(wb.credential_error)}</p>` : ""}<p class="subtle">${wb.remembered ? "Login saved in macOS Keychain; reconnects after a server restart." : "Session-only login; the credential is not saved."}</p>${wb.checked ? `<p class="subtle">API checked: ${esc(wb.checked.site)} · ${esc(wb.checked.generator)}</p>` : ""}<p class="subtle">Automatic sync: ${wb.enabled ? "enabled; writes require an active connection" : "paused until you publish"}. ${wb.mapped} contribution Items linked.</p>`;
}

function connectionPanel() {
  const wb = state.wikibase || {};
  return `<section class="panel connection-panel"><div class="panel-head"><h2>Wikibase connection</h2><a href="https://phawm-sandbox.wikibase.cloud/wiki/Main_Page" target="_blank" rel="noopener noreferrer">Open sandbox</a></div><div class="panel-body"><div id="wikibase-status">${connectionStatus()}</div><div class="record-links"><button data-wb-check>Check API</button><button class="primary" data-wb-connect>${wb.connected ? "Reconnect credential" : "Connect Admin1 app credential"}</button><button data-wb-plan>Review publishing plan</button><button data-wb-pull ${wb.running ? "disabled" : ""}>Pull remote records</button>${wb.connected || wb.remembered || wb.restoring ? '<button data-wb-disconnect>Sign out and forget</button>' : ""}${wb.enabled ? '<button data-wb-pause>Pause automatic sync</button>' : ""}</div><p class="notice">Publishing makes contribution text and its imported history readable on the sandbox. Wiki revisions use the connected account; original local participant labels remain explicitly unverified. On an upload-enabled host, PNG/JPG/PDF attachments and earlier attachment revisions publish with the evidence. This sandbox currently disables file uploads. Local reports and moderation flags remain local.</p><p class="subtle">Use a generated bot username and password from <a href="https://phawm-sandbox.wikibase.cloud/wiki/Special:BotPasswords" target="_blank" rel="noopener noreferrer">your sandbox’s BotPasswords page</a>. Choose Keep me connected on this Mac to save the bot credential in macOS Keychain. Session cookies stay in memory. Sign out and forget removes the saved credential.</p></div></section>`;
}

function head(title, subtitle, buttons = "") {
  if (preview) buttons = "";
  return `<div class="page-head"><div><div class="eyebrow">${esc(currentAudit()?.data.project || "Tool evaluation")}</div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><div class="head-buttons">${buttons}</div></div>`;
}

function render() {
  const page = route().split("/")[0];
  const record = page === "record" ? get(route().split("/")[1]) : null;
  if (record?.audit_id && record.audit_id !== auditId) {
    auditId = record.audit_id;
    localStorage.setItem(auditStorageKey, auditId);
  }
  const current = record ? recordView(record) : page;
  const active = sectionFor(current);
  const audits = state.records.filter(r => r.kind === "audit" && !hidden(r));
  app.innerHTML = `<div class="shell">
    <aside class="sidebar"><div class="brand"><a href="https://phawm.org/" target="_blank" rel="noopener noreferrer" aria-label="PHAWM project website"><img class="brand-logo" src="${preview ? "./phawm-logo.png" : "/phawm-logo.png"}" alt="PHAWM" width="1000" height="231"></a><small>AI Evaluation Workbench · V2</small></div>
    <div class="nav-caption">Your workbench</div><nav aria-label="Workbench">${nav.map(([key, icon, label]) => `<a href="#${key}" class="${active === key ? "active" : ""}" ${active === key ? 'aria-current="page"' : ""}><span class="navicon" aria-hidden="true">${icon}</span>${label}</a>`).join("")}</nav>
    <div class="sidebar-bottom"><strong>Evidence shapes understanding.</strong>Contribute a little, or stay for the discussion. Every perspective matters.<p><a href="#settings">${preview ? "About this demo" : "Pilot settings"}</a></p></div></aside>
    <div class="workspace"><header class="topbar"><div class="breadcrumb">AI tools <span aria-hidden="true"> / </span><strong>${esc(currentAudit()?.data.title || "New workbench")}</strong></div><div class="top-actions"><span class="pilot-pill">${preview ? "Read-only demo · English" : "Local pilot · English"}</span>${preview ? badge("Browse only") : `<button class="identity-button" data-identity><span class="avatar" aria-hidden="true">${esc((participant || "?").slice(0, 2).toUpperCase())}</span><span class="identity-name">${esc(participant || "Choose participant")}</span></button>`}</div></header>
    <div class="pilot-banner">${preview ? 'Browse-only demonstration · All records are fictional. No changes can be saved or published. <a href="#settings">About this demo</a>' : `Local participant names are unverified. ${state.wikibase?.connected ? `Wikibase writes use ${esc(state.wikibase.account)} · ${state.wikibase.pending} contributions pending.` : "Local records are saved; connect Wikibase in Pilot settings to publish."} <a href="#settings">Connection & pilot details</a>`}</div>
    <main class="main" id="main" tabindex="-1"><div class="kicker-line"><label for="audit-switch">AI tool and evaluation</label><select class="audit-select" id="audit-switch">${audits.map(r => `<option value="${esc(r.id)}" ${r.id === auditId ? "selected" : ""}>${esc(get(r.data.tool_id)?.data.title)} · ${esc(r.data.title)} · ${esc(r.data.status)}</option>`).join("") || '<option>No tools selected</option>'}</select>${preview ? "" : '<button class="small quiet" data-new="tool">Add tool</button><button class="small quiet" data-new="audit">New workspace</button>'}</div><div id="page-content">${sectionLinks(current)}${content(page)}</div><footer class="footer-note">Community findings inform decisions; they do not establish community consensus. Contributions and revisions remain traceable. All times are shown in your browser’s timezone.</footer></main></div></div>`;
  document.title = `${nav.find(([key]) => key === active)?.[2] || "Tool evaluation"} · PHAWM`;
}

function content(page) {
  if (page === "settings") return settings();
  if (!currentAudit()) return head("Start a tool evaluation", "Create a tool record, then open a workspace for its current version.", newButton("tool", "Add a tool", {}, true) + newButton("audit", "Create workspace")) + '<div class="panel empty"><h2>Your workbench is ready</h2><p>No evaluation data has been added yet.</p></div>';
  if (page === "record") return detail(route().split("/")[1]);
  if (page === "reports") return reports();
  if (page === "history") return activity();
  if (views[page]) return listPage(page);
  return overview();
}

function overview() {
  const workspace = currentAudit();
  const tool = get(workspace.data.tool_id);
  return head("Evaluate AI tools together", "Choose a tool above. Share what you notice or help answer a question about how the tool works.") +
    `<div class="settings-grid journeys">
      <section class="setting"><div class="eyebrow">Observations</div><h2>Share an experience</h2>
        <p>Describe what happened, attach evidence and discuss who could benefit or be harmed.</p>
        <div class="record-links"><a class="button" href="#observations">Explore observations</a>${newButton("observation", "Record observation", {}, true)}</div>
      </section>
      <section class="setting"><div class="eyebrow">Evaluations</div><h2>Request or contribute</h2>
        <p>Ask a question, define criteria and contribute an assessment. Follow findings through to recommendations.</p>
        <div class="record-links"><a class="button" href="#evaluations">Browse requests</a>${newButton("request", "Request evaluation", { status: "Open" }, true)}</div>
      </section>
    </div>
    <section class="hero"><div class="hero-copy"><div class="eyebrow">Selected tool</div><h2>${esc(tool?.data.title)}</h2>
    <p>${esc(tool?.data.description)}</p>${tool?.data.url ? `<a href="${esc(tool.data.url)}" target="_blank" rel="noopener">Tool website</a>` : ""}</div>
    <div class="hero-meta"><h3>${esc(workspace.data.title)}</h3><p>${esc(workspace.data.description)}</p>
    ${preview ? "" : `<button data-edit="${esc(workspace.id)}">Edit scope</button>`}</div></section>
    <div class="settings-grid">${[["observation","Recent observations"],["request","Open requests"]].map(([kind,label]) =>
      `<section class="panel"><div class="panel-head"><h2>${label}</h2></div>${ofKind(kind).filter(r => kind !== "request" || r.data.status === "Open").slice(-2).reverse().map(card).join("") || empty(kind)}</section>`).join("")}</div>`;
}

function recordView(record) {
  const thread = record.kind === "comment" ? get(record.data.thread_id) : record;
  if (thread?.kind === "thread" && (thread.data.request_id || thread.data.evaluation_ids?.length)) return "conversations";
  return record.kind === "comment" ? "discussions" : viewFor(record.kind);
}

function recordsFor(page) {
  return currentRecords().filter(r => {
    if (!views[page].kinds.includes(r.kind)) return false;
    if (page === "discussions") return r.data.observation_ids?.length;
    if (page === "conversations") return r.data.request_id || r.data.evaluation_ids?.length;
    return true;
  });
}

function empty(kind) {
  return `<div class="empty"><h3>No ${esc(names[kind]?.toLowerCase() || "matching record")} yet</h3><p>Add a contribution when you have something to share.</p></div>`;
}

function card(record) {
  const d = record.data;
  const children = currentRecords().filter(r => Object.values(r.data).some(v => v === record.id || (Array.isArray(v) && v.includes(record.id))));
  const status = d.status || d.result || d.valence || d.stance || d.metric_type || d.evidence_type;
  const sources = [...(d.observation_ids || []), ...(d.evaluation_ids || []), ...(d.finding_ids || []), d.observation_id, d.request_id, d.criterion_id, d.effect_id].filter(Boolean);
  return `<article class="record ${record.kind === "comment" && d.reply_to ? "comment-indent" : ""}"><div class="record-top"><div class="kicker-line">${badge(names[record.kind])}${d.synthetic ? badge("Fictional example", "amber") : ""}${status ? badge(status, d.valence === "Harmful" ? "red" : "") : ""}</div><div class="record-controls">${preview ? "" : `<button data-edit="${esc(record.id)}">Edit</button>`}<button data-history="${esc(record.id)}">History</button></div></div><a class="record-title" href="#record/${esc(record.id)}" dir="auto">${esc(d.title)}</a><p dir="auto">${esc(clip(d.description || d.content))}</p><div class="record-meta">${esc(record.created_by)} · ${date(record.created_at)} · Revision ${record.revision}${d.project ? ` · ${esc(d.project)}` : ""}</div>${sources.length ? `<div class="record-links">${sources.map(visibleLink).join(" · ")}</div>` : ""}${children.length ? `<div class="record-links">${[...new Set(children.map(r => r.kind))].map(kind => `<span class="tag">${children.filter(r => r.kind === kind).length} ${esc(names[kind].toLowerCase())}</span>`).join("")}</div>` : ""}</article>`;
}

function listPage(page) {
  const view = views[page];
  const extra = page === "actions" ? newButton("response", "Record response") : "";
  const all = recordsFor(page);
  const statuses = [...new Set(all.map(r => r.data.status || r.data.result || r.data.valence || r.data.evidence_type || r.data.metric_type).filter(Boolean))];
  return head(view.title, view.subtitle, extra + newButton(view.create, `+ ${view.create === "observation" ? "Record observation" : "Add " + names[view.create].toLowerCase()}`, {}, true)) +
    `<div class="toolbar"><div class="search"><label class="visually-hidden" for="record-search">Search ${esc(view.title.toLowerCase())}</label><input id="record-search" placeholder="Search ${esc(view.title.toLowerCase())}…" value="${esc(search)}" type="search"></div><label class="visually-hidden" for="status-filter">Filter records</label><select id="status-filter"><option value="all">All records</option>${statuses.map(s => `<option ${statusFilter === s ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></div><div id="results" class="panel">${listResults(page)}</div>`;
}

function listResults(page) {
  const rows = recordsFor(page).filter(r =>
    JSON.stringify(r.data).toLowerCase().includes(search.toLowerCase()) && (statusFilter === "all" || Object.values(r.data).includes(statusFilter)));
  return rows.reverse().map(card).join("") || `<div class="empty"><h3>${search || statusFilter !== "all" ? "No matching contributions" : "A space for your first contribution"}</h3><p>${search ? "Try another search or clear the filter." : preview ? "No examples here for this tool." : "Use the button above to add a record."}</p></div>`;
}

function viewFor(kind) {
  return Object.keys(views).find(key => views[key].kinds.includes(kind)) || "overview";
}

function detail(id) {
  const r = get(id);
  if (!r || hidden(r)) return head("Content unavailable", "This record was not found or has been hidden through local moderation.") + '<a href="#overview">Return to overview</a>';
  if (r.audit_id && r.audit_id !== auditId) {
    auditId = r.audit_id;
    localStorage.setItem(auditStorageKey, auditId);
  }
  const d = r.data;
  const scalarLabels = { content: "Evidence content", status: "Current status", resulting_status: "Status recorded by this response", occurrence: "Has it happened?", valence: "Helpful or harmful", likelihood: "Likelihood (0–1)", magnitude: "Magnitude (0–1)", affected_groups: "Affected groups", project: "Wikimedia project", language: "Language", community: "Community", policies: "Policies / guidelines", workflow: "Workflow", topic: "Topic", uncertainty: "Uncertainty", dissent: "Dissenting views", target: "Addressed to", metric_type: "Criterion type", threshold: "Meaningful threshold", method: "Assessment method", result: "Assessment result", evidence_type: "Evidence type", captured_at: "Source capture date", claim_id: "Wikidata claim / revision", source_version: "Source version", version: "Tool version", maintainer: "Maintainer", stance: "Contribution", resolution: "Resolution" };
  const linkLabels = { request_id: "Evaluation request", evaluation_ids: "Human assessments", tool_id: "Tool", observation_id: "Observation", observation_ids: "Observations", thread_id: "Discussion", thread_ids: "Discussions", reply_to: "Reply to", evidence_ids: "Supporting evidence", effect_id: "Effect", effect_ids: "Related effects", criterion_id: "Criterion", finding_ids: "Findings", recommendation_id: "Recommendation", target_id: "Reported content" };
  let fields = "";
  for (const [key, label] of Object.entries(scalarLabels)) if (d[key] !== undefined && d[key] !== "") fields += `<dt>${label}</dt><dd dir="auto">${esc(d[key])}</dd>`;
  for (const [key, label] of Object.entries(linkLabels)) if (d[key]?.length) fields += `<dt>${label}</dt><dd>${(Array.isArray(d[key]) ? d[key] : [d[key]]).map(visibleLink).join(" ")}</dd>`;
  if (d.url) fields += `<dt>Source link</dt><dd><a href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">${esc(d.url)}</a></dd>`;
  if (d.file_id || d.attachment_url) {
    const shared = d.file_id ? state.wikibase?.attachments?.[d.file_id] : d;
    const published = !d.file_id || shared?.status === "published";
    fields += `<dt>Attached file</dt><dd>${d.file_id ? `<a href="/files/${esc(d.file_id)}" download>${esc(state.files.find(f => f.id === d.file_id)?.name || "Download local evidence")}</a> ` : esc(d.attachment_name)} ${badge(published ? "Published" : shared?.status || "Saved locally", published ? "green" : "amber")}${published && shared?.attachment_url ? `<div><a href="${esc(shared.attachment_url)}" target="_blank" rel="noopener noreferrer">Open shared attachment</a> · <a href="${esc(shared.attachment_page)}" target="_blank" rel="noopener noreferrer">File history</a></div>` : ""}${shared?.error ? `<p class="error">${esc(shared.error)}</p>` : ""}</dd>`;
  }
  const linked = currentRecords().filter(other => other.id !== r.id && Object.values(other.data).some(v => v === r.id || Array.isArray(v) && v.includes(r.id)));
  const buttons = r.kind === "request" ?
    (d.status === "Open" ? newButton("criterion", "Define criterion", { request_id: r.id }) + newButton("evaluation", "Contribute assessment", { request_id: r.id }, true) : "") + newButton("thread", "Discuss request", { request_id: r.id }) :
    r.kind === "criterion" ? newButton("evaluation", "Assess against criterion", { criterion_id: r.id, request_id: d.request_id }) :
    r.kind === "evaluation" ? newButton("thread", "Discuss assessment", { evaluation_ids: [r.id] }) + newButton("finding", "Record finding", { evaluation_ids: [r.id] }) + newButton("recommendation", "Recommend action", { evaluation_ids: [r.id] }) :
    r.kind === "observation" ? newButton("recommendation", "Recommend action", { observation_ids: [r.id] }) +  newButton("evidence", "Add evidence", { observation_id: r.id }) + newButton("effect", "Describe effect", { observation_id: r.id }) + newButton("thread", "Start discussion", { observation_ids: [r.id] }) : r.kind === "thread" ? newButton("comment", "Join discussion", { thread_id: r.id }, true) : r.kind === "finding" ? newButton("recommendation", "Propose action", { finding_ids: [r.id] }, true) : r.kind === "recommendation" ? newButton("response", "Record response", { recommendation_id: r.id }, true) : r.kind === "effect" ? newButton("evaluation", "Assess this effect", { effect_id: r.id }, true) : "";
  const remote = state.wikibase?.links?.[r.id];
  return `<a href="#${recordView(r)}" class="back">Back to ${esc(views[recordView(r)]?.title || "overview")}</a><div class="page-head"><div><div class="kicker-line">${badge(names[r.kind])}${d.synthetic ? badge("Fictional example", "amber") : ""}${remote ? `<a href="${esc(remote.url)}" target="_blank" rel="noopener noreferrer">Wikibase ${esc(remote.qid)}</a> ${badge(remote.local_revision === r.revision ? "Synced revision" : "Local changes pending", remote.local_revision === r.revision ? "green" : "amber")}` : ""}</div><h1 class="detail-title" dir="auto">${esc(d.title)}</h1><p>${esc(r.created_by)} · ${dateTime(r.created_at)} · Revision ${r.revision}</p></div><div class="head-buttons">${preview ? "" : `<button data-edit="${esc(r.id)}">Edit</button>`}<button data-history="${esc(r.id)}">History</button></div></div>
    <div class="two-col"><div><section class="panel"><div class="panel-body">${d.synthetic ? '<p class="notice">This is an invented test record. It does not establish actual tool behaviour or represent a real participant’s statement.</p>' : ""}<p class="detail-body" dir="auto">${esc(d.description || "")}</p><div class="detail-section"><dl class="detail-fields">${fields}</dl></div><div class="record-links">${buttons}</div></div></section>
    ${r.kind === "thread" ? `<section class="panel"><div class="panel-head"><h2>Discussion</h2>${newButton("comment", "Add comment", { thread_id: r.id })}</div>${linked.filter(x => x.kind === "comment").map(card).join("") || empty("comment")}</section>` : ""}
    ${r.kind === "recommendation" ? `<section class="panel"><div class="panel-head"><h2>Responses</h2></div>${linked.filter(x => x.kind === "response").map(card).join("") || empty("response")}</section>` : ""}</div><aside><section class="panel"><div class="panel-head"><h2>Connected contributions</h2></div><div class="panel-body linked">${linked.filter(x => !["comment", "flag"].includes(x.kind)).map(x => `<div>${badge(names[x.kind])}<br>${visibleLink(x.id)}</div>`).join("") || '<p class="subtle">Related contributions will appear here.</p>'}</div></section>${preview ? "" : `<section class="panel"><div class="panel-body"><h3>Keep the record useful</h3><p class="subtle">Question an interpretation in discussion, or report content that needs moderation.</p><button class="small" data-flag="${esc(r.id)}">Report content</button>${r.kind === "comment" ? newButton("comment", "Reply", { thread_id: d.thread_id, reply_to: r.id }) : ""}</div></section>`}</aside></div>`;
}

function semanticDownloads() {
  const base = preview ? `./${demoPrefix()}.` : `/api/export?audit=${encodeURIComponent(auditId)}&format=`;
  return `<section class="setting"><h2>Semantic web data</h2><p>Current visible records from this evaluation, their relationships and unverified contributor identities. Includes file metadata, without file bytes or full revision history.</p><p><a class="button" href="${base}ttl" download>Download Turtle</a> <a class="button" href="${base}jsonld" download>Download JSON-LD</a></p><p><a href="${preview ? "./ontology.ttl" : "/ontology.ttl"}" download>Download evaluation ontology (v0.1)</a></p></section>`;
}

function reports() {
  if (preview) return head("Reports", "A frozen report from the fictional case, available for browsing and printing.") + `<div class="settings-grid"><section class="setting"><h2>Fictional evaluation report</h2><p>Follow the evidence, interpretations, findings, recommendations and responses in one document.</p><a class="button" href="./${demoPrefix() === "audit" ? "report" : "second"}.html" target="_blank" rel="noopener">Open report / print PDF</a></section><section class="setting"><h2>Example data</h2><p>Download both fictional examples and their history. This file contains no live evaluation data or login credentials.</p><a class="button" href="./preview.json" download>Download fictional example</a></section>${semanticDownloads()}</div>`;
  const rows = state.reports.filter(r => r.audit_id === auditId);
  return head("Reports", "Save a dated view of the evaluation, or take a complete copy of the local records with you.", '<button class="primary" data-create-report>Create dated report</button>') +
    `<div class="settings-grid"><section class="setting"><h2>Full JSON backup</h2><p>Records, relationships, revision history, report snapshots and uploaded evidence. Includes hidden content and unverified participant labels.</p><a class="button" href="/api/export" download>Download JSON</a></section><section class="setting"><h2>CSV collection</h2><p>One table per record type in a ZIP, plus the full JSON backup for exact values, attachments and history. Contains all local evaluations.</p><a class="button" href="/api/export?format=csv" download>Download CSV ZIP</a></section>${semanticDownloads()}</div><section class="panel moderation-list"><div class="panel-head"><h2>Dated evaluation snapshots</h2><span class="count">${rows.length}</span></div>${rows.map(r => `<div class="reports-row"><div><strong>${dateTime(r.created_at)}</strong><small>Generated by ${esc(r.created_by)} · Historical snapshot</small></div><a href="/reports/${esc(r.id)}" target="_blank" rel="noopener">Open report / print PDF</a></div>`).join("") || '<div class="empty">No snapshots yet. Creating one keeps the evaluation open.</div>'}</section><div class="notice">Reports are immutable snapshots. Later edits or moderation do not remove content from earlier reports or downloaded backups. Review reports before sharing.</div>`;
}

function activity() {
  setTimeout(loadActivity, 0);
  return head("Evaluation activity", "Follow how contributions and interpretations change over time. Open a record’s history to inspect each revision.") + '<section class="panel"><div class="panel-body" id="activity-list">Loading activity…</div></section>';
}

async function loadActivity() {
  try {
    const rows = await api(`/api/activity?audit=${encodeURIComponent(auditId)}`);
    const target = document.querySelector("#activity-list");
    if (target) target.innerHTML = rows.map(row => `<div class="activity"><span class="activity-mark" aria-hidden="true"></span><div><p><strong>${esc(row.actor)}</strong> · ${esc(row.action)}</p><p>${visibleLink(row.record_id)}</p><small>${dateTime(row.at)} · Revision ${row.revision}</small></div></div>`).join("") || "No activity yet.";
  } catch (error) { toast(error.message); }
}

function settings() {
  const sources = state.schema.sources || {};
  if (preview) return head("About this demo", "Explore the tool evaluation workflow using two fictional examples.") + `<div class="settings-grid"><section class="setting"><h2>Browse only</h2><p>You can explore observations, evidence, discussions, effects, assessments, findings, recommendations and history. Editing, uploads and sign-in are disabled.</p><p>This is a static demonstration with no connection to the live evaluation or Wikibase account. Its contents are fictional and do not establish actual tool behaviour.</p></section><section class="setting"><h2>Shared files</h2><p>The local workbench accepts evidence attachments, but the current Wikibase sandbox disables file uploads at site level. Shared binary evidence awaits an approved file host or an upload-enabled deployment.</p></section><section class="setting"><h2>Source and specification</h2><p>The full application runs locally with Python. The repository documents the remaining requirements and pilot limitations.</p><a href="https://github.com/gerritq/phawm-workbench" target="_blank" rel="noopener">View the project</a><p><a href="https://github.com/gerritq/phawm-workbench/blob/main/README_CORE_GAPS.md" target="_blank" rel="noopener">Core objectives and remaining work</a></p></section><section class="setting"><h2>People interpret the evidence</h2><p>English interface for Wikidata contributors. Effects use provisional likelihood and magnitude scales. No automated assessments or community decisions are produced.</p><a href="${esc(sources.prove_repository)}/commit/${esc(sources.prove_commit)}" target="_blank" rel="noopener">Inspected ProVe source version</a></section></div>`;
  const flags = ofKind("flag");
  const hiddenRecords = state.records.filter(r => hidden(r) && (r.audit_id === auditId || r.id === auditId));
  return head("Pilot settings", "A small, local environment for trying the tool evaluation workflow.") + connectionPanel() + `<div class="settings-grid">
    <section class="setting"><div class="eyebrow">Storage & identity</div><h2>Saved on this computer</h2><p>Contributions are saved in the local SQLite database, including evidence files and revisions. Restarting the server retains them.</p><p>Participant: <strong>${esc(participant || "Not chosen")}</strong> · Unverified local name. This is a trusted-user pilot, with no authentication or permission separation.</p><button data-identity>Change participant</button><p class="notice">Anyone using this local server can edit, moderate or export its records. Do not use it for sensitive evidence.</p></section>
    <section class="setting"><div class="eyebrow">Wikibase storage</div><h2>Linked Items and versioned text</h2><p>Contribution records sync as Items, with typed Properties for links, dates and effect values. Full text and original local history are preserved on versioned wiki pages.</p><p>SQLite is the local cache and pending-change store. The upload connector supports PNG/JPG/PDF on an upload-enabled host. This sandbox currently disables file uploads; a shared file host is required. Reports and moderation flags remain local. Wikimedia single sign-on and verified per-participant identity remain separate work.</p><a href="/api/schema" target="_blank" rel="noopener">Inspect the concept mapping</a></section>
    <section class="setting"><div class="eyebrow">Source reference</div><h2>ProVe · latest inspected main</h2><p>Checked ${esc(sources.checked_on)}. This identifies source code; it does not confirm the version of a running ProVe service.</p><a href="${esc(sources.prove_repository)}/commit/${esc(sources.prove_commit)}" target="_blank" rel="noopener"><code>${esc(sources.prove_commit)}</code></a><p>No ProVe model, database or processing service is installed. Evidence is contributed manually for this pilot.</p>${newButton("tool", "Add another tool version")}</section>
    <section class="setting"><div class="eyebrow">Methodology</div><h2>People interpret the evidence</h2><p>English interface for Wikidata contributors. Effects use a provisional 0–1 likelihood and magnitude scale. No combined scores or automated conclusions are produced.</p><p>Observations may start without evidence or effects. Findings require supporting observations and evidence. Responses update their recommendation’s status.</p><p>The PHAWM reference requires a documented compatibility mapping, especially for actual/potential effects and action recommendations.</p><a href="${esc(sources.phawm_repository)}/commit/${esc(sources.phawm_commit)}" target="_blank" rel="noopener">PHAWM reference commit</a></section></div>
    <section class="panel moderation-list"><div class="panel-head"><h2>Local moderation</h2><span class="tag amber">Trusted participants only</span></div><div class="panel-body"><p class="subtle">Hiding removes content from normal views. Its history, attachments and existing report snapshots remain in the local record. This is not confidential suppression.</p><div class="field"><label for="moderation-target">Contribution to review</label><select id="moderation-target"><option value="">Choose a contribution</option>${currentRecords().filter(r => r.kind !== "flag").map(r => `<option value="${esc(r.id)}">${esc(names[r.kind])}: ${esc(r.data.title)}</option>`).join("")}</select></div><button data-review-selected>Review / hide contribution</button></div>${hiddenRecords.map(r => `<div class="reports-row"><div><strong>${esc(r.data.title)}</strong><small>Hidden · ${esc(r.id)}</small></div><button data-restore="${esc(r.id)}">Restore visibility</button></div>`).join("")}</section>
    <section class="panel"><div class="panel-head"><h2>Content reports</h2><span class="count">${flags.filter(f => f.data.status === "Open").length} open</span></div>${flags.map(card).join("") || '<div class="empty">No content has been reported.</div>'}</section>`;
}

const common = [
  { key: "title", label: "Title", required: true, max: 240 },
  { key: "description", label: "Description", type: "textarea", required: true },
];
const context = [
  { key: "project", label: "Wikimedia project", placeholder: "Wikidata" }, { key: "language", label: "Language", placeholder: "English" },
  { key: "community", label: "Community" }, { key: "policies", label: "Policies or guidelines", type: "textarea" },
  { key: "workflow", label: "Workflow" }, { key: "topic", label: "Topic area" }, { key: "affected_groups", label: "Affected groups" },
];
const link = (key, label, kind, multiple = false, required = true) => ({ key, label, link: kind, multiple, required });
const select = (key, label, options, required = true) => ({ key, label, options, required });

function definition(kind) {
  const recStatuses = state.schema.entities.recommendation.statuses;
  const defs = {
    tool: [...common, { key: "version", label: "Version or source commit", required: true }, { key: "url", label: "Tool URL", type: "url" }, { key: "maintainer", label: "Developer or maintainer" }],
    audit: [...common, link("tool_id", "Tool and version", "tool"), select("status", "Lifecycle", state.schema.entities.audit.statuses), ...context],
    observation: [...common, ...context, { key: "uncertainty", label: "Questions or uncertainty", type: "textarea" }],
    evidence: [common[0], link("observation_id", "Observation", "observation"), select("evidence_type", "Evidence type", ["URL", "Reference", "Screenshot", "Diff", "Tool output", "Policy", "Document", "Note"]), { ...common[1], required: false }, { key: "url", label: "Source URL", type: "url" }, { key: "content", label: "Source passage, output or notes", type: "textarea" }, { key: "upload", label: "Attach a file", type: "file", hint: "Up to 5 MB. PNG, JPG and PDF can publish on an upload-enabled host, including earlier revisions. This sandbox disables file uploads; files remain local until a separate shared host is connected. TXT/CSV/JSON files stay local; paste their contents above or use a public URL before publishing. Share only evidence suitable for public access." }, { key: "source_version", label: "Tool version or processing task ID" }, { key: "captured_at", label: "Source capture date", type: "date" }, { key: "claim_id", label: "Wikidata statement ID, revision or diff" }],
    effect: [...common, link("observation_id", "Observation", "observation"), select("occurrence", "Has this happened, or could it happen?", ["Actual", "Potential"]), select("valence", "Was this helpful or harmful?", ["Helpful", "Harmful"]), { key: "likelihood", label: "How likely is it to occur or recur?", type: "number", required: true, hint: "Provisional scale: 0 = impossible, 1 = certain. Enter your assessment; it is not automatically calculated." }, { key: "magnitude", label: "How significant is the effect?", type: "number", required: true, hint: "Provisional scale: 0 = no impact, 1 = very large impact." }, { key: "affected_groups", label: "Who is affected?" }],
    request: [...common, select("status", "Request status", state.schema.entities.request.statuses)],
    thread: [...common, link("observation_ids", "Observations", "observation", true, false), link("request_id", "Evaluation request", "request", false, false), link("evaluation_ids", "Assessments", "evaluation", true, false)],
    comment: [...common, link("thread_id", "Discussion", "thread"), link("reply_to", "Reply to a comment (optional)", "comment", false, false), select("stance", "What does this contribution add?", ["Context", "Support", "Disagreement", "Uncertainty", "Alternative interpretation", "Request for evidence"], false)],
    criterion: [...common, link("request_id", "Evaluation request (optional)", "request", false, false), select("metric_type", "Criterion type", ["Qualitative", "Quantitative"]), { key: "threshold", label: "What would meaningful evidence or a threshold look like?", type: "textarea", required: true }, { key: "method", label: "How could participants assess this?", type: "textarea" }],
    evaluation: [...common, link("request_id", "Evaluation request (optional)", "request", false, false), link("effect_id", "Benefit or harm (optional)", "effect", false, false), link("criterion_id", "Evaluation criterion", "criterion"), select("result", "Your assessment", ["Meets criterion", "Does not meet", "Uncertain"]), link("evidence_ids", "Supporting evidence (optional)", "evidence", true, false)],
    finding: [...common, link("evaluation_ids", "Assessments (optional)", "evaluation", true, false), link("observation_ids", "Supporting observations", "observation", true), link("evidence_ids", "Supporting evidence", "evidence", true), link("thread_ids", "Contributing discussions (optional)", "thread", true, false), { key: "uncertainty", label: "Uncertainty and limitations", type: "textarea" }, { key: "dissent", label: "Dissenting or minority views", type: "textarea" }],
    recommendation: [...common, link("finding_ids", "Findings", "finding", true, false), link("observation_ids", "Observations", "observation", true, false), link("evaluation_ids", "Assessments", "evaluation", true, false), { key: "target", label: "Who is the recommendation addressed to?" }, select("status", "Current status", recStatuses)],
    response: [...common, link("recommendation_id", "Recommendation", "recommendation"), select("resulting_status", "Resulting recommendation status", recStatuses)],
    flag: [...common, { key: "target_id", label: "Reported record ID", required: true }, select("status", "Report status", ["Open", "Resolved"]), { key: "resolution", label: "Resolution or moderation explanation", type: "textarea" }],
  };
  return defs[kind];
}

function fieldMarkup(field, values, editing) {
  const value = values[field.key] ?? "";
  const required = field.required ? "required" : "";
  const fieldId = `field-${field.key}`;
  let input;
  if (field.options || field.link) {
    const choices = field.options ? field.options.map(text => [text, text]) : state.records.filter(r => r.kind === field.link && !hidden(r) && (r.kind === "tool" || r.audit_id === auditId)).map(r => [r.id, r.data.title]);
    input = `<select id="${fieldId}" name="${field.key}" ${required} ${field.multiple ? "multiple" : ""} ${editing && ["recommendation_id", "resulting_status"].includes(field.key) ? "disabled" : ""}>${field.multiple ? "" : `<option value="">Choose ${esc(field.label.toLowerCase())}</option>`}${choices.map(([id, text]) => `<option value="${esc(id)}" ${(Array.isArray(value) ? value.includes(id) : value === id) ? "selected" : ""}>${esc(text)}</option>`).join("")}</select>`;
    if (field.multiple) input += '<small>Use Command/Ctrl to select multiple on desktop; tap choices on mobile.</small>';
  } else if (field.type === "textarea") {
    input = `<textarea id="${fieldId}" name="${field.key}" ${required} dir="auto" maxlength="50000">${esc(value)}</textarea>`;
  } else if (field.type === "file") {
    input = `<input id="${fieldId}" name="${field.key}" type="file" accept=".png,.jpg,.jpeg,.pdf,.txt,.csv,.json">${values.file_id || values.attachment_url ? '<small>An existing attachment is retained unless you choose a replacement.</small><label class="checkbox"><input type="checkbox" name="remove_attachment"> Remove the attachment from this revision (earlier revisions retain it)</label>' : ""}`;
  } else {
    input = `<input id="${fieldId}" name="${field.key}" type="${field.type || "text"}" value="${esc(value)}" ${required} ${field.max ? `maxlength="${field.max}"` : ""} ${field.type === "number" ? 'min="0" max="1" step="0.01"' : ""} placeholder="${esc(field.placeholder || "")}">`;
  }
  return `<div class="field"><label for="${fieldId}">${esc(field.label)}${field.required ? " *" : ""}</label>${input}${field.hint ? `<small>${esc(field.hint)}</small>` : ""}</div>`;
}

async function ensureParticipant() {
  if (preview) { toast("This demo is read-only."); return false; }
  if (participant) return true;
  openIdentity();
  toast("Choose a local participant, then try that action again.");
  return false;
}

async function openEditor(kind, id, defaults = {}) {
  if (!(await ensureParticipant())) return;
  let original = id ? (await api(`/api/records/${encodeURIComponent(id)}`)).record : null;
  const values = { project: "Wikidata", language: "English", ...defaults, ...original?.data };
  const fields = definition(kind);
  if (!original && kind === "request") values.status = "Open";
  if (!original && kind === "evaluation" && values.request_id) {
    const criteria = ofKind("criterion").filter(r => r.data.request_id === values.request_id);
    if (criteria.length === 1) values.criterion_id = criteria[0].id;
  }
  const contextKeys = new Set(context.map(f => f.key).concat("uncertainty"));
  let markup = fields.filter(f => kind !== "observation" || !contextKeys.has(f.key)).map(f => fieldMarkup(f, values, !!original && kind === "response")).join("");
  if (kind === "observation") markup += `<details><summary>Context and uncertainty (optional)</summary>${fields.filter(f => contextKeys.has(f.key)).map(f => fieldMarkup(f, values, false)).join("")}</details>`;
  const hint = kind === "evaluation" ? "Choose a criterion for the selected tool. If none exists, define one under Criteria first. Benefits, harms and evidence are optional." : ["thread", "recommendation"].includes(kind) ? "Select at least one source below so others can trace this contribution." : kind === "finding" ? "Link at least one observation and its supporting evidence. Include uncertainty or disagreement where relevant." : kind === "response" ? "Saving a new response updates the recommendation’s status and preserves both changes in history." : kind === "evidence" ? "Add a URL, a file or text. Evidence belongs to one observation and can be added by a different participant." : kind === "observation" ? "A short, specific account is enough. Evidence and effects can be added later." : "Fields marked * are required. All changes retain a revision history.";
  editor.innerHTML = `<form id="record-form"><div class="dialog-head"><h2 id="editor-title">${original ? "Edit" : "Add"} ${esc(names[kind].toLowerCase())}</h2><button type="button" class="quiet" data-close aria-label="Close form">✕</button></div><div class="dialog-body"><p class="subtle">${hint}</p><div id="form-error" role="alert"></div>${markup}<label class="checkbox"><input type="checkbox" name="synthetic" ${values.synthetic ? "checked" : ""}> This is a fictional / test contribution</label><p class="subtle"><small>Attribution: ${esc(participant)} · Unverified local participant</small></p></div><div class="dialog-foot"><button type="button" data-close>Cancel</button><button class="primary" type="submit">Save ${esc(names[kind].toLowerCase())}</button></div></form>`;
  editor.showModal();
  document.querySelector("#record-form").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('[type="submit"]');
    const errorBox = form.querySelector("#form-error");
    submit.disabled = true;
    errorBox.innerHTML = "";
    try {
      const data = { ...original?.data };
      for (const field of fields) {
        if (field.type === "file") continue;
        const element = form.elements.namedItem(field.key);
        data[field.key] = field.multiple ? [...element.selectedOptions].map(o => o.value) : field.type === "number" ? Number(element.value) : element.value.trim();
      }
      data.synthetic = form.elements.synthetic.checked;
      const upload = form.elements.upload?.files[0];
      if (form.elements.remove_attachment?.checked || upload) {
        delete data.file_id;
        for (const key of Object.keys(data)) if (key.startsWith("attachment_")) delete data[key];
      }
      if (upload) {
        if (upload.size > 5 * 1024 * 1024) throw new Error("Files must be no larger than 5 MB.");
        const encoded = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result).split(",")[1]);
          reader.onerror = () => reject(new Error("The file could not be read."));
          reader.readAsDataURL(upload);
        });
        data.file_id = (await api("/api/files", { method: "POST", body: { name: upload.name, content: encoded } })).id;
      }
      const saved = await api(original ? `/api/records/${encodeURIComponent(id)}` : "/api/records", { method: original ? "PATCH" : "POST", body: { kind, audit_id: ["tool", "audit"].includes(kind) ? null : auditId, data, revision: original?.revision } });
      editor.close();
      if (kind === "audit") auditId = saved.id;
      if (kind === "audit") location.hash = "overview";
      await refresh();
      if (kind === "tool") return openEditor("audit", null, { tool_id: saved.id, status: "Active", title: saved.data.title + " evaluation" });
      location.hash = kind === "audit" ? "overview" : `record/${saved.id}`;
      toast(state.wikibase?.enabled ? "Saved locally; Wikibase sync status is shown in Pilot settings." : "Contribution saved locally. Its history is retained.");
    } catch (error) { errorBox.innerHTML = `<div class="error">${esc(error.message)}</div>`; errorBox.scrollIntoView({ block: "nearest" }); }
    finally { submit.disabled = false; }
  });
}

function openIdentity() {
  if (preview) { toast("This demo does not require sign-in."); return; }
  identity.innerHTML = `<form id="identity-form"><div class="dialog-head"><h2 id="identity-title">Choose a local participant</h2><button type="button" class="quiet" data-close aria-label="Close">✕</button></div><div class="dialog-body"><p>Use a display name to distinguish contributions during the pilot. This does not sign you in to Wikimedia or verify your identity.</p><div class="field"><label for="participant-name">Local display name</label><input id="participant-name" name="name" value="${esc(participant || "Admin1")}" maxlength="80" required autocomplete="off"></div><div id="identity-error" role="alert"></div><p class="notice">All participants on this computer can edit and moderate. Use this pilot with trusted people and non-sensitive examples.</p></div><div class="dialog-foot"><button type="button" data-close>Cancel</button><button class="primary">Use this local name</button></div></form>`;
  identity.showModal();
  document.querySelector("#identity-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const result = await api("/api/session", { method: "POST", body: { name: event.currentTarget.elements.name.value } });
      participant = result.name;
      identity.close();
      render();
      toast(`Contributing locally as ${participant}`);
    } catch (error) { document.querySelector("#identity-error").textContent = error.message; }
  });
}

async function connectWikibase() {
  if (!(await ensureParticipant())) return;
  editor.innerHTML = `<form id="wikibase-connect-form" autocomplete="off"><div class="dialog-head"><h2 id="editor-title">Connect your sandbox</h2><button type="button" class="quiet" data-close aria-label="Close">✕</button></div><div class="dialog-body"><p>Sign the local server in to <strong>phawm-sandbox.wikibase.cloud</strong> using a generated bot password. Connecting checks access; it does not publish records.</p><div class="field"><label for="bot-username">Generated bot username</label><input id="bot-username" name="username" value="Admin1@CommunityWorkbench" required autocomplete="off"><small>Use the exact generated username from your sandbox, including the @ app name.</small></div><div class="field"><label for="bot-password">Generated bot password</label><input id="bot-password" name="password" type="password" required autocomplete="off"><small>Use the revocable app credential, not your main Admin1 password. It is sent only to the local server and this sandbox over HTTPS.</small></div><label class="checkbox"><input type="checkbox" name="remember" ${state.wikibase?.keychain_available ? "checked" : "disabled"}> Keep me connected on this Mac</label><p class="subtle">${state.wikibase?.keychain_available ? "Saves this bot credential in macOS Keychain and reconnects after a server restart. Use this on a trusted Mac; anyone using this local workbench can act through the connected sandbox account. Sign out and forget removes it." : "macOS Keychain is unavailable. Login will last for this server session only."}</p><div class="notice">Passwords are never saved in project files, SQLite, browser storage or exports. Connecting or restoring a login does not publish records. Local participant names remain unverified.</div><div id="connection-error" role="alert"></div></div><div class="dialog-foot"><button type="button" data-close>Cancel</button><button type="submit" class="primary">Connect and check access</button></div></form>`;
  editor.showModal();
  document.querySelector("#wikibase-connect-form").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    const credentials = { username: form.elements.username.value.trim(), password: form.elements.password.value, remember: form.elements.remember.checked };
    form.elements.password.value = "";
    try {
      const connection = await api("/api/wikibase/connect", { method: "POST", body: credentials });
      editor.close();
      await refresh();
      toast(connection.credential_error || (connection.remembered ? "Connected. Login saved in macOS Keychain." : "Sandbox account verified for this session."));
    } catch (error) { document.querySelector("#connection-error").innerHTML = `<p class="error">${esc(error.message)}</p>`; }
    finally { credentials.password = ""; button.disabled = false; }
  });
}

async function publishingPlan() {
  const plan = await api("/api/wikibase/plan");
  const filesBlocked = plan.uploads_enabled === false || uploadsDisabled();
  const notice = filesBlocked ? "Contribution text and imported history are public when published. File uploads are disabled on this sandbox, so attachments need a separate shared host. Local moderation flags and generated reports remain local." : plan.notice;
  editor.innerHTML = `<div class="dialog-head"><h2 id="editor-title">Publish to the Wikibase sandbox</h2><button class="quiet" data-close aria-label="Close">✕</button></div><div class="dialog-body"><p><strong>Destination:</strong> <a href="${esc(plan.origin)}/wiki/Main_Page" target="_blank" rel="noopener noreferrer">${esc(plan.origin)}</a></p><p>${plan.properties.length} schema Properties and ${plan.types.length} record types will be created or reused. ${plan.records.length} contribution Items and their versioned text/history pages will be published.</p><p class="notice">${esc(notice)}</p>${filesBlocked && plan.historical_attachments ? '<p class="error">This sandbox disables file uploads. A separate shared file host is needed before these attachments can be published. Bot permission changes cannot enable site-level uploads.</p>' : ""}${plan.historical_attachments ? `<p>${plan.historical_attachments} unique PNG/JPG/PDF attachments from current and earlier revisions ${filesBlocked ? "are awaiting a shared file host" : "will be uploaded or verified"}.</p>` : ""}${plan.unsupported_attachments ? '<p class="error">TXT/CSV/JSON attachments cannot be uploaded to this sandbox. Paste their contents as evidence text or use a public URL, then remove the current attachment link.</p>' : ""}<details><summary>Contributions to publish</summary><ul>${plan.records.map(r => `<li>${esc(names[r.kind])}: ${esc(r.title)}${r.synthetic ? " (fictional)" : ""}</li>`).join("")}</ul></details><details><summary>Property definitions</summary><ul>${plan.properties.map(p => `<li>${esc(p.label)} · ${esc(p.datatype)}</li>`).join("")}</ul></details><p class="subtle">After the initial publish, subsequent contribution saves sync automatically while connected. Failures leave local changes pending. Pause automatic sync from Pilot settings at any time.</p><div id="publish-error" role="alert"></div></div><div class="dialog-foot"><button data-close>Close</button><button class="primary" id="publish-now" ${!state.wikibase?.connected || plan.unsupported_attachments || (plan.historical_attachments && filesBlocked) || state.wikibase?.running ? "disabled" : ""}>Publish and enable sync</button></div>`;
  editor.showModal();
  document.querySelector("#publish-now").addEventListener("click", async event => {
    event.currentTarget.disabled = true;
    try {
      await api("/api/wikibase/push", { method: "POST", body: {} });
      editor.close();
      await refresh();
      toast("Publishing started. Progress is shown in Pilot settings.");
    } catch (error) { document.querySelector("#publish-error").innerHTML = `<p class="error">${esc(error.message)}</p>`; event.currentTarget.disabled = false; }
  });
}

async function showHistory(id) {
  const result = await api(`/api/records/${encodeURIComponent(id)}`);
  editor.innerHTML = `<div class="dialog-head"><h2 id="editor-title">Revision history</h2><button class="quiet" data-close aria-label="Close history">✕</button></div><div class="dialog-body"><h3 dir="auto">${esc(result.record.data.title)}</h3><p class="subtle">Unverified local participant labels. Each version retains its complete content and links.</p>${result.history.map(h => `<article class="history-version"><div>${badge(`Revision ${h.snapshot.revision}`)} <strong>${esc(h.actor)}</strong></div><p>${esc(h.action)} · ${dateTime(h.at)}</p><p dir="auto">${esc(h.snapshot.data.description || h.snapshot.data.content || "")}</p><details><summary>Inspect complete revision</summary><pre>${esc(JSON.stringify(h.snapshot, null, 2))}</pre></details></article>`).join("")}</div><div class="dialog-foot"><button data-close>Close history</button></div>`;
  editor.showModal();
}

async function moderate(id, restore = false) {
  if (!(await ensureParticipant())) return;
  const r = get(id);
  editor.innerHTML = `<form id="moderation-form"><div class="dialog-head"><h2 id="editor-title">${restore ? "Restore" : "Hide"} contribution</h2><button type="button" class="quiet" data-close aria-label="Close">✕</button></div><div class="dialog-body"><h3>${esc(r.data.title)}</h3><p>${restore ? "This record will be visible in normal evaluation views again." : "The record will be hidden from normal views. Revision history, files, exports and existing reports retain its content."}</p><div class="field"><label for="moderation-reason">Explanation *</label><textarea id="moderation-reason" name="reason" required></textarea></div><div id="moderation-error" role="alert"></div></div><div class="dialog-foot"><button type="button" data-close>Cancel</button><button class="${restore ? "primary" : "danger"}">${restore ? "Restore visibility" : "Hide contribution"}</button></div></form>`;
  editor.showModal();
  document.querySelector("#moderation-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      await api("/api/moderate", { method: "POST", body: { id, revision: r.revision, state: restore ? "visible" : "hidden", reason: event.currentTarget.elements.reason.value } });
      editor.close();
      await refresh();
      toast(restore ? "Visibility restored" : "Content hidden; its history is retained");
    } catch (error) { document.querySelector("#moderation-error").textContent = error.message; }
  });
}

document.addEventListener("click", async event => {
  const button = event.target.closest("button");
  if (!button) return;
  try {
    if (button.hasAttribute("data-close")) { button.closest("dialog").close(); return; }
    if (button.hasAttribute("data-identity")) { openIdentity(); return; }
    if (button.hasAttribute("data-wb-connect")) { await connectWikibase(); return; }
    if (button.hasAttribute("data-wb-plan")) { await publishingPlan(); return; }
    const wbOperation = ["check", "disconnect", "pause", "pull"].find(key => button.hasAttribute(`data-wb-${key}`));
    if (wbOperation) {
      if (!(await ensureParticipant())) return;
      button.disabled = true;
      await api(`/api/wikibase/${wbOperation}`, { method: "POST", body: {} });
      await refresh();
      toast(wbOperation === "check" ? "Wikibase API is reachable" : state.wikibase.progress);
      return;
    }
    if (button.dataset.new) await openEditor(button.dataset.new, null, JSON.parse(button.dataset.defaults || "{}"));
    if (button.dataset.edit) { const r = get(button.dataset.edit); await openEditor(r.kind, r.id); }
    if (button.dataset.history) await showHistory(button.dataset.history);
    if (button.dataset.flag) await openEditor("flag", null, { target_id: button.dataset.flag, status: "Open", title: "Content report" });
    if (button.dataset.restore) await moderate(button.dataset.restore, true);
    if (button.hasAttribute("data-review-selected")) {
      const id = document.querySelector("#moderation-target").value;
      if (id) await moderate(id); else toast("Choose a contribution to review first.");
    }
    if (button.hasAttribute("data-create-report") && await ensureParticipant()) {
      button.disabled = true;
      await api("/api/reports", { method: "POST", body: { audit_id: auditId } });
      await refresh();
      toast("Dated snapshot created. The evaluation stays open.");
    }
  } catch (error) { toast(error.message); button.disabled = false; }
});

document.addEventListener("input", event => {
  if (event.target.id === "record-search") {
    search = event.target.value;
    document.querySelector("#results").innerHTML = listResults(route());
  }
});
document.addEventListener("change", event => {
  if (event.target.id === "audit-switch") {
    auditId = event.target.value;
    localStorage.setItem(auditStorageKey, auditId);
    if (route().startsWith("record/")) { location.hash = "overview"; return; }
    search = "";
    statusFilter = "all";
    render();
  }
  if (event.target.id === "status-filter") {
    statusFilter = event.target.value;
    document.querySelector("#results").innerHTML = listResults(route());
  }
});
window.addEventListener("hashchange", () => {
  search = "";
  statusFilter = "all";
  render();
  document.querySelector("#main").focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
window.addEventListener("focus", () => { if (!editor.open && !identity.open) refresh().catch(error => toast(error.message)); });

async function init() {
  try {
    participant = (await api("/api/session")).name;
    await refresh();
  } catch (error) { app.innerHTML = `<main class="main"><h1>The workbench could not open</h1><p class="error">${esc(error.message)}</p><p>${preview ? "Reload this page to try the demo again." : "Check that the local server is running, then reload this page."}</p></main>`; }
}
init();
