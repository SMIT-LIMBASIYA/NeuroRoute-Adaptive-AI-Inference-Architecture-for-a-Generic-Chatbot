// Evaluation tab: start a golden-set run, follow its progress, and show the report:
// correctness, retrieval before/after reranking, RAG triad, latency, cost, baselines, per question.
import { api } from "./api.js";
import { el, fmt, statusDot, errorBox, emptyBox, skeleton, adminError } from "./format.js";
import { groupedColumns, hbarChart, meter, SERIES } from "./charts.js";
import { renderChecks, renderTimeline } from "./trace.js";
import { tile } from "./dashboard.js";

const $ = (id) => document.getElementById(id);
let polling = null;

function card(title, sub, ...content) {
  return el("div", { class: "card" }, el("h3", { text: title }), sub ? el("div", { class: "sub", text: sub }) : null, ...content);
}

function table(headers, rows) {
  return el("div", { class: "table-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, headers.map((h, i) => el("th", { class: i ? "num" : "", text: h })))),
    el("tbody", {}, rows)));
}

function systemsTable(summary, k) {
  const rows = [["NeuroRoute", summary.neuroroute], ...Object.entries(summary.baselines)];
  return table(["System", "Correct", "Pass", `Recall@${k}`, "Groundedness", "p50", "p95", "Cost / 1K req"],
    rows.map(([name, a]) => {
      const ret = a.retrieval.reranked && a.retrieval.reranked.n ? a.retrieval.reranked : a.retrieval.vector;
      return el("tr", {},
        el("td", { text: name }), el("td", { class: "num", text: fmt.pct(a.correctness, 1) }), el("td", { class: "num", text: fmt.pct(a.pass_rate, 0) }),
        el("td", { class: "num", text: fmt.num(ret && ret[`recall@${k}`]) }), el("td", { class: "num", text: fmt.num(a.rag_triad.groundedness) }),
        el("td", { class: "num", text: fmt.ms(a.latency.p50_ms) }), el("td", { class: "num", text: fmt.ms(a.latency.p95_ms) }),
        el("td", { class: "num", text: fmt.usd(a.cost.per_1k_usd) }));
    }));
}

function byTypeTable(byType) {
  return table(["Type", "Questions", "Correct", "Route OK", "Avg latency", "Avg cost"],
    Object.entries(byType).map(([t, g]) => el("tr", {},
      el("td", { text: t }), el("td", { class: "num", text: String(g.n) }), el("td", { class: "num", text: fmt.pct(g.correctness, 0) }),
      el("td", { class: "num", text: fmt.pct(g.route_accuracy, 0) }), el("td", { class: "num", text: fmt.ms(g.avg_latency_ms) }),
      el("td", { class: "num", text: fmt.usd(g.avg_cost_usd) }))));
}

function itemDetail(item, k) {
  const ret = item.retrieval || {};
  const metric = (stage) => ret[stage] ? `recall ${fmt.num(ret[stage][`recall@${k}`])} · precision ${fmt.num(ret[stage][`precision@${k}`])} · MRR ${fmt.num(ret[stage].mrr)}` : "-";
  const triad = item.triad.judge || item.triad.heuristic;
  const baselines = Object.entries(item.baselines || {}).map(([name, b]) =>
    el("div", { class: "small" }, el("b", { text: `${name}: ` }), `${fmt.pct(b.correctness, 0)} correct · ${fmt.ms(b.latency_ms)} · ${fmt.usd(b.cost_usd)} — `, el("span", { class: "muted", text: b.answer })));
  return el("div", { class: "steps-body" },
    item.history && item.history.length ? el("div", { class: "small muted", text: `Earlier in the chat: ${item.history.join(" / ")}` }) : null,
    item.standalone ? el("div", { class: "understood" }, "Understood as: ", el("b", { text: item.standalone })) : null,
    el("div", { class: "small" }, el("b", { text: "Answer: " }), item.answer),
    el("div", { class: "small muted" }, el("b", { text: "Reference: " }), item.reference_answer),
    ret.vector ? el("div", { class: "small" }, `Retrieval vector-only: ${metric("vector")}  |  reranked: ${metric("reranked")}`) : null,
    triad ? el("div", { class: "small" }, `RAG triad (${item.triad.judge ? "judge" : "heuristic"}): context relevance ${fmt.num(triad.context_relevance)} · groundedness ${fmt.num(triad.groundedness)} · answer relevance ${fmt.num(triad.answer_relevance)}${item.triad.judge && item.triad.judge.note ? ` · “${item.triad.judge.note}”` : ""}`) : null,
    renderChecks(item),
    renderTimeline(item.trace),
    baselines.length ? el("div", { class: "section-label", text: "Baselines (same question, no memory/routing)" }) : null,
    ...baselines);
}

