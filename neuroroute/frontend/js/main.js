// Entry point: page switching, header (models in use, user, admin token, theme) and the
// "How it works" page.
import { api } from "./api.js";
import { el } from "./format.js";
import { initChat } from "./chat.js";
import { initDashboard, loadDashboard } from "./dashboard.js";
import { initEval, loadEval } from "./eval.js";
import { initKnowledge, loadKnowledge } from "./knowledge.js";
import { initTheme } from "./theme.js";

const $ = (id) => document.getElementById(id);

const PAGES = {
  chat: ["Chat", "Answers from NeuroRoute's documents and your own account"],
  dashboard: ["Dashboard", "Cost, cache hits, escalations and latency from the request log"],
  eval: ["Evaluation", "Score the pipeline against a golden set of questions"],
  docs: ["Knowledge", "Add documents the assistant can search"],
  how: ["How it works", "The steps every question goes through"],
};

const FLOW = [
  [["Input guardrail", "Rate limit, prompt-injection, secrets and unsafe-topic checks. Greetings are answered for free."],
   ["Load memory", "The last turns of this chat session (per user and session id, never shared)."]],
  [["Follow-up rewrite", "“and for members?” becomes a standalone question using the history (rules, or the small router model)."]],
  [["JEV routing", "Personal, public or mixed; complexity, risk and category. A small model is used only when the rules are unsure."],
   ["Embed + semantic cache", "Redis vector search (KNN). Similarity ≥ 0.92 answers directly, 0.80 to 0.92 becomes a hint. Public questions only."]],
  [["Context", "SQL templates for your records. Qdrant top 20, then the reranker keeps the top 5 for the knowledge base. Mixed questions run SQL and retrieval together."]],
  [["Tier selection", "M1, M2 or M3 by complexity, category and risk. The daily budget can cap the highest tier."]],
  [["Model call", "A static, cached system prompt first; history, context and question after it."]],
  [["Confidence", "Retrieval strength, groundedness and question coverage, plus a verifier for risky questions. Below 0.70 the question escalates, at most twice."],
   ["Output guardrail", "Grounded in the context, no leaked emails or phone numbers, no unsafe content. Runs alongside the verifier."]],
  [["Cache write, memory, log", "Public, confident answers are cached; the turn is saved to memory; one request_logs row keeps the full step trace."]],
];

function renderFlow() {
  $("flow").replaceChildren(...FLOW.map((row, i) => el("li", {},
    el("span", { class: "num", text: String(i + 1) }),
    el("div", { class: "row" }, row.flatMap(([title, text], j) => [
      j ? el("span", { class: "par", text: "in parallel" }) : null,
      el("div", { class: "box glass" }, el("b", { text: title }), el("p", { text })),
    ])))));
}

const loaders = { dashboard: loadDashboard, eval: loadEval, docs: loadKnowledge };
let currentTab = "chat";

function showTab(name) {
  if (!PAGES[name]) return;
  currentTab = name;
  document.body.dataset.tab = name; // the phone header shows only the control this page uses
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === name;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  });
  document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("active", p.id === `pane-${name}`));
  const [title, sub] = PAGES[name];
  $("page-title").textContent = title;
  $("page-sub").textContent = sub;
  document.title = `NeuroRoute: ${title}`;
  try { sessionStorage.setItem("nr-tab", name); } catch (_) { /* ignore */ }
  if (loaders[name]) loaders[name]();
}

function initTabs() {
  const tabs = [...document.querySelectorAll(".tab")];
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => showTab(t.dataset.tab));
    // Arrow keys move between pages, as in any tab list.
    t.addEventListener("keydown", (e) => {
      const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const next = tabs[(i + step + tabs.length) % tabs.length];
      next.focus();
      showTab(next.dataset.tab);
    });
  });
}

async function loadConfig() {
  try {
    const c = await api.get("/config");
    const comp = c.components;
    const line = $("mode-line");
    line.title = `Reranker: ${c.retrieval.reranker}. Cache: ${comp.cache}.`;
    line.replaceChildren(
      el("span", { class: `chip mode${comp.mode === "offline" ? " offline" : ""}`, text: comp.mode === "offline" ? "Offline demo" : "Live models" }),
      ...Object.entries(c.tiers).map(([t, m]) => el("span", { class: "chip", title: m.model_id, text: `${t} ${m.name}` })));
  } catch (_) { /* the header just shows no model chips */ }
}

// Ask the server whether the saved admin token works and say so next to the box.
async function checkAdminToken() {
  const status = $("admin-status");
  const hasToken = Boolean(sessionStorage.getItem("nr-admin-token"));
  status.className = "";
  status.textContent = "Checking…";
  status.title = "";
  try {
    await api.get("/stats"); // any admin-only read
    status.className = "ok";
    status.textContent = hasToken ? "✓ Accepted" : "✓ Not needed";
    status.title = hasToken ? "Dashboard, Evaluation and Knowledge are unlocked." : "This server has no admin token (offline demo).";
  } catch (err) {
    status.className = "bad";
    if (err.status !== 403) {
      status.textContent = "✗ Server error";
      status.title = err.message;
    } else if (/set NEUROROUTE_ADMIN_TOKEN/.test(err.message)) {
      status.textContent = "✗ Not set on server";
      status.title = "Add NEUROROUTE_ADMIN_TOKEN=... to .env and restart the server.";
    } else {
      status.textContent = hasToken ? "✗ Wrong token" : "✗ Token required";
      status.title = "Use the value of NEUROROUTE_ADMIN_TOKEN from .env.";
    }
  }
}

function initAdminToken() {
  const token = $("admin-token");
  token.value = sessionStorage.getItem("nr-admin-token") || "";
  // Save (or Enter) stores the token for this browser tab, checks it, and reloads an open admin
  // page so a "needs the admin token" message clears at once.
  $("admin-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const value = token.value.trim();
    if (value) sessionStorage.setItem("nr-admin-token", value);
    else sessionStorage.removeItem("nr-admin-token");
    await checkAdminToken();
    if (loaders[currentTab]) loaders[currentTab]();
  });
  if (token.value) checkAdminToken();
}

function init() {
  initTheme();
  initAdminToken();
  initTabs();
  initChat();
  initDashboard();
  initEval();
  initKnowledge();
  renderFlow();
  loadConfig();
  let saved = null;
  try { saved = sessionStorage.getItem("nr-tab"); } catch (_) { /* ignore */ }
  showTab(PAGES[saved] ? saved : "chat");
}

init();
