import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, getToken, setToken } from "./api.js";
import ReviewView from "./ReviewView.jsx";
import BenchView from "./BenchView.jsx";
import RulesView from "./RulesView.jsx";

function Counts({ c = {} }) {
  return (
    <span className="rail-counts mono">
      <span className="dot dot-flag" />
      {c.flag || 0}
      <span className="dot dot-review" />
      {c.review || 0}
    </span>
  );
}

export default function App() {
  const [tab, setTab] = useState("review");
  const [reviews, setReviews] = useState([]);
  const [selected, setSelected] = useState(null);
  const [health, setHealth] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [needToken, setNeedToken] = useState(false);
  const [tokenDraft, setTokenDraft] = useState(getToken());
  const [audit, setAudit] = useState(null);
  const pdfInput = useRef(null);
  const jsonInput = useRef(null);

  const refresh = useCallback(async (selectId) => {
    try {
      const list = await api.reviews();
      setReviews(list);
      if (selectId) setSelected(selectId);
      else if (!selected && list.length) setSelected(list[0].id);
      setNeedToken(false);
      api.audit().then(setAudit).catch(() => setAudit(null));
    } catch (e) {
      if (e.status === 401) setNeedToken(true);
      else setError(e.message);
    }
  }, [selected]);

  useEffect(() => {
    refresh();
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (label, fn) => {
    setBusy(label);
    setError("");
    try {
      const out = await fn();
      return out;
    } catch (e) {
      setError(e.message);
      return null;
    } finally {
      setBusy("");
    }
  };

  const onDemo = async () => {
    const made = await run("Generating demo set", api.demo);
    if (made && made.length) {
      await refresh(made[0].id);
      setTab("review");
    }
  };

  const onSynthetic = async () => {
    const seed = Math.floor(Math.random() * 1e6);
    const made = await run("Generating synthetic DPR", () => api.synthetic(seed, 3));
    if (made) {
      await refresh(made.id);
      setTab("review");
    }
  };

  const onPdf = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    const rec = await run("Uploading PDF", () => api.uploadPdf(f));
    if (rec) {
      await refresh(rec.id);
      setTab("review");
    }
  };

  const onJson = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    const rec = await run("Checking JSON", () => api.uploadJson(f));
    if (rec) {
      await refresh(rec.id);
      setTab("review");
    }
  };

  const onDelete = async (id) => {
    await run("Deleting", () => api.remove(id));
    const list = await api.reviews();
    setReviews(list);
    setSelected(list.length ? list[0].id : null);
  };

  return (
    <div className="shell">
      <aside className="rail">
        <div className="brand">
          <div className="brand-mark" />
          <div>
            <div className="brand-title">DPR REVIEW</div>
            <div className="brand-sub mono">NHAI HACKATHON 8.0 / v1</div>
          </div>
        </div>

        <div className="rail-actions">
          <button className="btn btn-primary" onClick={() => pdfInput.current.click()} disabled={!!busy}>
            Review a PDF
          </button>
          <input ref={pdfInput} type="file" accept="application/pdf" hidden onChange={onPdf} />
          <div className="btn-row">
            <button className="btn" onClick={onSynthetic} disabled={!!busy}>Synthetic DPR</button>
            <button className="btn" onClick={() => jsonInput.current.click()} disabled={!!busy}>JSON</button>
          </div>
          <input ref={jsonInput} type="file" accept="application/json" hidden onChange={onJson} />
          {health && !health.llm_key_present && (
            <div className="rail-note">No {health.llm} key set: PDF review is off. Synthetic and JSON reviews work.</div>
          )}
        </div>

        {needToken && (
          <div className="rail-token">
            <div className="rail-note">This server requires an API token.</div>
            <input
              type="password"
              className="token-input mono"
              placeholder="API token"
              value={tokenDraft}
              onChange={(e) => setTokenDraft(e.target.value)}
            />
            <button
              className="btn"
              onClick={() => {
                setToken(tokenDraft);
                refresh();
              }}
            >
              Save token
            </button>
          </div>
        )}
        <div className="rail-head mono">REVIEWS</div>
        <div className="rail-list">
          {reviews.length === 0 && (
            <div className="rail-empty">
              No reviews yet.
              <button className="btn btn-ghost" onClick={onDemo} disabled={!!busy}>Load demo set</button>
            </div>
          )}
          {reviews.map((r) => (
            <button
              key={r.id}
              className={`rail-item ${selected === r.id && tab === "review" ? "active" : ""}`}
              onClick={() => {
                setSelected(r.id);
                setTab("review");
              }}
            >
              <div className="rail-item-title">{r.title || r.id}</div>
              <div className="rail-item-meta mono">
                <span className={`mode mode-${r.mode}`}>{r.mode}</span>
                {r.status !== "done" ? <span className={`status status-${r.status}`}>{r.status}</span> : <Counts c={r.counts} />}
              </div>
            </button>
          ))}
        </div>
        {reviews.length > 0 && (
          <button className="btn btn-ghost rail-demo" onClick={onDemo} disabled={!!busy}>+ demo set</button>
        )}
        {audit && (
          <div className={`rail-audit mono ${audit.ok ? "" : "bad"}`} title="Hash-chained audit log">
            AUDIT {audit.ok ? "OK" : "BROKEN"} / {audit.entries} entries
            {audit.head ? ` / head ${audit.head.slice(0, 12)}` : ""}
          </div>
        )}
      </aside>

      <main className="main">
        <nav className="tabs">
          {[
            ["review", "Review"],
            ["bench", "DPR-Bench"],
            ["rules", "Rule base"],
          ].map(([k, l]) => (
            <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>
              {l}
            </button>
          ))}
          <div className="tabs-spacer" />
          {busy && <span className="busy mono">{busy}...</span>}
          {error && (
            <span className="err" onClick={() => setError("")} title="dismiss">
              {error}
            </span>
          )}
        </nav>
        <div className="content">
          {tab === "review" &&
            (selected ? (
              <ReviewView key={selected} id={selected} onDelete={onDelete} onChanged={() => refresh()} />
            ) : (
              <div className="empty-state">
                <h2>No review selected</h2>
                <p>Upload a DPR PDF, or load the synthetic demo set to see planted faults and how the checker catches them.</p>
                <button className="btn btn-primary" onClick={onDemo} disabled={!!busy}>Load demo set</button>
              </div>
            ))}
          {tab === "bench" && <BenchView />}
          {tab === "rules" && <RulesView />}
        </div>
      </main>
    </div>
  );
}
