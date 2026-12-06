// A small Markdown renderer for answers. It builds DOM nodes and puts all text in through
// textContent, so model output can never inject HTML. Supports paragraphs, headings, lists,
// quotes, rules, tables, fenced code (with light syntax colors), inline code, bold, italic
// and http(s)/mailto links.
import { el, copyText } from "./format.js";
import { icon } from "./icons.js";

const FENCE = /^\s*```\s*([\w+#.-]*)\s*$/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*)$/;
const ITEM = /^(\s*)([-*+•]|\d{1,3}[.)])\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

/** Render Markdown text into a <div class="md">. */
export function renderMarkdown(text, onCopy) {
  const root = el("div", { class: "md" });
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  let para = [];

  const flushPara = () => {
    if (!para.length) return;
    const p = el("p");
    para.forEach((line, j) => {
      if (j) p.appendChild(el("br"));
      p.append(...inline(line.trim()));
    });
    root.appendChild(p);
    para = [];
  };

  while (i < lines.length) {
    const line = lines[i];
    let m;
    if (!line.trim()) { flushPara(); i++; continue; }

    if ((m = line.match(FENCE))) {
      flushPara();
      const lang = m[1] || "";
      const code = [];
      i++;
      while (i < lines.length && !FENCE.test(lines[i])) code.push(lines[i++]);
      i++; // closing fence (or end of text)
      root.appendChild(codeBlock(code.join("\n"), lang, onCopy));
      continue;
    }
    if ((m = line.match(HEADING))) {
      flushPara();
      const level = Math.min(6, m[1].length + 3); // # → h4: answers sit inside a page
      root.appendChild(el(`h${level}`, {}, ...inline(m[2].replace(/\s#+\s*$/, ""))));
      i++;
      continue;
    }
    if (RULE.test(line)) { flushPara(); root.appendChild(el("hr")); i++; continue; }
    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
      flushPara();
      const rows = [line];
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(lines[i++]);
      root.appendChild(table(rows));
      continue;
    }
    if (ITEM.test(line)) {
      flushPara();
      const parsed = list(lines, i);
      root.appendChild(parsed.node);
      i = parsed.i;
      continue;
    }
    if (QUOTE.test(line)) {
      flushPara();
      const quote = [];
      while (i < lines.length && (m = lines[i].match(QUOTE))) { quote.push(m[1]); i++; }
      root.appendChild(el("blockquote", {}, ...quote.flatMap((q, j) => (j ? [el("br"), ...inline(q)] : inline(q)))));
      continue;
    }
    para.push(line);
    i++;
  }
  flushPara();
  return root;
}

const indentOf = (s) => s.replace(/\t/g, "    ").match(/^ */)[0].length;
const isOrdered = (marker) => /\d/.test(marker);

/** A list starting at lines[i]. Items indented deeper than the first become a nested list
 *  inside the previous item; other indented lines continue that item. Returns the next line. */
function list(lines, i) {
  const first = lines[i].match(ITEM);
  const indent = indentOf(first[1]);
  const ordered = isOrdered(first[2]);
  const node = el(ordered ? "ol" : "ul");
  const start = parseInt(first[2], 10);
  if (ordered && start !== 1) node.setAttribute("start", String(start));
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      // A blank line ends the list unless the next line is another item of it (or nested in it).
      const next = (lines[i + 1] || "").match(ITEM);
      const ind = next ? indentOf(next[1]) : -1;
      if (next && (ind > indent || (ind === indent && isOrdered(next[2]) === ordered))) { i++; continue; }
      break;
    }
    const m = line.match(ITEM);
    const ind = indentOf(m ? m[1] : line);
    if (m && ind > indent && node.lastChild) {
      const sub = list(lines, i);
      node.lastChild.appendChild(sub.node);
      i = sub.i;
    } else if (m && ind === indent && isOrdered(m[2]) === ordered) {
      node.appendChild(el("li", {}, ...inline(m[3].trim())));
      i++;
    } else if (!m && ind > indent && node.lastChild) {
      node.lastChild.append(el("br"), ...inline(line.trim()));
      i++;
    } else break;
  }
  return { node, i };
}

function cells(row) {
  return row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function table(rows) {
  const [head, ...body] = rows;
  return el("table", {},
    el("thead", {}, el("tr", {}, cells(head).map((c) => el("th", {}, ...inline(c))))),
    el("tbody", {}, body.map((r) => el("tr", {}, cells(r).map((c) => el("td", {}, ...inline(c)))))));
}

// Inline spans: `code`, **bold**, *italic*, [text](url) and bare http(s) links.
const INLINE = /(`+)([^`]+?)\1|\*\*([^*]+?)\*\*|\*([^*\s][^*]*?)\*|\[([^\]]+)\]\(((?:https?:\/\/|mailto:)[^\s)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

export function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[2] !== undefined) out.push(el("code", { text: m[2] }));
    else if (m[3] !== undefined) out.push(el("strong", {}, ...inline(m[3])));
    else if (m[4] !== undefined) out.push(el("em", {}, ...inline(m[4])));
    else if (m[5] !== undefined) out.push(link(m[6], m[5]));
    else out.push(link(m[7], m[7]));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function link(href, label) {
  return el("a", { href, target: "_blank", rel: "noopener noreferrer" }, ...inline(label));
}

// --- code blocks ---

const KEYWORDS = new Set((
  "const let var function return if else for while do switch case break continue new class extends import from export "
  + "default async await try catch finally throw typeof instanceof in of this null undefined true false def lambda pass "
  + "yield with as elif not and or is None True False print self raise except global nonlocal "
  + "int str float bool dict list tuple public private static void string interface type enum struct fn mut impl use"
).split(" "));
const SQL_KEYWORDS = new Set((
  "select from where insert into update delete join left right inner outer on group by order limit having values set "
  + "create table index and or not null as distinct count sum avg min max case when then else end is in like between"
).split(" "));
const HASH_COMMENT_LANGS = new Set(["py", "python", "sh", "bash", "shell", "zsh", "yaml", "yml", "toml", "ruby", "rb", "r", "ps1", "powershell", "dockerfile", "conf", "ini"]);
const TOKEN = /(\/\/[^\n]*|\/\*[\s\S]*?\*\/|--[^\n]*)|(#[^\n]*)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w$]*)/g;

export function highlight(code, lang) {
  const frag = document.createDocumentFragment();
  const hashComments = HASH_COMMENT_LANGS.has(lang.toLowerCase());
  const isSql = /^(sql|psql|postgres|postgresql|mysql|sqlite)$/i.test(lang);
  let last = 0;
  const push = (text, cls) => frag.appendChild(cls ? el("span", { class: cls, text }) : document.createTextNode(text));
  for (const m of code.matchAll(TOKEN)) {
    let cls = null;
    if (m[1] !== undefined) cls = m[1].startsWith("--") && !isSql ? null : "tok-com";
    else if (m[2] !== undefined) cls = hashComments ? "tok-com" : null;
    else if (m[3] !== undefined) cls = "tok-str";
    else if (m[4] !== undefined) cls = "tok-num";
    else if (m[5] !== undefined) cls = (isSql ? SQL_KEYWORDS.has(m[5].toLowerCase()) : KEYWORDS.has(m[5])) ? "tok-kw" : null;
    if (!cls) continue; // plain text stays in the gap and is added below
    if (m.index > last) push(code.slice(last, m.index));
    push(m[0], cls);
    last = m.index + m[0].length;
  }
  if (last < code.length) push(code.slice(last));
  return frag;
}

function codeBlock(code, lang, onCopy) {
  const copy = el("button", { type: "button", class: "icon-btn", "aria-label": "Copy code", title: "Copy code" }, icon("copy"));
  copy.addEventListener("click", () => {
    copyText(code).then(() => {
      copy.replaceChildren(icon("check"));
      setTimeout(() => copy.replaceChildren(icon("copy")), 1400);
      onCopy?.("Code copied");
    }).catch(() => {});
  });
  return el("div", { class: "codeblock" },
    el("div", { class: "code-head" }, el("span", { text: lang || "code" }), copy),
    el("pre", {}, el("code", {}, highlight(code, lang))));
}
