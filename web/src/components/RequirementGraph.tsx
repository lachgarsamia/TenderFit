import { useState } from "react";
import { api, fmtDate } from "../api";

type Attrs = { label?: string; quantity?: number; unit?: string; comparator?: string; code?: string; date?: string; [k: string]: unknown };
type Step = { version_id: number; release_id: string; published_at: string; edge_id: number; value: Attrs; quote: string;
  status: string; tier: string; supersedes: number | null };
type Link = { id: number; type: string; from: number; to: number; status: string; tier: string; failed_check: string | null;
  quote: string; entailment?: number | null; source: Attrs; target: Attrs };
export type RequirementKg = { requirement_id: number; timeline: Step[]; neighbourhood: Link[]; start?: number[] };

const COMPARATOR: Record<string, string> = { "<=": "at most", ">=": "at least", "<": "under", ">": "over", "=": "exactly" };

export function valueOf(a: Attrs): string {
  if (a.quantity != null) return [a.comparator ? COMPARATOR[a.comparator] ?? a.comparator : null, a.quantity, a.unit].filter((x) => x != null).join(" ");
  return a.code ?? a.label ?? "unnamed";
}

/** Rows of the timeline that are a different value from the row before: the amendments that changed this requirement. */
export function changes(timeline: Step[]): Set<number> {
  const out = new Set<number>();
  timeline.forEach((s, i) => { if (i > 0 && valueOf(s.value) !== valueOf(timeline[i - 1].value)) out.add(i); });
  return out;
}

/** Hop level of each node from the requirement's own nodes (0), over edges in either direction, at most 2. */
export function levels(links: Link[], start: number[]): Map<number, number> {
  const level = new Map<number, number>();
  const seeds = start.length ? start : links.slice(0, 1).map((l) => l.from);
  seeds.forEach((n) => level.set(n, 0));
  for (let hop = 1; hop <= 2; hop++) {
    for (const l of links) {
      const [a, b] = [level.get(l.from), level.get(l.to)];
      if (a === hop - 1 && b === undefined) level.set(l.to, hop);
      else if (b === hop - 1 && a === undefined) level.set(l.from, hop);
    }
  }
  for (const l of links) for (const n of [l.from, l.to]) if (!level.has(n)) level.set(n, 2);
  return level;
}

export const edgeClass = (l: { tier: string; status: string }) =>
  l.tier === "deterministic" ? "kg-edge det" : l.status === "verified" ? "kg-edge ok" : "kg-edge unverified";

