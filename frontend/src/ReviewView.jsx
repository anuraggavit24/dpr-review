import React, { useEffect, useMemo, useState } from "react";
import { api } from "./api.js";

const DECISIONS = ["flag", "review", "pass"];
const CHECKS = ["integrity", "completeness", "arithmetic", "cross_section", "limits", "plausibility"];
const CHECK_LABEL = {
  integrity: "Integrity",
  completeness: "Completeness",
  arithmetic: "Arithmetic",
  cross_section: "Cross-section",
  limits: "Limits",
  plausibility: "Plausibility",
};
const CONTEXT = [
  ["stage", "Stage", ["dpr", "feasibility"]],
  ["project_type", "Project type", ["new", "upgrade"]],
  ["terrain", "Terrain", ["plain", "rolling", "mountainous", "steep"]],
  ["carriageway", "Carriageway", ["2-lane", "4-lane-divided", "6-lane-divided"]],
  ["report_date", "Report date", null],
  ["design_speed_kmph", "Design speed (km/h)", null],
];

function ContextPanel({ rec, onSaved }) {
  const d = rec.dpr;
  const current = (k) => (k === "design_speed_kmph" ? d.geometry.design_speed_kmph.value : d.meta[k] && d.meta[k].value);
  const [draft, setDraft] = useState(() => Object.fromEntries(CONTEXT.map(([k]) => [k, current(k) ?? ""])));
  const [err, setErr] = useState("");
  const confirmed = new Set(d.confirmed || []);
  const pending = CONTEXT.filter(([k]) => !confirmed.has(k));
  if (!pending.length) return null;
  const save = async () => {
    setErr("");
    const upd = {};
    for (const [k] of pending) upd[k] = draft[k] === "" ? null : draft[k];
    try {
      onSaved(await api.confirmContext(rec.id, upd));
    } catch (e) {
      setErr(e.message);
    }
  };
  return (
    <div className="context-panel">
      <div className="section-label mono">CONTEXT DECLARED BY THE DOCUMENT: CONFIRM OR CORRECT</div>
      <div className="context-note">
        These values decide which rules apply. Until you confirm them, a rule the document's own claim would switch off still runs, capped at review.
      </div>
      <div className="context-grid">
        {pending.map(([k, label, opts]) => (
          <label key={k} className="context-field">
            <span className="mono">{label}</span>
            {opts ? (
              <select value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}>
                <option value="">(not stated)</option>
                {opts.map((o) => (
                  <option key={o} value={o}>{o}</option>
                ))}
              </select>
            ) : (
              <input value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
            )}
          </label>
        ))}
        <button className="btn btn-primary" onClick={save}>Confirm context</button>
      </div>
      {err && <div className="err-inline">{err}</div>}
    </div>
  );
}
const OUTCOME_LABEL = {
  inconsistency: "Real inconsistency",
  consistent: "Consistent",
  uncertain: "Uncertain band",
  missing_data: "Missing data",
  extraction_error: "Possible extraction error",
};

function fmt(v) {
  if (v === null || v === undefined) return "-";
  if (typeof v === "number") {
    if (Math.abs(v) >= 1e7) return `${(v / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 2 })} cr`;
    return v.toLocaleString("en-IN", { maximumFractionDigits: 4 });
  }
  if (Array.isArray(v)) return v.join(", ");
  return String(v);
}

