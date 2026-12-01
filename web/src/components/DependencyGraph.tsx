import { useEffect, useId, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { SourceDialog } from "./SourceDialog";
import { Card, ErrorNote, Skeleton } from "./ui";
import "./dependency-graph.css";

export type GraphNode = { id: string; kind: string; label: string; detail: string; status?: string; passage_id?: number };
export type GraphEdge = { source: string; target: string; label: string };
export type GraphData = { lot_id: number; assessment_id: number | null; version_id: number | null;
  on_current_version: boolean; truncated: boolean; nodes: GraphNode[]; edges: GraphEdge[] };
const kinds: Record<string, string> = { lot: "Lot", requirement: "Requirement", fact: "Company fact", field: "Tender field", passage: "Source passage", document: "Document" };

/** Follow outgoing dependency links, with a visited set so reference cycles terminate. */
export function dependencies(root: string, edges: GraphEdge[]): Set<string> {
  const adjacency = new Map<string, string[]>();
  for (const edge of edges) {
    const neighbours = adjacency.get(edge.source) ?? [];
    neighbours.push(edge.target); adjacency.set(edge.source, neighbours);
  }
  const seen = new Set([root]);
  const queue = [root];
  for (let i = 0; i < queue.length; i++) for (const target of adjacency.get(queue[i]) ?? []) {
    if (!seen.has(target)) { seen.add(target); queue.push(target); }
  }
  return seen;
}

export function GraphView({ data }: { data: GraphData }) {
  const marker = useId().replace(/:/g, "");
  const [selected, setSelected] = useState(data.nodes.find(n => n.kind === "requirement")?.id ?? data.nodes[0]?.id);
  const [all, setAll] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [source, setSource] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const selectedNode = data.nodes.find(n => n.id === selected);
  const reached = dependencies(selected, data.edges);
  // Include direct incoming connections to reveal requirements sharing the selected fact/source.
  for (const e of data.edges) if (e.target === selected) reached.add(e.source);
  const nodes = data.nodes.filter(n => all || reached.has(n.id));
  const shown = new Set(nodes.map(n => n.id));
  const edges = data.edges.filter(e => shown.has(e.source) && shown.has(e.target));
  const columns = ["lot", "requirement", "input", "document"];
  const column = (n: GraphNode) => n.kind === "lot" ? 0 : n.kind === "requirement" ? 1 : n.kind === "document" ? 3 : 2;
  const counts = [0, 0, 0, 0];
  const positions = new Map(nodes.map(n => { const c = column(n); return [n.id, { x: c * 290 + 20, y: counts[c]++ * 108 + 55 }]; }));
  const height = Math.max(300, Math.max(...counts) * 108 + 70);
  const links = data.edges.filter(e => e.source === selected || e.target === selected);
  const label = (id: string) => data.nodes.find(n => n.id === id)?.label ?? id;
  return <>
    <div className="dg-toolbar">
      <label>Find a node<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search requirements, facts, sources…" /></label>
      <label>Choose a node<select aria-label="Choose a node" value={selected} onChange={e => setSelected(e.target.value)}>
        {data.nodes.filter(n => n.id === selected || n.label.toLowerCase().includes(query.toLowerCase())).map(n =>
          <option key={n.id} value={n.id}>{kinds[n.kind]}: {n.label}</option>)}
      </select></label>
      <label className="dg-check"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />Show all connections</label>
    </div>
    <div className="dg-legend">{Object.entries(kinds).map(([kind, name]) => <span key={kind}><i className={`dg-dot dg-${kind}`} />{name}</span>)}</div>
    <div className="dg-controls">
      <span>{nodes.length} of {data.nodes.length} nodes · {edges.length} connections</span>
      <div><button className="btn ghost sm" aria-label="Zoom out" disabled={zoom <= .5} onClick={() => setZoom(z => Math.max(.5, z - .25))}>−</button>
        <button className="btn ghost sm" onClick={() => setZoom(1)} aria-label="Reset graph zoom">{Math.round(zoom * 100)}%</button>
        <button className="btn ghost sm" aria-label="Zoom in" disabled={zoom >= 1.5} onClick={() => setZoom(z => Math.min(1.5, z + .25))}>+</button></div>
    </div>
    <div className="dg-canvas" tabIndex={0} role="region" aria-label="Dependency graph. Scroll to explore; choose a node to inspect its connections.">
      <svg width={1160 * zoom} height={height * zoom} viewBox={`0 0 1160 ${height}`} role="group" aria-label="Opportunity dependency graph">
        <defs><marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#72849b" /></marker></defs>
        {columns.map((c, i) => <text key={c} x={i * 290 + 20} y="28" className="dg-column">{["LOT", "REQUIREMENTS", "FACTS & SOURCES", "DOCUMENTS"][i]}</text>)}
        {edges.map((e, i) => {
          const a = positions.get(e.source)!, b = positions.get(e.target)!;
          const same = a.x === b.x;
          const startX = a.x + 230, endX = same ? b.x + 230 : b.x;
          const bend = same ? startX + 45 : (startX + endX) / 2;
          return <g key={`${e.source}-${e.target}-${e.label}`} className="dg-edge">
            <path d={`M${startX},${a.y + 36} C${bend},${a.y + 36} ${bend},${b.y + 36} ${endX},${b.y + 36}`} markerEnd={`url(#${marker})`} />
            <title>{label(e.source)} → {e.label} → {label(e.target)}</title>
            {(!all || links.includes(e)) && !same && <text x={bend} y={(a.y + b.y) / 2 + 29 + (i % 2) * 11} textAnchor="middle">{e.label}</text>}
          </g>;
        })}
        {nodes.map(n => { const p = positions.get(n.id)!; return <g key={n.id} transform={`translate(${p.x},${p.y})`}
          className={`dg-node dg-${n.kind}${n.id === selected ? " selected" : ""}`} role="button" tabIndex={0}
          aria-pressed={n.id === selected} aria-label={`${kinds[n.kind]}: ${n.label}`}
          onClick={() => setSelected(n.id)} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelected(n.id); } }}>
          <title>{n.label}{n.status ? ` — ${n.status.replaceAll("_", " ")}` : ""}</title>
          <rect width="230" height="76" rx="12" />
          <text x="14" y="20" className="dg-type">{kinds[n.kind]}{n.status ? ` · ${n.status.replaceAll("_", " ")}` : ""}</text>
          <text x="14" y="42">{n.label.length > 29 ? `${n.label.slice(0, 28)}…` : n.label}</text>
          <text x="14" y="61" className="dg-hint">Select to inspect connections</text>
        </g>; })}
      </svg>
    </div>
    {selectedNode && <div className="dg-detail" aria-live="polite">
      <span className="label">{kinds[selectedNode.kind]}</span><h3>{selectedNode.label}</h3>
      {selectedNode.status && <p>Recorded result: <strong>{selectedNode.status.replaceAll("_", " ")}</strong></p>}
      <p className="dg-detail-text">{selectedNode.detail || "This node groups recorded connections."}</p>
      {selectedNode.passage_id && <button className="btn ghost sm" onClick={() => setSource(selectedNode.passage_id!)}>Read source passage</button>}
      <h4>Direct connections ({links.length})</h4>
      {links.length ? <ul>{links.map((e, i) => <li key={i}>
        {e.source === selected ? <><strong>{e.label}</strong> <button className="dg-link" onClick={() => setSelected(e.target)}>{label(e.target)}</button></> :
          <><button className="dg-link" onClick={() => setSelected(e.source)}>{label(e.source)}</button> <strong>{e.label}</strong> this node</>}
      </li>)}</ul> : <p>No recorded connections for this node.</p>}
    </div>}
    {source !== null && <SourceDialog source={{ passage_id: source }} onClose={() => setSource(null)} />}
  </>;
}

