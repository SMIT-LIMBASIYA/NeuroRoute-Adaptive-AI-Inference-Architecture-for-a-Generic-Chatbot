// HTTP helpers. The user switcher and admin token become request headers.
// (X-User-Id is a demo stand-in for a real login; see neuroroute/api/deps.py.)
// Paths are sent to window.NEUROROUTE_API (config.js): empty when uvicorn serves the page itself,
// the API's own address (https://api.yourdomain.com) when the page is hosted elsewhere, e.g. Vercel.
const BASE = String(window.NEUROROUTE_API || "").replace(/\/+$/, "");
const url = (path) => BASE + path;

export function currentUser() {
  const [id, role] = (document.getElementById("user-select").value || "u1|member").split("|");
  return { id, role };
}

function headers(json = false) {
  const h = {};
  if (json) h["Content-Type"] = "application/json";
  const u = currentUser();
  h["X-User-Id"] = u.id;
  h["X-User-Role"] = u.role;
  const token = sessionStorage.getItem("nr-admin-token");
  if (token) h["X-Admin-Token"] = token;
  return h;
}

async function handle(res) {
  let body = null;
  try { body = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) {
    const msg = (body && body.detail) ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `HTTP ${res.status}`;
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return body;
}

// POST and read a newline-delimited JSON stream, calling onEvent for each line as it arrives.
async function stream(path, data, onEvent) {
  const res = await fetch(url(path), { method: "POST", headers: headers(true), body: JSON.stringify(data ?? {}) });
  if (!res.ok || !res.body) return handle(res);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    let nl;
    while ((nl = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, nl).trim();
      buffer = buffer.slice(nl + 1);
      if (line) onEvent(JSON.parse(line));
    }
    if (done) break;
  }
}

export const api = {
  get: (path) => fetch(url(path), { headers: headers() }).then(handle),
  post: (path, data) => fetch(url(path), { method: "POST", headers: headers(true), body: JSON.stringify(data ?? {}) }).then(handle),
  del: (path) => fetch(url(path), { method: "DELETE", headers: headers() }).then(handle),
  stream,
};
