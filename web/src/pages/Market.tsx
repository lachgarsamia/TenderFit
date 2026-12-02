import { useEffect, useState } from "react";
import { usePageTitle } from "../App";
import { api, post } from "../api";
import { CitedPoints, Point, Row } from "../components/Market";
import { Card, Empty, ErrorNote, Skeleton } from "../components/ui";

type Preset = { id: string; question: string };
type Answer = { question: string; answer: Point[]; rows: Record<string, Row>; dropped: number; mode: string; communities: number[] };

/** Questions about the public UK procurement market, answered from fact sheets computed in SQL. Every number cites a row. */
export default function Market() {
  usePageTitle("Market");
  const [presets, setPresets] = useState<Preset[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<{ presets: Preset[] }>("/market/presets").then((p) => setPresets(p.presets), (e) => setError(e.message)); }, []);
  const ask = async (q: string) => {
    setQuestion(q); setBusy(true); setError(null); setAnswer(null);
    try { setAnswer(await post<Answer>("/market/ask", { question: q })); } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <>
      <div className="page-head"><div><h1>Market</h1>
        <div className="meta"><span>Built from public award notices. It informs your view of a market; it never changes a verdict.</span></div></div></div>
      <ErrorNote error={error} />
      <Card title="Ask about the market">
        {!presets && !error ? <Skeleton lines={3} /> : <>
          <div className="preset-list">
            {(presets ?? []).map((p) => <button key={p.id} className="btn sm" disabled={busy} onClick={() => ask(p.question)}>{p.question}</button>)}
          </div>
          <form className="market-ask" onSubmit={(e) => { e.preventDefault(); if (question.trim().length >= 3) ask(question.trim()); }}>
            <label htmlFor="market-q" className="sr-only">Your question</label>
            <input id="market-q" value={question} maxLength={500} placeholder="Or ask your own question" onChange={(e) => setQuestion(e.target.value)} />
            <button className="btn primary sm" disabled={busy || question.trim().length < 3}>{busy ? "Asking…" : "Ask"}</button>
          </form>
        </>}
      </Card>
      {busy && <Card><Skeleton lines={4} /></Card>}
      {answer && <Card title="Answer" note={answer.mode === "fact_sheets" ? "fact sheets only" : `${answer.communities.length} groups read`}>
        {answer.answer.length === 0 ? <Empty title="No answer could be backed by the fact sheets">Try a narrower question.</Empty>
          : <CitedPoints points={answer.answer} rows={answer.rows} />}
        {answer.dropped > 0 && <p className="small muted">{answer.dropped} point{answer.dropped === 1 ? " was" : "s were"} left out because a number was not in a cited fact-sheet row.</p>}
      </Card>}
    </>
  );
}
