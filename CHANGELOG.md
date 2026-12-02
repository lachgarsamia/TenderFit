# Changelog

Changes on `release-hardening` compared with `main` at `2b0bce3`. Nothing here has been released.

## Breaking

- **Every route except `/health` moved under `/v1` and needs a signed-in session.** See [docs/API_MIGRATION.md](docs/API_MIGRATION.md).
- **The supplier comes from the session.** `profile_id` and `user` are gone from every request.
- **Upgraded databases have no accounts.** Nobody can read an existing profile until an operator runs `python -m tenderfit.auth grant`.
- **`replay` no longer truncates anything.** The old behaviour needs `--destructive-rebuild --confirm-database NAME`.
- **Document status gains `partial`.** A scanned PDF with a text cover page used to count as read.

## Added

- Accounts: Argon2id passwords, hashed session tokens in an HttpOnly cookie, per-supplier membership, a sign-in lockout, a required `X-TenderFit` header on state-changing requests, and optional sign-up (off by default).
- Operator commands: `python -m tenderfit.auth create-user | grant | list-unowned`.
- Supplier onboarding: create and edit a supplier, add and correct facts, set expiry dates, with sign-in screens in the web app.
- Page-level PDF status (`text`, `needs_ocr`, `blank`). No OCR is performed.
- Frontend tests (Vitest, Testing Library), `docs/openapi.json` with a test that keeps it current, `scripts/secret_scan.sh`, `scripts/export_openapi.py`.
- Assessment work from the previous iteration, also not on `main`: crash-safe lifecycle, retryable amendments, condition decomposition, reference-following retrieval, contradiction detection, evidence checks, per-verdict dependencies, demo, redesigned screens. See `docs/ARCHITECTURE.md`.

## Changed

- CI now runs mypy, a real migration with an idempotence check, fails on any skipped test, runs frontend type checks and tests, and scans the whole Git history. It has **not yet run on GitHub**.
- `mypy` reports 0 errors (333 on `main` with the same settings). `mypy` is now in the dev dependencies.
- `react-router-dom` 6.26.2 to 6.30.6 and `vite` 5.4.10 to 5.4.21, for security advisories. Some advisories remain; see `docs/LIMITATIONS.md`.
- The read-only demo snapshot now signs in as the fictional accounts.

## Fixed

- A caller could read or change any supplier by passing its `profile_id`.
- Assessment jobs could be read by any caller.
- A corrupt evidence upload surfaced as a server error rather than a clear refusal.
- Changing a fact's value kept the old documents counting as proof. They are now detached, and the screen says so.
## Research system completed: remaining spec items (2 December 2026)

Everything below is off by default (a `PipelineConfig` flag or a setting) and tested with scripted models only. No paid model call was made and no labelled data was created.