function LotGraph({ lotId }: { lotId: number }) {
  const [data, setData] = useState<GraphData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setData(null); setError(null);
    api<GraphData>(`/lots/${lotId}/graph`).then(d => { if (active) setData(d); }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [lotId, attempt]);
  if (error) return <><ErrorNote error={error} /><button className="btn ghost sm" onClick={() => setAttempt(a => a + 1)}>Retry graph</button></>;
  if (!data) return <Skeleton lines={4} />;
  if (!data.assessment_id || !data.nodes.some(n => n.kind === "requirement")) return <p>No assessed requirements to connect yet. <Link to={`/lots/${lotId}`}>Open this lot and run an assessment</Link>.</p>;
  return <>
    <p className="small muted">Assessment #{data.assessment_id} · recorded dependencies. Company fact labels and evidence status reflect the current profile.</p>
    {!data.on_current_version && <p className="warn-text">This assessment uses an older notice version. Reassess the lot to see connections for the latest version.</p>}
    {data.truncated && <p className="warn-text">Large assessment: this graph shows at most 100 requirements and 2,000 dependency records. It is not the complete graph.</p>}
    <GraphView key={data.assessment_id} data={data} />
  </>;
}

export function DependencyGraph({ lots, profileId }: { lots: { id: number; lot_no: string; title?: string }[]; profileId: number }) {
  const [lotId, setLotId] = useState(lots[0]?.id);
  if (!lots.length) return null;
  return <Card title="Connections & dependencies" className="dependency-graph">
    <p>See how requirements connect to company facts and tender sources. Arrows point from an item to what it uses or refers to. Connections show recorded relationships, not proof that a requirement is met.</p>
    <label className="dg-lot-select">Lot to explore<select aria-label="Lot to explore" value={lotId} onChange={e => setLotId(Number(e.target.value))}>
      {lots.map(l => <option key={l.id} value={l.id}>Lot {l.lot_no}{l.title ? ` · ${l.title}` : ""}</option>)}
    </select></label>
    <LotGraph key={`${profileId}:${lotId}`} lotId={lotId} />
  </Card>;
}
