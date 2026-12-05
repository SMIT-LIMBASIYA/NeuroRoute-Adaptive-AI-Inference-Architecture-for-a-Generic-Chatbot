// Per-answer details: step timeline (parallel steps overlap), validation checks, model attempts,
// and the reranked chunks. Used by the chat and by the evaluation's per-question rows.
import { el, fmt, statusDot, bindTip } from "./format.js";
import { legend, SERIES } from "./charts.js";

export function detailRows(detail) {
  return Object.entries(detail || {})
    .filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
    .slice(0, 10)
    .map(([k, v]) => ({ value: typeof v === "object" ? JSON.stringify(v).slice(0, 80) : String(v), label: k }));
}

export function renderTimeline(trace) {
  const steps = trace || [];
  const total = Math.max(0.001, ...steps.map((s) => s.start_ms + s.ms));
  const grid = el("div", { class: "timeline" },
    el("span", { class: "head" }), el("span", { class: "head", text: "Step" }),
    el("span", { class: "head", text: `Timeline (0 – ${fmt.ms(total)})` }),
    el("span", { class: "head tl-num", text: "Time" }), el("span", { class: "head tl-num tl-cost", text: "Cost" }));
  for (const s of steps) {
    const isModel = s.step.startsWith("llm:");
    const bar = el("div", {
      class: `tl-bar${isModel ? " model" : ""}${s.status === "skip" ? " skipped" : ""}`,
      style: `left:${(s.start_ms / total) * 100}%;width:${Math.max(0.4, (s.ms / total) * 100)}%`,
    });
    const label = el("span", { text: s.label });
    const track = el("div", { class: "tl-track" }, bar);
    [label, track].forEach((n) => bindTip(n, s.label, () => [
      { value: fmt.ms(s.ms), label: `starts at ${fmt.ms(s.start_ms)}` }, ...detailRows(s.detail)]));
    grid.append(statusDot(s.status), label, track,
      el("span", { class: "tl-num", text: fmt.ms(s.ms) }),
      el("span", { class: `tl-num tl-cost${s.cost_usd ? "" : " dim"}`, text: s.cost_usd ? fmt.usd(s.cost_usd) : "–" }));
  }
  return el("div", {},
    grid,
    el("div", { style: "height:6px" }),
    legend([{ label: "pipeline step", color: SERIES[0] }, { label: "model call", color: SERIES[1] }, { label: "skipped", color: "var(--skip)" }]));
}

function chip(status, label, detail) {
  return el("span", { class: "check" }, statusDot(status), el("span", { text: label }), detail ? el("span", { class: "detail", text: detail }) : null);
}

export function renderChecks(resp) {
  const v = resp.validation || {};
  const chips = [];
  const ig = v.input_guardrail;
  if (ig) chips.push(chip(ig.passed ? "ok" : "blocked", "Input guardrail", ig.passed ? (ig.personal_info ? "personal info noted" : "safe") : ig.reason));
  if (resp.is_followup !== undefined) {
    chips.push(resp.is_followup ? chip("hit", "Memory", "follow-up rewritten") : chip("skip", "Memory", "standalone question"));
  }
  const r = v.routing;
  if (r) chips.push(chip("ok", "Routing", `${r.route} · ${r.category} · complexity ${fmt.num(r.complexity)}${r.risky ? " · risky" : ""}${r.router_llm ? " · router LLM" : ""}`));
  const c = v.cache;
  if (c) {
    const sim = c.similarity === null ? "empty" : fmt.num(c.similarity, 3);
    const st = c.decision === "direct" || c.decision === "hint" ? "hit" : "skip";
    chips.push(chip(st, "Semantic cache", `${c.decision} (similarity ${sim}; hint ≥ ${c.t1}, direct ≥ ${c.t2})`));
  }
  const conf = v.confidence;
  if (conf && conf.threshold !== undefined) {
    const parts = [`retrieval ${fmt.num(conf.retrieval)}`, `grounded ${fmt.num(conf.groundedness)}`, `coverage ${fmt.num(conf.coverage)}`];
    if (conf.verifier !== null && conf.verifier !== undefined) parts.push(`verifier ${fmt.num(conf.verifier)}`);
    chips.push(chip(conf.passed ? "ok" : "warn", "Confidence", `${fmt.num(conf.score)} vs ${conf.threshold} (${parts.join(" · ")})`));
  } else if (conf) {
    chips.push(chip("ok", "Confidence", conf.note || fmt.num(conf.score)));
  }
  const og = v.output_guardrail;
  if (og) chips.push(chip(og.passed ? "ok" : "fail", "Output guardrail", og.passed ? "grounded, no PII leak" : og.reason));
  const cw = v.cache_write;
  if (cw) chips.push(cw.written ? chip("ok", "Cache write", "stored for similar questions") : chip("skip", "Cache write", (cw.skipped || []).join("; ")));
  const b = v.budget;
  if (b) chips.push(chip(b.level === "hard" ? "fail" : b.level === "soft" ? "warn" : "ok", "Budget", b.level === "off" ? "no daily cap" : `${b.level}${b.tier_ceiling ? ` · max tier ${b.tier_ceiling}` : ""}`));
  return el("div", { class: "checks" }, chips);
}

export function renderAttempts(validation) {
  const attempts = (validation && validation.attempts) || [];
  if (!attempts.length) return null;
  const parts = attempts.map((a) => {
    const conf = a.confidence !== undefined ? ` ${fmt.num(a.confidence)}` : "";
    return `${a.tier} ${a.model}: ${(a.outcome || "").replace("_", " ")}${conf}`;
  });
  return el("div", { class: "small" }, el("span", { class: "section-label", text: "Model attempts  " }), parts.join("  →  "));
}

export function renderRetrieved(retrieved) {
  if (!retrieved || !retrieved.length) return null;
  const rows = retrieved.map((c, i) => el("tr", {},
    el("td", { class: "num", text: String(i + 1) }), el("td", {}, el("code", { text: c.id })), el("td", { text: c.category }),
    el("td", { class: "num", text: fmt.num(c.score, 3) }), el("td", { class: "num", text: c.rerank_score === null ? "-" : fmt.num(c.rerank_score, 3) })));
  return el("table", { class: "data" },
    el("thead", {}, el("tr", {}, el("th", { class: "num", text: "#" }), el("th", { text: "Chunk (after rerank)" }), el("th", { text: "Category" }),
      el("th", { class: "num", text: "Vector score" }), el("th", { class: "num", text: "Rerank score" }))),
    el("tbody", {}, rows));
}

// checks: false when the caller already shows the check chips (the chat shows them above this box).
export function renderDetails(resp, { open = false, checks = true } = {}) {
  const total = (resp.trace || []).reduce((m, s) => Math.max(m, s.start_ms + s.ms), 0);
  const body = el("div", { class: "steps-body" },
    checks ? el("div", { class: "section-label", text: "Checks" }) : null, checks ? renderChecks(resp) : null,
    renderAttempts(resp.validation),
    el("div", { class: "section-label", text: "Timeline (bars that overlap ran in parallel)" }), renderTimeline(resp.trace),
    resp.retrieved && resp.retrieved.length ? el("div", { class: "section-label", text: "Retrieved context" }) : null,
    renderRetrieved(resp.retrieved));
  const title = checks ? `Steps & checks · ${(resp.trace || []).length} steps · ${fmt.ms(total)}`
    : "Timeline, model attempts & retrieved context";
  return el("details", { class: "steps", open }, el("summary", { text: title }), body);
}
