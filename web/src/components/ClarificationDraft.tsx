import { useEffect, useState } from "react";
import { ApiError, api, fmtDate, post } from "../api";

type Draft = { id: number; status: "draft" | "blocked" | "failed"; text: string | null; reason: string | null;
  cited: { passage_id: number; document: string; section: string | null; page: number | null } | null;
  clarification_deadline: string | null };

let config: Promise<{ clarifier?: boolean }> | null = null;
/** The server says which experiments are on; asked once per page load. */
export const serverConfig = () => (config ??= api<{ clarifier?: boolean }>("/auth/config").catch(() => ({ clarifier: false })));
export const resetServerConfig = () => { config = null; };

/** A neutral question to the buyer, drafted on request for a person to copy. TenderFit never sends anything. */
export function ClarificationDraft({ verdictId }: { verdictId: number }) {
  const [enabled, setEnabled] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    let live = true;
    serverConfig().then((c) => { if (live) setEnabled(!!c.clarifier); });
    api<Draft>(`/verdicts/${verdictId}/clarification`).then((d) => live && setDraft(d), (e) => {
      if (live && !(e instanceof ApiError && e.status === 404)) setError(e.message);
    });
    return () => { live = false; };
  }, [verdictId]);
  if (!enabled && !draft) return null;
  const make = async () => {
    setBusy(true); setError(null); setCopied(false);
    try { setDraft(await post<Draft>(`/verdicts/${verdictId}/clarification`, {})); }
    catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  const copy = async () => {
    if (!draft?.text) return;
    try { await navigator.clipboard.writeText(draft.text); setCopied(true); } catch { setError("Copy failed: select the text and copy it yourself."); }
  };
  return (
    <div className="ask-box clarification">
      <div className="label">Question to the buyer</div>
      {error && <div className="small" role="alert">{error}</div>}
      {draft?.status === "draft" && <>
        <textarea aria-label="Drafted question" readOnly value={draft.text ?? ""} rows={4} />
        <div className="small muted">
          {draft.cited && <>About {draft.cited.document}{draft.cited.section ? ` · ${draft.cited.section}` : ""}{draft.cited.page ? ` · p.${draft.cited.page}` : ""}. </>}
          {draft.clarification_deadline ? <>Clarification deadline: {fmtDate(draft.clarification_deadline)}. </> : <>No clarification deadline is stated in the notice. </>}
          TenderFit never sends anything: copy it into the buyer's portal yourself.
        </div>
      </>}
      {draft && draft.status !== "draft" && <div className="small">{draft.status === "blocked"
        ? "The draft was withheld because it would have revealed some of your own profile details. Try again, or write the question yourself."
        : `No draft this time: ${draft.reason ?? "the drafter stopped"}.`}</div>}
      <div className="actions" style={{ marginTop: 8 }}>
        {draft?.status === "draft" && <button className="btn primary sm" onClick={copy}>{copied ? "Copied" : "Copy question"}</button>}
        {enabled && <button className="btn sm" disabled={busy} onClick={make}>{busy ? "Drafting…" : draft ? "Draft again" : "Draft a question to the buyer"}</button>}
      </div>
    </div>
  );
}
