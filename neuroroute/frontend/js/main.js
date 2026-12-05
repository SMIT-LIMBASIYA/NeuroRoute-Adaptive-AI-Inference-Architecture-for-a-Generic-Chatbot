// Entry point: tabs, header info, and the "How it works" flow.
import { api } from "./api.js";
import { el } from "./format.js";
import { initChat } from "./chat.js";
import { initDashboard, loadDashboard } from "./dashboard.js";
import { initEval, loadEval } from "./eval.js";

const $ = (id) => document.getElementById(id);

const FLOW = [
  [["Input guardrail", "Rate limit, prompt-injection, secrets and unsafe-topic checks; greetings answered for free."],
   ["Load memory", "Last turns of this chat session (per user + session id, never shared)."]],
  [["Follow-up rewrite", "“and for members?” becomes a standalone question using the history (rules, or the small router model)."]],
  [["JEV routing", "Personal / public / mixed, complexity, risk and category. A small model only when the rules are unsure."],
   ["Embed + semantic cache", "Redis vector search (KNN). ≥ 0.92 answers directly, 0.80–0.92 becomes a hint. Used only for public questions."]],
  [["Context", "SQL templates for your records · Qdrant top-20 → reranker → top-5 for the knowledge base · agentic = SQL ∥ retrieval for mixed questions."]],
  [["Tier selection", "M1 / M2 / M3 by complexity, category and risk; the daily budget can cap the highest tier."]],
  [["Model call", "Static, cached system prompt first; history, context and question after it."]],
  [["Confidence", "Retrieval strength, groundedness and question coverage (+ verifier for risky questions). Below 0.70 → escalate, max 2×."],
   ["Output guardrail", "Grounded in context, no leaked emails/phones, no unsafe content. Runs alongside the verifier."]],
  [["Cache write · memory · log", "Public, confident answers are cached; the turn is saved to memory; one request_logs row with the full step trace."]],
];

function renderFlow() {
  $("flow").replaceChildren(...FLOW.map((row, i) => el("li", {},
    el("span", { class: "num", text: String(i + 1) }),
    el("div", { class: "row" }, row.flatMap(([title, text], j) => [
      j ? el("span", { class: "par", text: "∥" }) : null,
      el("div", { class: "box" }, el("b", { text: title }), el("p", { text })),
    ])))));
}

const loaders = { dashboard: loadDashboard, eval: loadEval };

function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("active", p.id === `pane-${name}`));
  if (loaders[name]) loaders[name]();
}

async function loadConfig() {
  try {
    const c = await api.get("/config");
    const comp = c.components;
    const tiers = Object.entries(c.tiers).map(([t, m]) => `${t} ${m.name}`).join(" · ");
    $("mode-line").textContent = `${comp.mode} · ${tiers} · reranker ${c.retrieval.reranker} · cache ${comp.cache}`;
  } catch (_) { /* header stays generic */ }
}

function init() {
  const token = $("admin-token");
  token.value = sessionStorage.getItem("nr-admin-token") || "";
  token.addEventListener("change", () => sessionStorage.setItem("nr-admin-token", token.value.trim()));
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  initChat();
  initDashboard();
  initEval();
  renderFlow();
  loadConfig();
}

init();
