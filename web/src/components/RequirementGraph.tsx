import { useState } from "react";
import { api, fmtDate } from "../api";

type Attrs = { label?: string; quantity?: number; unit?: string; comparator?: string; code?: string; [k: string]: unknown };
type Step = { version_id: number; release_id: string; published_at: string; edge_id: number; value: Attrs; quote: string;
  status: string; tier: string; supersedes: number | null };
type Link = { id: number; type: string; status: string; tier: string; failed_check: string | null; quote: string; source: Attrs; target: Attrs };
export type RequirementKg = { requirement_id: number; timeline: Step[]; neighbourhood: Link[] };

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
        <ol className="kg-timeline">{data.timeline.map((s, i) => <li key={`${s.version_id}-${s.edge_id}`} className={changed.has(i) ? "changed" : ""}>
          <div><strong>{valueOf(s.value)}</strong>{changed.has(i) && <span className="kg-badge warn">changed</span>} <Badge status={s.status} tier={s.tier} /></div>
          <div className="small muted">{s.release_id} · {fmtDate(s.published_at, false)} · "{s.quote}"</div>
        </li>)}</ol>
      </>}
      {data && data.neighbourhood.length > 0 && <>
        <div className="label">Linked within two steps</div>
        <ul className="kg-links">{data.neighbourhood.map((e) => <li key={e.id}>
          <div>{e.source.label ?? valueOf(e.source)} <span className="muted">{e.type.toLowerCase().replace(/_/g, " ")}</span> {valueOf(e.target)} <Badge status={e.status} tier={e.tier} /></div>
          <div className="small muted">"{e.quote}"{e.failed_check ? ` · failed check: ${e.failed_check}` : ""}</div>
        </li>)}</ul>
      </>}
    </details>
  );
}