- **Spec corrections.** A `development` partition is now required to freeze TenderBench; `eval tune-ppr` sweeps PPR damping on it only. The conformal default is alpha = 0.10; alpha = 0.05 is reported infeasible below 19 calibration packs.
- **Knowledge graph (migration 027).** `kg_supersession` records each SUPERSEDES step; `kg_merge_audit` stores merge proposals with accept/reject decisions; same-named documents get stable `#n` labels and an ambiguous reference is left unverified; `kg_entailment` (B6-entail) adds an NLI entailment check to edge verification. The requirement panel draws the timeline and the evidence graph (SVG), with the list kept as a fallback.
- **Orchestrator (migration 028).** With `team_plan` (on in B8) the model proposes a plan; code validates it (every uncertain requirement once, mandatory first, shares within the cap) and falls back to the fixed 2:1 split. With `settings.team_queue` each sub-agent runs as a worker job (`team_dispatch`), in parallel, with a time cap.
- **Gap Strategist.** Optional OR-Tools CP-SAT backend (`settings.gap_solver = "cpsat"`, extra `solver`), plus brute-force, greedy and LLM-only baselines for evaluation.
- **Verifier judge.** `eval verifier-agreement` compares the NLI verifier with an evaluation-only LLM judge (three-way and binary agreement, Cohen's kappa). No serving module imports it.
- **Clarification Drafter (migration 029, `settings.clarifier_enabled`).** Drafts one neutral question for a Needs-confirmation verdict, with its clause and the clarification deadline; a draft that would reveal a private profile value is blocked and never stored. The assessment screen offers a copy button. TenderFit never sends anything.
- **Phase 1c market intelligence (migration 030, `settings.market_enabled`, extra `market`).** Award notices are normalised into `award_record`; a public corpus graph (buyers, suppliers, CPV codes, regions, procurements, requirement patterns from public verified KG edges) is clustered by two-level Leiden with a fixed seed; each community gets an SQL fact sheet and, optionally, a summary that must use only the fact sheet's numbers (regenerated once, else dropped). A lazy-summary build summarises on first use. Map-reduce global search drops every point whose numbers are not in a cited fact-sheet row. A Market screen with three preset questions and a Market Analyst card on the tender page; neither changes a verdict. `python -m tenderfit.market refresh-awards | build [--lazy] | backfill --months N --confirm` (the backfill has not been run).
- **Public benchmarks.** `scripts/public_bench.py` runs ContractNLI, a 500-question MuSiQue subset and GraphRAG-Bench (retrieval only) with local models. Results: `eval/reports/2026-12-02-public.md`.

## Research system: B7, B8, agents and calibration (1 December 2026)

All opt-in and off by default. Tested with scripted models only; nothing has been run against a live model or labelled data.

- **Migrations 024–026:** `agent_run` with a run tree and `agent_step.run_id`; `profile_fact_proposal` with a supplier-scope trigger; `calibration_run`, plus `verdict.confidence` and `confidence_detail`.
- **Retrieval:** Personalized PageRank over verified KG edges (`retrieval/ppr.py`) as a fourth RRF list, arm `B7`; seed linking and merge proposals in `kg/resolve.py`. B6 and B7 carry a verdict only when the edges it read are still current, instead of always recomputing.
- **Agents:** a shared bounded loop (`agents/base.py`) whose tool list is the permission set; the investigator ported onto it. Code-routed orchestrator (`team`), NLI Verifier (`verifier`), arm `B8`. Profile Builder with human accept/reject. Gap Strategist: rule-engine coverage, exact set cover, no-good cuts, read-only simulations.
- **API (experimental):** `POST /assessments/{id}/gap-plan`, `POST /profile/proposals/build` (both off unless enabled), `GET /profile/proposals`, `POST /profile/proposals/{id}/decide`, `GET /assessments/{id}/agent-runs`, `GET /requirements/{id}/kg`.
- **Calibration:** CRC and Learn-then-Test thresholds (`tenderfit/calibration`), self-consistency scoring, the serving-time refusal for a mismatched arm or model, and `python -m tenderfit.calibration`.
- **Evaluation:** `latency_per_lot_s`, citation-faithfulness and attack-success helpers, confidence scores in report items, and the deterministic red-team generator `scripts/make_adversarial.py`.
- **Knowledge graph, deterministic tier:** every regex cross-reference and defined-term link (`passage_edge`) is copied into the KG as a verified `deterministic` edge between Passage nodes (`kg/deterministic.py`), whenever a KG arm runs. Both passages must share one owner, so a public node never names a private upload. These edges are followed only from their source passage, and an unchanged link is extended across versions rather than duplicated.
- **Red team:** `python -m tenderfit.eval redteam CLEAN ADVERSARIAL --configs B5,B8` scores each attack against its clean copy, per arm and attack type, and records which layer stopped it (`eval/redteam.py`). `--ablate-wrapper` runs the same arms with the `untrusted()` wrapper switched off, through an evaluation-only context manager. It is not a setting, so a deployment cannot turn it on.
- **Web:** on each requirement, a "Knowledge graph" panel shows its value across notice versions, marks changes and unverified edges, and lists links within two steps. The Profile page lists facts proposed from your own files, each with its quote, for you to accept, edit and accept, or reject. `/auth/config` now reports whether the profile builder is enabled.
- **Dependencies:** `numpy` and `scipy` are now declared directly. Both were already installed through sentence-transformers.
- **Fixed:** the dependency-graph route was missing from the authentication coverage test.

## Research-system foundation (1 December 2026)

- Added procurement-level split validation, frozen dataset hashes, explicit split selection and benchmark intake/preregistration documents.
- Added evidence recall, multi-hop recall, typed-edge PRF, Holm adjustment and explicitly named false-Met denominators. Verdict report intervals resample procurements 10,000 times.
- Fixed wall-clock-dependent verification of fictional seed evidence using its authored reference date; real uploads retain current-date validation.
- Validation: 12 pure benchmark/metric tests and 35 database-backed evaluation/profile/soundness regressions passed. No human labels, paid evaluations or statistical guarantees are claimed.

- Added opt-in B6 temporal KG extraction, typed/value/source checks, scoped historical queries, unchanged-content reuse, and two-hop evidence retrieval. Research UI and comparative evaluation remain pending.
