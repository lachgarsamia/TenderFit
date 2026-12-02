import { useId } from "react";

export type Segment = { label: string; count: number; tone: string };
const OUTCOMES = [
  { key: "met", label: "Met", tone: "positive", symbol: "✓" },
  { key: "needs_confirmation", label: "To confirm", tone: "caution", symbol: "!" },
  { key: "not_met", label: "Not met", tone: "negative", symbol: "×" },
  { key: "unknown", label: "Unknown", tone: "neutral", symbol: "?" },
  { key: "needs_model", label: "Needs reading", tone: "reading", symbol: "…" },
];
export function outcomeSegments(statuses: (string | null | undefined)[]): Segment[] {
  return OUTCOMES.map(o => ({ label: o.label, tone: o.tone, count: statuses.filter(s => (OUTCOMES.some(v => v.key === s) ? s : "unknown") === o.key).length }));
}

/** Counts only: no confidence or probability is inferred from a verdict mix. */
export function Distribution({ segments, label, compact = false }: { segments: Segment[]; label: string; compact?: boolean }) {
  const total = segments.reduce((n, s) => n + s.count, 0);
  return <figure className={`distribution ${compact ? "compact" : ""}`}>
    <figcaption>{label}</figcaption>
    <div className="distribution-track" role="img" aria-label={total ? segments.map(s => `${s.count} ${s.label.toLowerCase()}`).join(", ") : "No items to show"}>
      {segments.filter(s => s.count > 0).map(s => <span className={`chart-${s.tone}`} key={s.label} style={{ flex: s.count }} title={`${s.label}: ${s.count}`}>{!compact && s.count / total > .09 ? s.count : ""}</span>)}
    </div>
    <ul className="chart-legend">{segments.map(s => <li key={s.label}><span className={`legend-swatch chart-${s.tone}`} aria-hidden /><span>{s.label}</span><strong>{s.count}</strong></li>)}</ul>
  </figure>;
}

export function CountRing({ segments, label }: { segments: Segment[]; label: string }) {
  const title = useId();
  const total = segments.reduce((n, s) => n + s.count, 0);
  let offset = 0;
  return <div className="count-ring"><svg viewBox="0 0 160 160" role="img" aria-labelledby={title}>
    <title id={title}>{label}: {total}. {segments.map(s => `${s.count} ${s.label}`).join(", ")}</title>
    <circle cx="80" cy="80" r="64" fill="none" stroke="currentColor" strokeWidth="13" opacity=".12" />
    {segments.filter(s => s.count > 0).map(s => {
      const length = s.count / total * 100; const start = offset; offset += length;
      return <circle key={s.label} className={`ring-${s.tone}`} cx="80" cy="80" r="64" fill="none" strokeWidth="13" pathLength="100" strokeDasharray={`${Math.max(0, length - .8)} ${100 - Math.max(0, length - .8)}`} strokeDashoffset={-start} transform="rotate(-90 80 80)" />;
    })}
    <text x="80" y="81" textAnchor="middle" className="ring-number">{total}</text>
    <text x="80" y="103" textAnchor="middle" className="ring-label">{label}</text>
  </svg></div>;
}

type Requirement = { id: number; statement: string; status: string; obligation?: string; override_status?: string | null };
export function RequirementMap({ requirements, selected, onSelect }: { requirements: Requirement[]; selected: number | null; onSelect: (id: number) => void }) {
  const segments = outcomeSegments(requirements.map(r => r.status));
  return <section className="requirement-overview" aria-label="Assessment overview">
    <div className="requirement-chart">
      <div className="section-intro"><h2>Your requirement map</h2><p>One tile per requirement. Select a tile to see the evidence.</p></div>
      <div className="requirement-mosaic">{requirements.map((r, i) => {
        const outcome = OUTCOMES.find(o => o.key === r.status) ?? OUTCOMES[3];
        return <button key={r.id} className={`requirement-cell chart-${outcome.tone}`} aria-label={`Inspect requirement ${i + 1}: ${r.statement}. ${outcome.label}${r.override_status ? ". Human override recorded" : ""}`} aria-pressed={selected === r.id} title={`${r.statement} — ${outcome.label}`} onClick={() => onSelect(r.id)}><span>{i + 1}</span><b aria-hidden>{outcome.symbol}</b></button>;
      })}</div>
      <ul className="chart-legend">{segments.filter(s => s.count > 0).map(s => <li key={s.label}><span className={`legend-swatch chart-${s.tone}`} aria-hidden />{s.label}<strong>{s.count}</strong></li>)}</ul>
      {requirements.length === 0 && <p className="muted">No requirements available yet.</p>}
      <p className="chart-footnote">Recorded verdicts, before human overrides. Counts are not a bid success score.</p>
    </div>
    <div className="decision-guide"><h2>Where to focus</h2>
      <div><span className="guide-symbol negative">×</span><p><strong>{requirements.filter(r => r.status === "not_met" && r.obligation === "mandatory").length} mandatory blockers</strong><span>Review these before deciding to bid.</span></p></div>
      <div><span className="guide-symbol caution">!</span><p><strong>{requirements.filter(r => r.status === "needs_confirmation").length} need confirmation</strong><span>Check the claim or provide supporting evidence.</span></p></div>
      <div><span className="guide-symbol neutral">?</span><p><strong>{requirements.filter(r => !r.status || r.status === "unknown" || r.status === "needs_model").length} unresolved</strong><span>Missing information is not a failed requirement.</span></p></div>
    </div>
  </section>;
}

export function scenarioStatus(status: string | null, baseline: string | null | undefined, how: string | undefined): string | null {
  if (status !== null) return status;
  if (how === "not_affected") return baseline ?? null;
  if (how === "needs_model") return "needs_model";
  return null;
}

export function ScenarioChart({ rows }: { rows: { control_status: string | null; simulated_status: string | null; baseline_status?: string | null; how?: string }[] }) {
  return <section className="scenario-chart" aria-label="Scenario outcome comparison">
    <div className="section-intro"><h2>See what changes</h2><p>Requirement counts in the same scenario, before and after your assumptions.</p></div>
    <Distribution label="Without hypothetical changes" segments={outcomeSegments(rows.map(r => scenarioStatus(r.control_status, r.baseline_status, r.how)))} />
    <Distribution label="With hypothetical changes" segments={outcomeSegments(rows.map(r => scenarioStatus(r.simulated_status, r.baseline_status, r.how)))} />
    <p className="chart-footnote">Hypothetical results only. Untouched requirements retain their recorded assessment verdicts. Unknown and needs-reading results remain unresolved.</p>
  </section>;
}
