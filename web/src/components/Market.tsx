import { useEffect, useState } from "react";
import { ApiError, api, fmtDate, post, serverConfig } from "../api";

export type Row = { id: string; measure: string; label: string; value: number; community: number };
export type Point = { text: string; rows: string[] };

const fmt = (v: number) => (Number.isInteger(v) ? v.toLocaleString("en-GB") : v.toLocaleString("en-GB", { maximumFractionDigits: 2 }));

/** Points, each followed by the fact-sheet rows it cites: every number in a point is in one of those rows. */
export function CitedPoints({ points, rows }: { points: Point[]; rows: Record<string, Row> }) {
  return (
    <ol className="market-points">
      {points.map((p, i) => (
        <li key={i}>
          <div>{p.text}</div>
          <ul className="market-rows" aria-label="Sources">
            {p.rows.filter((r) => rows[r]).map((r) => (
              <li key={r}><span className="mono">{r}</span> {rows[r].measure} · {rows[r].label}: <strong>{fmt(rows[r].value)}</strong></li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}

type Card = { id: number; points: Point[]; rows: Record<string, Row>; dropped: number; status: string; reason: string | null; created_at: string };

/** The Market Analyst's card on a tender page. It informs only: no verdict on this tender reads it. */
export function MarketCard({ tenderId }: { tenderId: number | string }) {
  const [enabled, setEnabled] = useState(false);
  const [card, setCard] = useState<Card | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    serverConfig().then((c) => {
      if (!live || !c.market) return;
      setEnabled(true);
      api<Card>(`/tenders/${tenderId}/market-card`).then((d) => live && setCard(d), (e) => {
        if (live && !(e instanceof ApiError && e.status === 404)) setError(e.message);
      });
    });
    return () => { live = false; };
  }, [tenderId]);
  if (!enabled) return null;
  const make = async () => {
    setBusy(true); setError(null);
    try { setCard(await post<Card>(`/tenders/${tenderId}/market-card`, {})); }
    catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <section className="card market-card" aria-label="Market context">
      <header className="card-head"><h2>Market context</h2><span className="card-note">from public award notices · does not change any verdict</span></header>
      <div>
        {error && <div className="small" role="alert">{error}</div>}
        {card && card.points.length > 0 && <CitedPoints points={card.points} rows={card.rows} />}
        {card && card.status !== "ok" && <p className="small">The Market Analyst did not finish{card.reason ? `: ${card.reason}` : ""}. Nothing was guessed.</p>}
        {card && card.status === "ok" && card.points.length === 0 && <p className="small muted">No market points could be backed by the public fact sheets for this tender.</p>}
        {card && <p className="small muted">Written {fmtDate(card.created_at)}.{card.dropped > 0 ? ` ${card.dropped} point${card.dropped === 1 ? " was" : "s were"} left out because a number was not in the cited fact sheet.` : ""}</p>}
        <div className="actions"><button className="btn sm" disabled={busy} onClick={make}>{busy ? "Writing…" : card ? "Refresh" : "Show market context"}</button></div>
      </div>
    </section>
  );
}
