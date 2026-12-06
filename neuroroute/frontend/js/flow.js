// "How this answer was made": every pipeline step as a box with its time, in the order it ran.
// Steps whose times overlap ran in parallel and share a stage (stacked lanes); two boxes in one
// lane ran one after the other. Drawn live while /chat/stream runs, then again for the final answer.
import { el, fmt, statusDot, bindTip } from "./format.js";
import { detailRows } from "./trace.js";
import { icon } from "./icons.js";

const EPS = 0.005; // ms; the server rounds start offsets to 0.01 ms
const STAGE_MS = 280; // replay speed per stage
const ARROW_MS = 70;

const num = (v, d = 2) => (v === null || v === undefined ? "-" : Number(v).toFixed(d));
const isRunning = (s) => s.ms === null || s.ms === undefined;
const stepKey = (s) => `${s.step}@${s.start_ms}`;

// One short line saying what the step decided.
export function stepSummary(s) {
  const d = s.detail || {};
  if (d.error) return `error: ${d.error}`;
  if (d.ignored) return `not used: ${d.ignored}`;
  switch (s.step.split(":")[0]) {
    case "input_guardrail":
      if (d.passed === false) return `blocked: ${d.reason || "unsafe"}`;
      return d.greeting ? "greeting, answered for free" : d.personal_info ? "safe · personal info noted" : "safe";
    case "memory": return d.turns ? `${d.turns} earlier turn${d.turns > 1 ? "s" : ""} loaded` : d.note || "no earlier turns";
    case "followup": return d.is_followup ? `rewritten (${d.method})` : "standalone question";
    case "routing":
      return `${d.route} · ${d.category} · complexity ${num(d.complexity)}${d.risky ? " · risky" : ""}${d.router_llm ? " · router LLM" : ""}`;
    case "embed": return d.dim ? `${d.dim}-dim vector` : "";
    case "cache":
      if (s.status === "hit") return `hit · similarity ${num(d.similarity, 3)}`;
      return d.similarity === null || d.similarity === undefined ? "miss · cache empty" : `miss · nearest ${num(d.similarity, 3)}`;
    case "auth": return d.reason || "login required";
    case "sql": return `${d.rows ?? 0} row${d.rows === 1 ? "" : "s"}${d.intents && d.intents.length ? ` · ${d.intents.join(", ")}` : ""}`;
    case "sql_template": return d.note || "template answer";
    case "retrieval":
      return `${d.candidates ?? 0} candidates${d.category_fallback ? " · whole KB" : d.category ? ` · ${d.category}` : ""}`;
    case "rerank": return d.of ? `kept top ${d.kept} of ${d.of}${d.order_changed ? " · reordered" : ""}` : "nothing to rerank";
    case "tier_select": return `→ ${d.tier || "no tier"}${d.budget_ceiling ? ` · budget cap ${d.budget_ceiling}` : ""}`;
    case "llm": return d.refused ? "refused" : `${fmt.int(d.input_tokens)} in · ${fmt.int(d.output_tokens)} out tokens`;
    case "confidence": return `${num(d.score)} vs ${d.threshold} · ${s.status === "warn" ? "too low, escalate" : "passed"}`;
    case "output_guardrail": return d.passed === false ? `failed: ${d.reason}` : "passed";
    case "cache_write": return d.skipped ? `skipped: ${d.skipped[0]}` : `stored · TTL ${fmt.int(d.ttl_seconds)} s`;
    case "memory_save": return "turn saved for follow-ups";
    case "fallback": return `${(d.reason || "no answer").replace(/_/g, " ")} · tried ${(d.tried || []).join(" → ") || "none"}`;
    default: return "";
  }
}

// Group steps into stages. Steps the backend started together (same `group`) share a stage, one lane
// each as declared; any other step joins the current stage only if it overlapped it on the clock.
export function toStages(steps) {
  const stages = [];
  const byGroup = new Map();
  let cur = null;
  const newStage = () => { const st = { end: -Infinity, lanes: [] }; stages.push(st); return st; };
  const addLane = (stage, key) => {
    const lane = { key, end: -Infinity, steps: [] };
    stage.lanes.push(lane);
    const rank = (k) => (k === null ? 1e9 : k); // declared lanes first, in order
    stage.lanes.sort((a, b) => rank(a.key) - rank(b.key));
    return lane;
  };
  for (const s of [...steps].sort((a, b) => a.start_ms - b.start_ms)) {
    const end = isRunning(s) ? Infinity : s.start_ms + s.ms;
    let lane;
    if (s.group) {
      if (!byGroup.has(s.group)) byGroup.set(s.group, newStage());
      cur = byGroup.get(s.group);
      lane = cur.lanes.find((l) => l.key === s.lane) || addLane(cur, s.lane);
    } else {
      if (!cur || s.start_ms >= cur.end - EPS) cur = newStage();
      lane = cur.lanes.find((l) => l.key === null && l.end <= s.start_ms + EPS) || addLane(cur, null);
    }
    lane.steps.push(s);
    lane.end = Math.max(lane.end, end);
    cur.end = Math.max(cur.end, end);
  }
  return stages;
}

