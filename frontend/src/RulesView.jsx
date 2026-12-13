import React, { useEffect, useState } from "react";
import { api } from "./api.js";

const ORDER = ["completeness", "arithmetic", "cross_section", "limits"];

export default function RulesView() {
  const [rules, setRules] = useState([]);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.rules().then(setRules).catch((e) => setErr(e.message));
  }, []);

  if (err) return <div className="empty-state"><h2>Could not load rules</h2><p>{err}</p></div>;
  const verified = rules.filter((r) => r.source.verified).length;

  return (
    <div className="bench">
      <header className="review-head">
        <div>
          <div className="eyebrow mono">RULE BASE / {rules.length} RULES / {verified} VERIFIED</div>
          <h1>Every flag cites one of these</h1>
          <div className="sub">
            Rules are data (backend/dpr/rules/*.yaml), versioned by code edition. A DPR is checked against the edition in force on its report date.
            Rules marked unverified have not been checked against the code text by a highway engineer.
          </div>
        </div>
      </header>
      {ORDER.map((chk) => {
        const rs = rules.filter((r) => r.check === chk);
        if (!rs.length) return null;
        return (
          <div key={chk} className="rule-group">
            <div className="section-label mono">{chk.replace("_", "-").toUpperCase()} ({rs.length})</div>
            <table className="grid">
              <thead>
                <tr><th>id</th><th>rule</th><th>source</th><th>edition</th><th>valid</th><th>severity</th><th>status</th></tr>
              </thead>
              <tbody>
                {rs.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.id}</td>
                    <td>{r.title}</td>
                    <td className="mono muted">{r.source.code}: {r.source.clause}</td>
                    <td className="mono">{r.source.edition}</td>
                    <td className="mono muted">{r.valid_from || r.valid_to ? `${r.valid_from || "..."} to ${r.valid_to || "now"}` : "always"}</td>
                    <td className={`mono sevtxt-${r.severity}`}>{r.severity}</td>
                    <td><span className={`verified mono ${r.source.verified ? "yes" : "no"}`}>{r.source.verified ? "verified" : "unverified"}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
