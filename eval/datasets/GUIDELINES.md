# TenderBench annotation protocol

Freeze original source files, URLs, retrieval dates, licences and hashes. A notice alone is not a complete pack. Record missing documents explicitly. Use fictional suppliers or consented data, and retain supplier evidence with each case.

Two annotators independently label ten complete packs. Preserve separate files and identities. Align requirement IDs before running `python -m tenderfit.eval kappa a/gold.json b/gold.json`. Record disagreements, adjudicator, date and rationale; never silently replace human labels with model answers. Verdict agreement target is kappa >= .7. The current CLI computes verdict kappa only; obligation/hops reporting remains pending.

- **Met:** current evidence satisfies all mandatory parts.
- **Not met:** current, explicit evidence contradicts a requirement.
- **Needs confirmation:** support exists but proof, validity, equivalence or interpretation requires confirmation.
- **Unknown:** insufficient information. Absence is not evidence of failure.
- **Evidence passages:** include every necessary passage, with exact filename, page and source phrase.
- **Hops:** 0 for own passage; 1 for one explicit reference; 2 for a further definition/reference.
- **KG edges:** label the relation and both endpoint identities, not merely co-occurrence.
- **Profile actions:** separate measured costs from estimates, record units, source and feasibility assumptions.

No human annotations or agreement measurements have been produced by this implementation.
