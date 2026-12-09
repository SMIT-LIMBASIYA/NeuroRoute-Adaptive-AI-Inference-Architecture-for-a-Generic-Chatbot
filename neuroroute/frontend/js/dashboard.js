// Dashboard tab: aggregates from request_logs (cost/day, request mix, escalation, cache hits,
// reasoning tokens per call, time per step) and the daily budget.
import { api } from "./api.js";
import { el, fmt, errorBox, emptyBox, skeleton, adminError } from "./format.js";
import { columnChart, hbarChart, lineChart, segmentedBar, meter, SERIES } from "./charts.js";

const $ = (id) => document.getElementById(id);

export function tile(label, value, note) {
  return el("div", { class: "tile" }, el("span", { class: "label", text: label }), el("span", { class: "value", text: value }),
    note ? el("span", { class: "delta", text: note }) : null);
}

function card(title, sub, ...content) {
  return el("div", { class: "card" }, el("h3", { text: title }), sub ? el("div", { class: "sub", text: sub }) : null, ...content);
}

function budgetCard(b) {
  if (!b || !b.limit_usd) {
    return card("Daily budget", "No cap set. Set NEUROROUTE_DAILY_BUDGET_USD to favour cheaper tiers past a spend limit.");
  }
  const level = b.level === "hard" ? "critical" : b.level === "soft" ? "warning" : "";
  const label = { normal: "Normal: all tiers allowed", soft: `Soft limit: highest tier capped at ${b.tier_ceiling}`, hard: `Over budget: capped at ${b.tier_ceiling} (risky questions keep M2)` }[b.level] || b.level;
  return card("Daily budget", `UTC day ${b.day}. Past ${fmt.pct(b.soft_ratio)} of the cap the top tier drops to M2; past 100% to M1.`,
    meter(`${fmt.usd(b.spent_usd)} of ${fmt.usd(b.limit_usd)}`, b.used_ratio, { format: (v) => fmt.pct(v), level }),
    el("div", { class: "small", text: label }));
}

function perDayTable(rows) {
  return el("div", { class: "table-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ...["Day", "Requests", "Cost", "Cache hit rate", "Escalation rate", "Avg latency"].map((h, i) =>
      el("th", { class: i ? "num" : "", text: h })))),
    el("tbody", {}, rows.map((d) => el("tr", {},
      el("td", { text: d.day }), el("td", { class: "num", text: fmt.int(d.requests) }), el("td", { class: "num", text: fmt.usd(d.cost_usd) }),
      el("td", { class: "num", text: fmt.pct(d.cache_hit_rate, 1) }), el("td", { class: "num", text: fmt.pct(d.escalation_rate, 1) }),
      el("td", { class: "num", text: fmt.ms(d.avg_latency_ms) }))))));
}

export async function loadDashboard() {
  const body = $("dash-body");
  const days = $("dash-days").value;
  $("dash-note").textContent = "Loading…";
  if (!body.querySelector(".tiles")) body.replaceChildren(skeleton());
  let d;
  try {
    d = await api.get(`/dashboard?days=${days}`);
  } catch (err) {
    $("dash-note").textContent = "";
    body.replaceChildren(errorBox(adminError(err)));
    return;
  }
  const where = d.storage === "postgres" ? "All users, saved in PostgreSQL" : "All users, kept in server memory until restart";
  $("dash-note").textContent = `Updated ${new Date().toLocaleTimeString()}. ${where}`;
  const t = d.totals;
  if (!t.requests) {
    body.replaceChildren(budgetCard(d.budget),
      emptyBox("No requests in this range yet", "Ask something in the Chat tab, then refresh.", "messageSquare"));
    return;
  }
  const mix = d.tier_mix;
  const dayLabels = d.per_day.map((x) => x.day.slice(5));
  body.replaceChildren(
    el("div", { class: "tiles" },
      tile("Requests", fmt.compact(t.requests)),
      tile("Total cost", fmt.usd(t.cost_usd)),
      tile("Cost per 1K requests", fmt.usd(t.cost_per_1k_requests_usd)),
      tile("Cache hit rate", fmt.pct(t.cache_hit_rate, 1)),
      tile("Escalation rate", fmt.pct(t.escalation_rate, 1), "of requests answered by a model"),
      tile("p95 latency", fmt.ms(t.p95_latency_ms), `p50 ${fmt.ms(t.p50_latency_ms)}`),
      tile("Reasoning tokens / call", fmt.num(t.reasoning_tokens_per_call, 1), `output ${fmt.num(t.output_tokens_per_call, 1)} / call`),
      tile("Model calls / request", fmt.num(t.llm_calls_per_request, 2), `feedback: ${t.feedback_up} helpful, ${t.feedback_down} not helpful`)),
    budgetCard(d.budget),
    el("div", { class: "grid-2" },
      card("Cost per day", "LLM + guardrail-decision spend, USD",
        columnChart(d.per_day.map((x) => ({ label: x.day.slice(5), value: x.cost_usd })), { format: fmt.usd, title: "Cost per day" })),
      card("How requests were answered", "Final answer source (tier mix)",
        segmentedBar([
          { label: "Cache", value: mix.cache, color: SERIES[0] },
          { label: "SQL template", value: mix.sql_template, color: SERIES[1] },
          { label: "M1", value: mix.M1, color: SERIES[2] },
          { label: "M2", value: mix.M2, color: SERIES[3] },
          { label: "M3", value: mix.M3, color: SERIES[4] },
          { label: "Blocked", value: mix.blocked, color: "var(--skip)" },
        ], { format: fmt.int }))),
    el("div", { class: "grid-2" },
      card("Cache hits and escalations per day", "Share of requests",
        lineChart(dayLabels, [
          { name: "Cache hit rate", values: d.per_day.map((x) => x.cache_hit_rate), color: SERIES[0] },
          { name: "Escalation rate", values: d.per_day.map((x) => x.escalation_rate), color: SERIES[1] },
        ], { format: (v) => fmt.pct(v), max: 1, title: "Cache hit and escalation rate" })),
      card("Average time per step", "From each request's trace",
        hbarChart(d.step_avg_ms.slice(0, 14).map((x) => ({ label: x.step, value: x.avg_ms, note: `${x.count} runs` })), { format: fmt.ms, title: "Average time per step" }))),
    card("Per day", null, perDayTable(d.per_day)));
}

export function initDashboard() {
  $("dash-refresh").addEventListener("click", loadDashboard);
  $("dash-days").addEventListener("change", loadDashboard);
}