const short = (s: string, n = 24) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function Timeline({ steps }: { steps: Step[] }) {
  const changed = changes(steps);
  const gap = 120, pad = 70, w = Math.max(320, pad * 2 + gap * (steps.length - 1)), y = 46;
  return (
    <div className="kg-scroll">
      <svg className="kg-timeline-svg" viewBox={`0 0 ${w} 96`} width={w} height={96} role="img"
        aria-label={`Value across ${steps.length} notice version${steps.length === 1 ? "" : "s"}`}>
        <line x1={pad} x2={w - pad} y1={y} y2={y} className="kg-axis" />
        {steps.map((s, i) => {
          const x = steps.length === 1 ? w / 2 : pad + i * gap;
          return (
            <g key={`${s.version_id}-${s.edge_id}`} tabIndex={0} className={`kg-point${changed.has(i) ? " changed" : ""}${s.status !== "verified" ? " unverified" : ""}`}>
              <title>{`"${s.quote}"${s.status !== "verified" ? " (unverified, not used)" : ""}`}</title>
              <text x={x} y={y - 14} textAnchor="middle" className="kg-value">{short(valueOf(s.value), 18)}</text>
              <circle cx={x} cy={y} r={changed.has(i) ? 7 : 5} />
              <text x={x} y={y + 24} textAnchor="middle" className="kg-meta">{short(s.release_id, 18)}</text>
              <text x={x} y={y + 38} textAnchor="middle" className="kg-meta">{fmtDate(s.published_at, false)}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function EvidenceGraph({ links, start }: { links: Link[]; start: number[] }) {
  const level = levels(links, start);
  const label = new Map<number, string>();
  for (const l of links) { label.set(l.from, l.source.label ?? valueOf(l.source)); label.set(l.to, valueOf(l.target)); }
  const columns = [0, 1, 2].map((c) => [...level].filter(([, v]) => v === c).map(([k]) => k).sort((a, b) => a - b));
  const rowH = 44, w = 600, h = Math.max(...columns.map((c) => c.length), 1) * rowH + 20;
  const pos = new Map<number, { x: number; y: number }>();
  columns.forEach((col, c) => col.forEach((n, i) => pos.set(n, { x: 90 + c * 210, y: 20 + rowH / 2 + i * rowH + (h - 20 - col.length * rowH) / 2 })));
  return (
    <div className="kg-scroll">
      <svg className="kg-graph-svg" viewBox={`0 0 ${w} ${h}`} width={w} height={h} role="img" aria-label="Linked facts within two steps">
        <defs><marker id="kg-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0,0 L8,4 L0,8 z" className="kg-arrowhead" /></marker></defs>
        {links.map((l) => {
          const a = pos.get(l.from)!, b = pos.get(l.to)!;
          return <g key={l.id} className={edgeClass(l)}>
            <title>{`${l.type.toLowerCase().replace(/_/g, " ")}: "${l.quote}"${l.status !== "verified" ? ` (unverified: ${l.failed_check})` : ""}${l.entailment != null ? ` · entailment ${l.entailment}` : ""}`}</title>
            <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} markerEnd="url(#kg-arrow)" />
          </g>;
        })}
        {[...pos].map(([n, p]) => <g key={n} className={`kg-node${level.get(n) === 0 ? " start" : ""}`}>
          <title>{label.get(n)}</title>
          <rect x={p.x - 80} y={p.y - 15} width={160} height={30} rx={8} />
          <text x={p.x} y={p.y + 4} textAnchor="middle">{short(label.get(n) ?? "", 22)}</text>
        </g>)}
      </svg>
    </div>
  );
}

function Badge({ status, tier }: { status: string; tier: string }) {
  return <span className={`kg-badge ${status === "verified" ? "ok" : "warn"}`}>
    {status === "verified" ? "verified" : "unverified, not used"}{tier === "deterministic" ? " · cross-reference" : ""}
  </span>;
}

/** The requirement's history in the knowledge graph. Loaded on open; the graph is an experimental arm, so it is often empty. */
export function RequirementGraph({ requirementId }: { requirementId: number }) {
  const [data, setData] = useState<RequirementKg | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = (open: boolean) => {
    if (!open || data || error) return;
    api<RequirementKg>(`/requirements/${requirementId}/kg`).then(setData, (e) => setError(e.message));
  };
  const changed = data ? changes(data.timeline) : new Set<number>();
  return (
    <details className="more kg" onToggle={(e) => load((e.target as HTMLDetailsElement).open)}>
      <summary>Knowledge graph: history and linked facts</summary>
      {error && <div className="small">Could not load the graph: {error}</div>}
      {!data && !error && <div className="small">Loading…</div>}
      {data && !data.timeline.length && !data.neighbourhood.length &&
        <div className="small">No graph edges for this requirement. The graph is built only when the experimental graph arm runs.</div>}
      {data && data.timeline.length > 0 && <>
        <div className="label">Across notice versions</div>
        <Timeline steps={data.timeline} />
        <p className="small muted">Larger, amber points are versions where the value changed. Hover or focus a point for the quoted wording.</p>
        <details className="kg-list"><summary>Timeline as a list</summary>
          <ol className="kg-timeline">{data.timeline.map((s, i) => <li key={`${s.version_id}-${s.edge_id}`} className={changed.has(i) ? "changed" : ""}>
            <div><strong>{valueOf(s.value)}</strong>{changed.has(i) && <span className="kg-badge warn">changed</span>} <Badge status={s.status} tier={s.tier} /></div>
            <div className="small muted">{s.release_id} · {fmtDate(s.published_at, false)} · "{s.quote}"</div>
          </li>)}</ol>
        </details>
      </>}
      {data && data.neighbourhood.length > 0 && <>
        <div className="label">Linked within two steps</div>
        <EvidenceGraph links={data.neighbourhood} start={data.start ?? []} />
        <div className="kg-legend small muted"><span className="kg-key ok" /> verified <span className="kg-key unverified" /> unverified, not used
          <span className="kg-key det" /> cross-reference</div>
        <details className="kg-list"><summary>Links as a list</summary>
          <ul className="kg-links">{data.neighbourhood.map((e) => <li key={e.id}>
            <div>{e.source.label ?? valueOf(e.source)} <span className="muted">{e.type.toLowerCase().replace(/_/g, " ")}</span> {valueOf(e.target)} <Badge status={e.status} tier={e.tier} /></div>
            <div className="small muted">"{e.quote}"{e.failed_check ? ` · failed check: ${e.failed_check}` : ""}</div>
          </li>)}</ul>
        </details>
      </>}
    </details>
  );
}
