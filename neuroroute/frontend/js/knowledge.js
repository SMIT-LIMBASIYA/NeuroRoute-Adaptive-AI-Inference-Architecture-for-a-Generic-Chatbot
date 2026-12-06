// Knowledge tab: add Markdown / text documents to the knowledge base through the existing
// POST /admin/documents route (admin token). The server chunks, embeds and indexes each document
// and clears cached answers in its category. There is no route that lists documents, so the
// list on the right shows only what was added from this browser tab.
import { api } from "./api.js";
import { el, fmt, toast, errorBox, emptyBox, adminError } from "./format.js";
import { icon } from "./icons.js";

const $ = (id) => document.getElementById(id);
const CATEGORIES = ["general", "policies", "events", "onboarding", "support", "legal"];
const MAX_BYTES = 1_000_000;
const LOG_KEY = "nr-docs-added";
const TEXT_FILE = /\.(md|markdown|txt)$/i;

let staged = []; // { key, name, id, text, category, visibility, bytes, words }
let uploading = false;

const slug = (name) => name.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "document";
const words = (text) => (text.match(/\S+/g) || []).length;

// A first guess from the file name and opening text; the select lets you change it.
function guessCategory(name, text) {
  const s = `${name} ${text.slice(0, 400)}`.toLowerCase();
  if (/polic|refund|privacy|pause/.test(s)) return "policies";
  if (/conduct|legal|appeal|terms|liabilit/.test(s)) return "legal";
  if (/event|summit|workshop|schedule/.test(s)) return "events";
  if (/onboard|orientation|welcome|new member/.test(s)) return "onboarding";
  if (/support|help|ticket|contact/.test(s)) return "support";
  return "general";
}

function readLog() {
  try { return JSON.parse(sessionStorage.getItem(LOG_KEY) || "[]"); } catch (_) { return []; }
}
function writeLog(items) { sessionStorage.setItem(LOG_KEY, JSON.stringify(items.slice(0, 200))); }

function stage(name, text) {
  const used = new Set(staged.map((d) => d.id));
  let id = slug(name);
  for (let n = 2; used.has(id); n++) id = `${slug(name)}-${n}`;
  staged.push({ key: `${Date.now()}-${Math.random()}`, name, id, text, category: guessCategory(name, text),
    visibility: "public", bytes: new Blob([text]).size, words: words(text) });
}

async function addFiles(files) {
  const rejected = [];
  for (const file of files) {
    if (!TEXT_FILE.test(file.name) && !(file.type || "").startsWith("text/")) { rejected.push(`${file.name} (not .md or .txt)`); continue; }
    if (file.size > MAX_BYTES) { rejected.push(`${file.name} (over 1 MB)`); continue; }
    const text = (await file.text()).trim();
    if (!text) { rejected.push(`${file.name} (empty)`); continue; }
    stage(file.name, text);
  }
  if (rejected.length) toast(`Skipped: ${rejected.join(", ")}`);
  renderStaged();
}

function select(options, value, label, onChange) {
  const s = el("select", { "aria-label": label }, options.map((o) => el("option", { value: o, text: o })));
  s.value = value;
  s.addEventListener("change", () => onChange(s.value));
  return s;
}

function renderStaged() {
  const box = $("doc-staged");
  box.replaceChildren(...staged.map((d) => {
    const idInput = el("input", { type: "text", value: d.id, "aria-label": `Document id for ${d.name}`, spellcheck: "false" });
    idInput.addEventListener("input", () => { d.id = idInput.value.trim(); validate(); });
    const remove = el("button", { type: "button", class: "icon-btn", title: "Remove from the list", "aria-label": `Remove ${d.name}` }, icon("trash"));
    remove.addEventListener("click", () => { staged = staged.filter((x) => x !== d); renderStaged(); });
    return el("div", { class: "staged-item", "data-key": d.key },
      icon("fileText"),
      el("div", {},
        el("div", { class: "name", text: d.name }),
        el("div", { class: "facts", text: `${fmt.int(d.words)} words, ${(d.bytes / 1024).toFixed(1)} KB` }),
        el("div", { class: "staged-fields" },
          idInput,
          select(CATEGORIES, d.category, "Category", (v) => { d.category = v; }),
          select(["public", "staff"], d.visibility, "Who can see it", (v) => { d.visibility = v; }))),
      remove);
  }));
  validate();
}