function node(s, seen) {
  const running = isRunning(s);
  const time = running
    ? el("div", { class: "fl-time", "data-since": String(seen?.get(stepKey(s)) ?? performance.now()), text: "running…" })
    : el("div", { class: "fl-time", text: fmt.ms(s.ms) });
  const box = el("div", { class: `fl-node ${running ? "running" : s.status}${s.step.startsWith("llm:") ? " model" : ""}` },
    el("div", { class: "fl-head" },
      running ? el("span", { class: "spinner", role: "img", "aria-label": "running" }) : statusDot(s.status),
      el("span", { class: "fl-label", text: s.label })),
    time,
    running ? null : el("div", { class: "fl-sum", text: stepSummary(s) }),
    s.cost_usd ? el("div", { class: "fl-cost", text: fmt.usd(s.cost_usd) }) : null);
  if (!running) {
    bindTip(box, s.label, () => [{ value: fmt.ms(s.ms), label: `starts at ${fmt.ms(s.start_ms)}` }, ...detailRows(s.detail)]);
  }
  return box;
}

export function renderFlow(steps, seen = null) {
  const items = [];
  toStages(steps).forEach((stage, i) => {
    if (i) items.push(el("span", { class: "fl-arrow", "aria-hidden": "true", text: "→" }));
    const parallel = stage.lanes.length > 1;
    items.push(el("div", { class: `fl-stage${parallel ? " parallel" : ""}` },
      parallel ? el("div", { class: "fl-par", text: "In parallel" }) : null,
      stage.lanes.map((lane) => el("div", { class: "fl-lane" },
        lane.steps.flatMap((s, j) => [j ? el("span", { class: "fl-arrow inline", "aria-hidden": "true", text: "→" }) : null, node(s, seen)])))));
  });
  return el("div", { class: "fl-flow" }, items);
}

function headline(steps, totalMs) {
  const done = steps.filter((s) => !isRunning(s));
  const total = totalMs ?? Math.max(0, ...done.map((s) => s.start_ms + s.ms));
  const slowest = done.reduce((a, s) => (!a || s.ms > a.ms ? s : a), null);
  const stat = (value, label) => el("span", {}, el("b", { text: value }), ` ${label}`);
  return el("div", { class: "fl-stats" },
    stat(String(done.length), done.length === 1 ? "step" : "steps"),
    stat(fmt.ms(total), "total"),
    slowest && total > 0
      ? el("span", {}, "slowest: ", el("b", { text: slowest.label }),
        ` ${fmt.ms(slowest.ms)} (${Math.round((slowest.ms / total) * 100)}%)`)
      : null);
}

// Reveal the flow stage by stage (the real run is often too fast to watch).
function play(flow) {
  if (!flow || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  (flow._timers || []).forEach(clearTimeout);
  flow._timers = [];
  const parts = [...flow.children];
  parts.forEach((p) => { p.classList.remove("active"); p.classList.add("pending"); });
  let t = 0;
  for (const p of parts) {
    const arrow = p.classList.contains("fl-arrow");
    flow._timers.push(setTimeout(() => { p.classList.remove("pending"); if (!arrow) p.classList.add("active"); }, t));
    t += arrow ? ARROW_MS : STAGE_MS;
    if (!arrow) flow._timers.push(setTimeout(() => p.classList.remove("active"), t));
  }
}

// The finished answer's flow, with a Replay button.
export function flowCard(resp, { animate = false } = {}) {
  const steps = resp.trace || [];
  const flow = renderFlow(steps);
  const replay = el("button", { class: "btn btn-sm", type: "button", title: "Play the steps again, stage by stage" },
    icon("refresh"), "Replay");
  replay.addEventListener("click", () => play(flow));
  if (animate) requestAnimationFrame(() => play(flow));
  return el("div", { class: "fl-card" },
    el("div", { class: "fl-top" },
      el("span", { class: "section-label", text: "Route this answer took" }),
      headline(steps, resp.latency_ms),
      replay),
    flow);
}

// While the request runs: boxes appear as steps start, and running ones count up.
export function createLiveFlow() {
  const steps = new Map();
  const seen = new Map();
  const t0 = performance.now();
  const status = el("span", { class: "small muted", text: "starting…" });
  const body = el("div", {});
  const card = el("div", { class: "fl-card live" },
    el("div", { class: "fl-top" }, el("span", { class: "section-label", text: "Working on it" }), status), body);
  const timer = setInterval(() => {
    const done = [...steps.values()].filter((s) => !isRunning(s)).length;
    status.textContent = `${fmt.ms(performance.now() - t0)} so far, ${done} step${done === 1 ? "" : "s"} done`;
    body.querySelectorAll(".fl-time[data-since]").forEach((n) => {
      n.textContent = `running ${fmt.ms(performance.now() - Number(n.dataset.since))}`;
    });
  }, 100);
  return {
    node: card,
    update(event) {
      const key = stepKey(event);
      if (!seen.has(key)) seen.set(key, performance.now());
      steps.set(key, event);
      body.replaceChildren(renderFlow([...steps.values()], seen));
    },
    stop: () => clearInterval(timer),
  };
}
