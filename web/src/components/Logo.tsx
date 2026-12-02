import "./logo.css";

/** Shared TF monogram: connected letterforms, evidence nodes and a document corner. */
export function Logo() {
  return <span className="tf-logo">
    <img className="tf-logo-symbol" src="/tenderfit-mark.svg" alt="" width="40" height="40" aria-hidden="true" />
    <span className="tf-logo-word">Tender<span className="tf-logo-fit">Fit</span></span>
  </span>;
}