function itemsTable(items, k) {
  const tbody = el("tbody");
  for (const item of items) {
    const row = el("tr", { class: "clickable", title: "Show answer, checks and step timeline" },
      el("td", {}, el("code", { text: item.id })), el("td", { text: item.type }),
      el("td", {}, statusDot(item.route_ok ? "ok" : "fail"), ` ${item.route}${item.tier_path.length ? " · " + item.tier_path.join("→") : ""}`),
      el("td", { class: "num" }, statusDot(item.pass ? "ok" : item.correctness > 0 ? "warn" : "fail"), ` ${fmt.pct(item.correctness, 0)}`),
      el("td", { class: "num", text: fmt.ms(item.latency_ms) }), el("td", { class: "num", text: fmt.usd(item.cost_usd) }),
      el("td", { class: "small", text: item.question }));
    let detail = null;
    row.addEventListener("click", () => {
      if (detail) { detail.remove(); detail = null; row.classList.remove("expanded"); return; }
      detail = el("tr", { class: "expanded" }, el("td", { colspan: "7" }, itemDetail(item, k)));
      row.after(detail); row.classList.add("expanded");
    });
    tbody.appendChild(row);
  }
  return el("div", { class: "table-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ["ID", "Type", "Route", "Correct", "Latency", "Cost", "Question"].map((h, i) =>
      el("th", { class: i >= 3 && i <= 5 ? "num" : "", text: h })))), tbody));
}

function renderReport(r) {
  const nr = r.summary.neuroroute;
  const k = r.k;
  const ret = nr.retrieval;
  const triad = nr.rag_triad;
  const cfg = r.config;
  const metricNames = [`recall@${k}`, `precision@${k}`, "mrr", `hit@${k}`];
  $("eval-body").replaceChildren(
    el("div", { class: "small muted", text: `Run ${r.run_id} · ${fmt.date(r.created_at)} · ${r.items_count} questions · models: ${cfg.llm} (${Object.values(cfg.models).join(", ")}) · KB: ${cfg.kb} · reranker: ${cfg.reranker} (${cfg.candidates} candidates → top ${k}) · judge: ${cfg.judge || "heuristic"} · ${r.duration_s}s` }),
    el("div", { class: "tiles" },
      tile("Correctness", fmt.pct(nr.correctness, 1), nr.judge_correctness !== undefined ? `judge: ${fmt.pct(nr.judge_correctness, 1)}` : "required facts present"),
      tile("Pass rate", fmt.pct(nr.pass_rate, 1), "all facts present"),
      tile("Route accuracy", fmt.pct(nr.route_accuracy, 1)),
      tile(`Recall@${k} (reranked)`, fmt.num(ret.reranked[`recall@${k}`]), `vector only ${fmt.num(ret.vector[`recall@${k}`])}`),
      tile(`Precision@${k}`, fmt.num(ret.reranked[`precision@${k}`]), `vector only ${fmt.num(ret.vector[`precision@${k}`])}`),
      tile("MRR", fmt.num(ret.reranked.mrr), `vector only ${fmt.num(ret.vector.mrr)}`),
      tile("p95 latency", fmt.ms(nr.latency.p95_ms), `p50 ${fmt.ms(nr.latency.p50_ms)}`),
      tile("Cost per 1K requests", fmt.usd(nr.cost.per_1k_usd), `${fmt.num(nr.llm_calls_per_request)} model calls / request`)),
    el("div", { class: "grid-2" },
      card("RAG triad", `${triad.source === "judge" ? "LLM judge" : "Word-overlap estimate (set a judge model for real scores)"} · ${triad.n} knowledge-base answers`,
        meter("Context relevance", triad.context_relevance, { format: (v) => fmt.num(v) }),
        meter("Groundedness", triad.groundedness, { format: (v) => fmt.num(v) }),
        meter("Answer relevance", triad.answer_relevance, { format: (v) => fmt.num(v) }),
        el("div", { class: "small muted", text: `Cache hits ${fmt.pct(nr.cache_hit_rate)} · escalations ${fmt.pct(nr.escalation_rate)} · fallbacks ${fmt.pct(nr.fallback_rate)}${r.summary.judge_cost_usd ? ` · judge cost ${fmt.usd(r.summary.judge_cost_usd)}` : ""}` })),
      card("Retrieval: vector only vs reranked", `${ret.reranked.n} questions with known relevant documents`,
        groupedColumns(metricNames, [
          { name: "Vector only", values: metricNames.map((m) => ret.vector[m]), color: SERIES[0] },
          { name: "Reranked", values: metricNames.map((m) => ret.reranked[m]), color: SERIES[1] },
        ], { format: (v) => fmt.num(v), max: 1, title: "Retrieval metrics" }))),
    card("NeuroRoute vs simple systems", "Simple system = top-K retrieval + one fixed model, no memory, routing, guardrails or SQL", systemsTable(r.summary, k)),
    el("div", { class: "grid-2" },
      card("By question type", null, byTypeTable(nr.by_type)),
      card("Average time per step", "Across all questions in this run",
        hbarChart(nr.step_avg_ms.slice(0, 14).map((x) => ({ label: x.step, value: x.avg_ms, note: `${x.count} runs` })), { format: fmt.ms }))),
    card("Questions", "Click a row for the answer, the checks and the step timeline", itemsTable(r.items, k)));
}

