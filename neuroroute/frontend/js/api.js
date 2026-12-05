// HTTP helpers. The user switcher and admin token become request headers.
// (X-User-Id is a demo stand-in for a real login; see neuroroute/api/deps.py.)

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

export const api = {
  get: (path) => fetch(path, { headers: headers() }).then(handle),
  post: (path, data) => fetch(path, { method: "POST", headers: headers(true), body: JSON.stringify(data ?? {}) }).then(handle),
  del: (path) => fetch(path, { method: "DELETE", headers: headers() }).then(handle),
};