function validate() {
  const ids = staged.map((d) => d.id);
  const bad = staged.find((d) => !/^\S{1,120}$/.test(d.id));
  const dup = ids.find((id, i) => ids.indexOf(id) !== i);
  const status = $("doc-status");
  status.className = "";
  if (!staged.length) status.textContent = "";
  else if (bad) { status.className = "bad"; status.textContent = `Give ${bad.name} an id without spaces (up to 120 characters).`; }
  else if (dup) { status.className = "bad"; status.textContent = `Two documents use the id “${dup}”.`; }
  else status.textContent = `${staged.length} document${staged.length > 1 ? "s" : ""} ready to add.`;
  $("doc-upload").disabled = uploading || !staged.length || Boolean(bad || dup);
  $("doc-clear").disabled = uploading || !staged.length;
}

async function upload() {
  if (uploading || !staged.length) return;
  uploading = true;
  validate();
  const status = $("doc-status");
  status.className = "";
  status.textContent = `Adding ${staged.length} document${staged.length > 1 ? "s" : ""}…`;
  try {
    const res = await api.post("/admin/documents", staged.map((d) => ({
      // A file keeps its file name as the source; pasted text is cited by its id.
      id: d.id, text: d.text, category: d.category, visibility: d.visibility, source: d.pasted ? d.id : d.name,
    })));
    const cleared = Object.entries(res.cache_entries_cleared || {}).filter(([, n]) => n > 0);
    const at = Date.now();
    writeLog([...staged.map((d) => ({ id: d.id, source: d.pasted ? "pasted text" : d.name, category: d.category, visibility: d.visibility, words: d.words, at })), ...readLog()]);
    staged = [];
    renderStaged();
    renderLog();
    status.className = "ok";
    status.textContent = `Added ${res.ingested} document${res.ingested === 1 ? "" : "s"}.`
      + (cleared.length ? ` Cleared cached answers: ${cleared.map(([c, n]) => `${c} ${n}`).join(", ")}.` : "");
    toast(`Added ${res.ingested} to the knowledge base`, icon("check"));
  } catch (err) {
    status.className = "bad";
    status.textContent = err.status === 403 ? adminError(err) : `Not added: ${err.message}`;
  } finally {
    uploading = false;
    $("doc-upload").disabled = !staged.length;
    $("doc-clear").disabled = !staged.length;
  }
}

function renderLog() {
  const q = $("doc-search").value.trim().toLowerCase();
  const all = readLog();
  const items = all.filter((d) => !q || `${d.id} ${d.source} ${d.category}`.toLowerCase().includes(q));
  const box = $("doc-log");
  if (!all.length) {
    box.replaceChildren(emptyBox("Nothing added yet", "Documents you add on the left show up here.", "bookOpen"));
    return;
  }
  if (!items.length) {
    box.replaceChildren(emptyBox("No matches", `No added document matches “${q}”.`, "search"));
    return;
  }
  box.replaceChildren(...items.map((d) => el("div", { class: "log-item" },
    icon("check"),
    el("div", {},
      el("b", { text: d.id }),
      el("div", { class: "facts", text: `${d.source}, ${d.category}, ${d.visibility}, ${fmt.int(d.words)} words, added ${new Date(d.at).toLocaleTimeString()}` })))));
}

// Say up front when adding will be refused, instead of after the upload.
async function checkAccess() {
  const card = $("docs-add-title").closest(".card");
  card.querySelector(".error-box")?.remove();
  try {
    await api.get("/stats");
  } catch (err) {
    $("dropzone").before(errorBox(adminError(err)));
  }
}

export function loadKnowledge() {
  renderLog();
  checkAccess();
}

export function initKnowledge() {
  const zone = $("dropzone");
  const input = $("doc-files");
  input.addEventListener("change", () => { addFiles([...input.files]); input.value = ""; });
  ["dragenter", "dragover"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("over"); }));
  ["dragleave", "dragend"].forEach((t) => zone.addEventListener(t, (e) => { if (!zone.contains(e.relatedTarget)) zone.classList.remove("over"); }));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    addFiles([...(e.dataTransfer?.files || [])]);
  });
  $("paste-add").addEventListener("click", () => {
    const text = $("paste-text").value.trim();
    const id = $("paste-id").value.trim();
    if (!text) { toast("Paste some text first"); return; }
    stage(id || "pasted-text", text);
    if (id) staged[staged.length - 1].id = id;
    Object.assign(staged[staged.length - 1], { name: id ? `${id} (pasted)` : "Pasted text", pasted: true });
    $("paste-text").value = "";
    $("paste-id").value = "";
    renderStaged();
  });
  $("doc-upload").addEventListener("click", upload);
  $("doc-clear").addEventListener("click", () => { staged = []; renderStaged(); });
  $("doc-search").addEventListener("input", renderLog);
  renderStaged();
}