function KV({ obj }) {
  const keys = Object.keys(obj || {});
  if (!keys.length) return <span className="muted">-</span>;
  return (
    <table className="kv">
      <tbody>
        {keys.map((k) => (
          <tr key={k}>
            <td className="mono muted">{k}</td>
            <td className="mono">{fmt(obj[k])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PlantedFaults({ labels, findings }) {
  const flaggedImpls = new Set(findings.filter((f) => f.decision === "flag").map((f) => f.impl));
  const reviewImpls = new Set(findings.filter((f) => f.decision === "review").map((f) => f.impl));
  return (
    <div className="answer-key">
      <div className="section-label mono">ANSWER KEY: PLANTED FAULTS ({labels.length})</div>
      <div className="answer-grid">
        {labels.map((l, i) => {
          const caught = l.detected_by.some((d) => flaggedImpls.has(d));
          const rev = !caught && l.detected_by.some((d) => reviewImpls.has(d));
          return (
            <div key={i} className={`answer ${caught ? "caught" : rev ? "partial" : "missed"}`}>
              <div className="answer-top mono">
                <span>{l.type}</span>
                <span>{caught ? "CAUGHT" : rev ? "REVIEW" : "MISSED"}</span>
              </div>
              <div className="answer-desc">{l.description}</div>
              <div className="answer-meta mono">
                {l.band}
                {l.bill ? ` / bill ${l.bill}` : ""}
                {l.section ? ` / ${l.section}` : ""}
                {l.curve ? ` / ${l.curve}` : ""}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function ReviewView({ id, onDelete, onChanged }) {
  const [rec, setRec] = useState(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(null);
  const [dec, setDec] = useState({ flag: true, review: true, pass: false });
  const [chk, setChk] = useState(Object.fromEntries(CHECKS.map((c) => [c, true])));
  const [showKey, setShowKey] = useState(false);
  const [pdfBlob, setPdfBlob] = useState(null);

  useEffect(() => {
    let url = null;
    let alive = true;
    api.pdfBlobUrl(id).then((u) => {
      url = u;
      if (alive) setPdfBlob(u);
    }).catch(() => setPdfBlob(null));
    return () => {
      alive = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [id]);

  useEffect(() => {
    let timer;
    let alive = true;
    const load = async () => {
      try {
        const r = await api.review(id);
        if (!alive) return;
        setRec(r);
        if (r.status === "queued" || r.status === "running") timer = setTimeout(load, 3000);
        else if (r.status === "done") onChanged && onChanged();
      } catch (e) {
        if (alive) setErr(e.message);
      }
    };
    load();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  const findings = useMemo(() => (rec && rec.result ? rec.result.findings : []), [rec]);
  const shown = findings.filter((f) => dec[f.decision] && chk[f.check]);

  useEffect(() => {
    if (findings.length && sel === null) {
      const first = findings.findIndex((f) => f.decision !== "pass");
      setSel(first >= 0 ? first : null);
    }
  }, [findings]); // eslint-disable-line react-hooks/exhaustive-deps

  if (err) return <div className="empty-state"><h2>Could not load review</h2><p>{err}</p></div>;
  if (!rec) return <div className="empty-state mono">Loading...</div>;

  if (rec.status === "queued" || rec.status === "running") {
    return (
      <div className="empty-state">
        <h2>{rec.status === "queued" ? "Queued" : "Extracting"}</h2>
        <p>Parsing the PDF and extracting values with the LLM. Free-tier rate limits make this slow on large DPRs; each response is cached, so a re-run is fast.</p>
        <div className="progress"><div /></div>
      </div>
    );
  }
  if (rec.status === "error") {
    return (
      <div className="empty-state">
        <h2>Review failed</h2>
        <p className="mono">{rec.error}</p>
        <button className="btn" onClick={() => onDelete(id)}>Delete</button>
      </div>
    );
  }

  const res = rec.result;
  const c = res.counts || {};
  const f = sel !== null ? findings[sel] : null;
  const page = f && f.pages && f.pages.length ? f.pages[0] : null;
  const meta = rec.dpr ? rec.dpr.meta : {};
  const ungrounded = rec.dpr ? rec.dpr.ungrounded || [] : [];

  return (
    <div className="review">
      <header className="review-head">
        <div>
          <div className="eyebrow mono">
            <span className={`mode mode-${rec.mode}`}>{rec.mode}</span>
            {meta.stage && meta.stage.value ? ` ${meta.stage.value.toUpperCase()} ` : " "}
            / {meta.report_date && meta.report_date.value ? meta.report_date.value : "no date"}
            {" / "}
            {meta.length_km && meta.length_km.value ? `${meta.length_km.value} km` : "length n/a"}
            {" / "}
            {meta.carriageway && meta.carriageway.value ? meta.carriageway.value : "carriageway n/a"}
          </div>
          <h1>{rec.title}</h1>
          <div className="sub mono">
            editions: {res.editions.length ? res.editions.join(" | ") : "n/a"}
            {"  /  "}thresholds: {res.calibration}
            {"  /  "}parser: {rec.parser || "-"}
            {rec.provider ? `  /  ${rec.provider}:${rec.model}` : ""}
          </div>
        </div>
        <div className="head-actions">
          {rec.labels && rec.labels.length > 0 && (
            <button className={`btn ${showKey ? "btn-primary" : ""}`} onClick={() => setShowKey(!showKey)}>
              {showKey ? "Hide" : "Show"} answer key
            </button>
          )}
          <button className="btn" onClick={async () => setRec(await api.recheck(id))}>Re-run checks</button>
          <button className="btn btn-ghost" onClick={() => onDelete(id)}>Delete</button>
        </div>
      </header>

      <div className="tally">
        <div className="tally-cell t-flag"><b>{c.flag || 0}</b><span>flags</span></div>
        <div className="tally-cell t-review"><b>{c.review || 0}</b><span>need review</span></div>
        <div className="tally-cell t-pass"><b>{c.pass || 0}</b><span>passed</span></div>
        <div className="tally-cell"><b>{c.missing_data || 0}</b><span>missing data</span></div>
        <div className="tally-cell"><b>{c.extraction_error || 0}</b><span>extraction errors</span></div>
        <div className="tally-cell"><b>{(res.unconfirmed_context || []).length}</b><span>unconfirmed context</span></div>
      </div>

      {rec.integrity_warning && <div className="danger-strip mono">{rec.integrity_warning}</div>}
      {rec.dpr && <ContextPanel key={(rec.dpr.confirmed || []).join(",")} rec={rec} onSaved={setRec} />}
      {showKey && <PlantedFaults labels={rec.labels} findings={findings} />}
      {ungrounded.length > 0 && (
        <div className="warn-strip mono">
          {ungrounded.length} extracted value(s) not found on their cited page: {ungrounded.slice(0, 6).join(", ")}
          {ungrounded.length > 6 ? " ..." : ""}
        </div>
      )}
      {rec.extraction_log && rec.extraction_log.length > 0 && (
        <div className="warn-strip mono">extraction log: {rec.extraction_log.slice(0, 3).join(" | ")}</div>
      )}

      <div className="split">
        <section className="findings">
          <div className="filters">
            {DECISIONS.map((d) => (
              <button key={d} className={`chip chip-${d} ${dec[d] ? "on" : ""}`} onClick={() => setDec({ ...dec, [d]: !dec[d] })}>
                {d}
              </button>
            ))}
            <span className="filters-sep" />
            {CHECKS.map((k) => (
              <button key={k} className={`chip ${chk[k] ? "on" : ""}`} onClick={() => setChk({ ...chk, [k]: !chk[k] })}>
                {CHECK_LABEL[k]}
              </button>
            ))}
          </div>
          <div className="finding-list">
            {shown.length === 0 && <div className="muted pad">Nothing matches these filters.</div>}
            {shown.map((x) => {
              const idx = findings.indexOf(x);
              return (
                <button key={idx} className={`finding sev-${x.severity} dec-${x.decision} ${sel === idx ? "active" : ""}`} onClick={() => setSel(idx)}>
                  <div className="finding-top">
                    <span className={`tag tag-${x.decision} mono`}>{x.decision}</span>
                    <span className="mono rule-id">{x.rule_id}</span>
                    <span className="sev mono">{x.severity}</span>
                    <span className="pages mono">{x.pages.length ? `p.${x.pages.join(",")}` : ""}</span>
                  </div>
                  <div className="finding-title">{x.title}</div>
                  <div className="finding-msg">{x.message}</div>
                </button>
              );
            })}
          </div>
        </section>

        <section className="detail">
          {f ? (
            <>
              <div className="rule-card">
                <div className="rule-card-top">
                  <span className={`tag tag-${f.decision} mono`}>{f.decision}</span>
                  <span className="mono">{f.rule_id}</span>
                  <span className={`verified mono ${f.source.verified ? "yes" : "no"}`}>
                    {f.source.verified ? "rule verified" : "rule NOT verified by an engineer"}
                  </span>
                </div>
                <h3>{f.title}</h3>
                <div className="cite mono">
                  {f.source.code} / {f.source.edition} / {f.source.clause}
                </div>
                <div className="outcome">{OUTCOME_LABEL[f.outcome] || f.outcome}</div>
                <p className="msg">{f.message}</p>
                {f.request && (
                  <div className="request">
                    <span className="mono">ASK FOR</span> {f.request}
                  </div>
                )}
                <div className="kv-grid">
                  <div>
                    <div className="section-label mono">DPR STATES</div>
                    <KV obj={f.values} />
                  </div>
                  <div>
                    <div className="section-label mono">RECOMPUTED / REQUIRED</div>
                    <KV obj={f.expected} />
                  </div>
                </div>
                <div className="score mono">
                  score {f.score === null || f.score === undefined ? "-" : f.score.toFixed(5)}
                  {f.thresholds && f.thresholds.source
                    ? `  /  pass <= ${f.thresholds.lo}  flag > ${f.thresholds.hi}  (${f.thresholds.source})`
                    : ""}
                </div>
              </div>
              <div className="viewer">
                {page ? (
                  pdfBlob ? (
                    <iframe key={`${id}-${page}`} title="source page" src={`${pdfBlob}#page=${page}`} />
                  ) : (
                    <div className="viewer-empty muted">No PDF stored for this review.</div>
                  )
                ) : (
                  <div className="viewer-empty muted">
                    {f.pages.length ? "" : "This finding has no source page."}
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="viewer-empty muted">Select a finding to see the rule and the source page.</div>
          )}
        </section>
      </div>
    </div>
  );
}