async function loadRuns(selectId) {
  let runs = [];
  if (!$("eval-body").querySelector(".tiles")) $("eval-body").replaceChildren(skeleton({ tiles: 8, cards: 2 }));
  try { runs = (await api.get("/eval/runs")).runs; } catch (err) {
    $("eval-body").replaceChildren(errorBox(adminError(err)));
    return;
  }
  const sel = $("eval-runs");
  sel.replaceChildren(...runs.map((r) => el("option", { value: r.run_id, text: `${fmt.date(r.created_at)} · ${r.llm} · ${r.items} q · ${fmt.pct(r.correctness, 0)} correct` })));
  if (!runs.length) {
    $("eval-body").replaceChildren(emptyBox("No evaluation runs yet", "Press Run evaluation. Mock models are free and finish in a few seconds.", "listChecks"));
    return;
  }
  sel.value = selectId || runs[0].run_id;
  await showRun(sel.value);
}

async function showRun(runId) {
  try { renderReport(await api.get(`/eval/runs/${runId}`)); } catch (err) {
    $("eval-body").replaceChildren(errorBox(adminError(err)));
  }
}

function setProgress(state) {
  const box = $("eval-progress");
  box.classList.toggle("hidden", !state.running && !state.error);
  const share = state.total ? state.done / state.total : 0;
  $("eval-progress-fill").style.width = `${share * 100}%`;
  $("eval-progress-text").textContent = state.error ? `Failed: ${state.error}` : `${state.done}/${state.total || "?"} · ${state.current || ""}`;
}

async function poll() {
  const state = await api.get("/eval/status");
  setProgress(state);
  if (state.running) return;
  clearInterval(polling); polling = null;
  $("eval-run").disabled = false;
  if (state.run_id) { $("eval-progress").classList.add("hidden"); await loadRuns(state.run_id); }
}

async function run() {
  const llm = $("eval-llm").value;
  const judge = $("eval-judge").value.trim();
  if ((llm !== "mock" || judge) && !window.confirm("This run calls real models (OpenRouter / your .env providers) and costs money. Continue?")) return;
  $("eval-run").disabled = true;
  try {
    const state = await api.post("/eval/run", {
      dataset: $("eval-dataset").value, llm, judge_model: judge || null,
      limit: Number($("eval-limit").value) || 0, baselines: $("eval-baselines").checked,
    });
    setProgress(state);
    polling = setInterval(() => poll().catch(() => {}), 700);
  } catch (err) {
    $("eval-run").disabled = false;
    setProgress({ running: false, error: err.message });
  }
}

export async function loadEval() {
  try {
    const { datasets } = await api.get("/eval/datasets");
    $("eval-dataset").replaceChildren(...datasets.map((d) => el("option", { value: d, text: d })));
  } catch (_) { /* shown by loadRuns */ }
  await loadRuns();
}

export function initEval() {
  $("eval-run").addEventListener("click", run);
  $("eval-runs").addEventListener("change", (e) => showRun(e.target.value));
}
