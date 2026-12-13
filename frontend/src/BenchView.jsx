import React, { useEffect, useState } from "react";
import { api } from "./api.js";

const pct = (x) => (x === null || x === undefined ? "-" : `${(x * 100).toFixed(1)}%`);

function Bar({ v }) {
  const w = v === null || v === undefined ? 0 : Math.round(v * 100);
  return (
    <div className="bar">
      <div style={{ width: `${w}%` }} />
    </div>
  );
}

export default function BenchView() {
  const [rep, setRep] = useState(null);
  const [err, setErr] = useState("");
  const [which, setWhich] = useState("test_with_rule_tolerances");

  useEffect(() => {
    api.bench().then(setRep).catch((e) => setErr(e.message));
  }, []);

  if (err)
    return (
      <div className="empty-state">
        <h2>No benchmark yet</h2>
        <p>Build the seeded-fault corpus and score the checker:</p>
        <pre className="code">{`cd backend
python -m dpr.cli corpus
python -m dpr.cli bench`}</pre>
      </div>
    );
  if (!rep) return <div className="empty-state mono">Loading...</div>;

  const ev = rep[which];
  const checks = Object.entries(ev.per_check).sort();
  const impls = Object.entries(ev.per_impl).sort((a, b) => a[1].check.localeCompare(b[1].check) || a[0].localeCompare(b[0]));
  const faults = Object.entries(ev.per_fault).sort();
  const cal = rep.calibration;

  return (
    <div className="bench">
      <header className="review-head">
        <div>
          <div className="eyebrow mono">DPR-BENCH / MODE {rep.mode.toUpperCase()} / {rep.created.slice(0, 10)}</div>
          <h1>Measured, not claimed</h1>
          <div className="sub">{rep.mode_note}</div>
        </div>
        <div className="head-actions">
          <button className={`btn ${which === "test_with_rule_tolerances" ? "btn-primary" : ""}`} onClick={() => setWhich("test_with_rule_tolerances")}>
            Rule tolerances
          </button>
          <button className={`btn ${which === "test_with_calibrated_thresholds" ? "btn-primary" : ""}`} onClick={() => setWhich("test_with_calibrated_thresholds")}>
            Calibrated
          </button>
        </div>
      </header>

      <div className="tally">
        <div className="tally-cell"><b>{rep.n_calib}</b><span>calibration docs</span></div>
        <div className="tally-cell"><b>{ev.n_docs}</b><span>test docs</span></div>
        <div className="tally-cell t-pass"><b>{ev.clean_docs_without_any_flag}/{ev.clean_docs}</b><span>clean docs, zero flags</span></div>
        <div className="tally-cell"><b>{pct(ev.splits.known.recall_flag)}</b><span>recall, known faults ({ev.splits.known.faults})</span></div>
        <div className="tally-cell t-review"><b>{pct(ev.splits.heldout.recall_flag)}</b><span>recall, held-out ({ev.splits.heldout.faults})</span></div>
      </div>
      <div className="warn-strip">
        Held-out faults must be written blind by someone who has not read the checks. The current held-out set is a placeholder, so treat its recall as optimistic.
      </div>

      <div className="section-label mono">VALIDITY MAP (FROM TEST-SPLIT PRECISION / RECALL / FALSE-FLAG RATE)</div>
      <div className="validity">
        {checks.map(([k, s]) => (
          <div key={k} className={`vcell v-${s.validity}`}>
            <div className="vname">{k.replace("_", "-")}</div>
            <div className="vstate mono">{s.validity}</div>
            <div className="vnums mono">P {pct(s.precision)} / R {pct(s.recall)} / FFR {pct(s.false_flag_rate)}</div>
          </div>
        ))}
      </div>

      <div className="two-col">
        <div>
          <div className="section-label mono">RECALL BY FAULT TYPE</div>
          <table className="grid">
            <thead>
              <tr><th>fault</th><th>split</th><th>n</th><th>flag</th><th>review</th><th>miss</th><th>recall</th><th /></tr>
            </thead>
            <tbody>
              {faults.map(([k, p]) => (
                <tr key={k}>
                  <td className="mono">{k}</td>
                  <td className={`mono ${p.split === "heldout" ? "hl" : ""}`}>{p.split}</td>
                  <td className="mono">{p.n}</td>
                  <td className="mono">{p.flag}</td>
                  <td className="mono">{p.review}</td>
                  <td className="mono">{p.missed}</td>
                  <td className="mono">{pct(p.recall_flag)}</td>
                  <td><Bar v={p.recall_flag} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="note">
            Subtle-band faults sit close to the tolerance on purpose. Their misses show where detection stops working.
            {" "}
            {faults
              .filter(([, p]) => p.bands.subtle)
              .map(([k, p]) => `${k}: ${pct(p.bands.subtle.recall_flag)}`)
              .join(" / ")}
          </div>
        </div>
        <div>
          <div className="section-label mono">PER CHECK IMPLEMENTATION</div>
          <table className="grid">
            <thead>
              <tr><th>check</th><th>impl</th><th>P</th><th>R</th><th>FFR</th><th>map</th></tr>
            </thead>
            <tbody>
              {impls.map(([k, s]) => (
                <tr key={k}>
                  <td className="mono muted">{s.check}</td>
                  <td className="mono">{k}</td>
                  <td className="mono">{pct(s.precision)}</td>
                  <td className="mono">{pct(s.recall)}</td>
                  <td className="mono">{pct(s.false_flag_rate)}</td>
                  <td><span className={`vdot v-${s.validity}`} title={s.validity} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="section-label mono" style={{ marginTop: 18 }}>
            CONFORMAL THRESHOLDS (ALPHA {cal.alpha}, PER IMPL {cal.alpha_per_impl ? cal.alpha_per_impl.toFixed(4) : "-"})
          </div>
          <table className="grid">
            <thead>
              <tr><th>impl</th><th>n clean</th><th>n fault</th><th>lo</th><th>hi</th></tr>
            </thead>
            <tbody>
              {Object.entries(cal.impls).sort().map(([k, c]) => (
                <tr key={k}>
                  <td className="mono">{k}</td>
                  <td className="mono">{c.n_clean}</td>
                  <td className="mono">{c.n_fault}</td>
                  <td className="mono">{c.calibrated ? c.lo.toFixed(5) : "-"}</td>
                  <td className="mono">{c.calibrated ? c.hi.toFixed(5) : c.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="note">{cal.domain}</div>
        </div>
      </div>
    </div>
  );
}
