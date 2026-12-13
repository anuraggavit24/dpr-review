export function getToken() {
  try {
    return localStorage.getItem("dpr_token") || "";
  } catch {
    return "";
  }
}

export function setToken(t) {
  try {
    localStorage.setItem("dpr_token", t || "");
  } catch {
    /* storage unavailable: token lasts for this page only */
  }
  memToken = t || "";
}

let memToken = "";

async function req(path, opts = {}) {
  const token = getToken() || memToken;
  const headers = { ...(opts.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) {
    const err = new Error("API token required");
    err.status = 401;
    throw err;
  }
  const text = await res.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    const msg = body && body.detail ? body.detail : `HTTP ${res.status}`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return body;
}

export const api = {
  health: () => req("/api/health"),
  reviews: () => req("/api/reviews"),
  review: (id) => req(`/api/reviews/${id}`),
  pdfBlobUrl: async (id) => {
    const token = getToken() || memToken;
    const res = await fetch(`/api/reviews/${id}/pdf`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) throw new Error(`PDF: HTTP ${res.status}`);
    return URL.createObjectURL(await res.blob());
  },
  history: (id) => req(`/api/reviews/${id}/history`),
  confirmContext: (id, updates) =>
    req(`/api/reviews/${id}/context`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updates),
    }),
  audit: () => req("/api/audit"),
  remove: (id) => req(`/api/reviews/${id}`, { method: "DELETE" }),
  recheck: (id) => req(`/api/reviews/${id}/recheck`, { method: "POST" }),
  demo: () => req("/api/demo", { method: "POST" }),
  synthetic: (seed, faults) => req(`/api/synthetic?seed=${seed}&faults=${faults}`, { method: "POST" }),
  rules: () => req("/api/rules"),
  bench: () => req("/api/bench"),
  uploadPdf: (file) => {
    const fd = new FormData();
    fd.append("file", file);
    return req("/api/reviews/pdf", { method: "POST", body: fd });
  },
  uploadJson: (file, pdf) => {
    const fd = new FormData();
    fd.append("file", file);
    if (pdf) fd.append("pdf", pdf);
    return req("/api/reviews/json", { method: "POST", body: fd });
  },
};
