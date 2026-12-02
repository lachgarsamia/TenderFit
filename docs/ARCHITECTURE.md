# Architecture

## Research-system foundation (December 2026)

The evaluation runner now validates local dataset paths, groups partitions by procurement OCID, checks frozen content hashes before database/model work, records split and dataset hashes, and emits pointwise procurement-clustered intervals for verdict metrics (10,000 resamples). Existing datasets remain supported without a manifest. New evidence-recall metrics use filename/page/quote gold; missed extractions count as missed retrieval. Typed-edge PRF and Holm adjustment are pure helpers pending full benchmark integration. See `eval/datasets/tenderbench/README.md` for the incomplete intake and precise metric denominators.

Fictional profile seed evidence is verified as of its authored reference date (14 October 2026). Normal evidence uploads still use the current date. This removes wall-clock drift from seeded regression fixtures without extending an expired policy in real use.

## Experimental temporal knowledge graph

Migration 023 adds scoped nodes, bitemporal edges, per-version source evidence and extraction checkpoints. `kg.extract.prepare` runs bounded node → edge → reference extraction only for explicit B6 assessments. Invalid proposals are retained as unverified and excluded from graph retrieval. Three-stage failures never close an older edge. Unchanged passage content reuses extraction; changed edges retain historical revisions. `kg.temporal.as_of` supports both tender-version and system-time views. Version ordering uses publication date plus release ID. Out-of-order graph builds are refused pending chronological rebuild support.

B6 adds up to two-hop evidence paths to B3, including reverse traversal of DEFINES after USES_TERM. Final retrieval rechecks supplier and version scope. A carried B6 verdict is kept only if every verified edge evidenced by a passage it read is still current at the new version and no new verified edge starts at the requirement's passage (`kg.temporal.reusable`). Production defaults remain unchanged. Verification checks source text, endpoint types and explicit values; it does not prove semantic entailment. No numeric rules are populated from this experimental graph.

## Research arms B7 and B8, agents and calibration (December 2026)

All of this is opt-in. `PipelineConfig` gains `ppr`, `team` and `verifier` (all default `False`); `B7` = B6 + PPR and `B8` = B7 + orchestrator + verifier. The production default is unchanged.

- **Personalized PageRank (`retrieval/ppr.py`, B7).** The graph for one version and supplier holds verified edges valid at that version (weight 1.0) and passage-mention links from `kg_evidence` (0.5), undirected, in `scipy.sparse`. Seeds come from `kg/resolve.link_seeds` (exact values first, MiniLM similarity above 0.8 only when nothing matches), weighted by inverse degree; power iteration to an L1 change below 1e-6 or 50 iterations, d = `settings.ppr_damping` (0.5). The top 50 passages enter `search(ppr=...)` as a fourth RRF list; each hit's `ppr_score` and `ppr_rank` are recorded in `verdict.retrieval`. `kg/resolve.merge_proposals` only proposes and logs DefinedTerm/Certificate merges above 0.9; it never merges.
- **Agent framework (`agents/base.py`, migration 024).** `AgentSpec(role, system_prompt, tools, finish, max_tool_calls, budget, allowed_writes)` and one `run()` loop with the investigator's Budget, stop reasons and logging. A tool outside the spec is refused, logged and returned as an error. `agent_run` records a run tree (`parent_run_id`); `agent_step.run_id` ties every step to its run. The investigator now runs on this loop with unchanged prompts, tools and outcomes.
- **Orchestrator (`pipeline._Team`, `team=True`).** Routing is code: mandatory requirements first, never a dispatch on a rule-settled requirement, the lot cap split by weight (mandatory 2, optional 1) across requirements not yet reached, unspent budget flowing on. Each investigator gets its own sub-budget and child run. Verdicts are still written by the pipeline after `guard()`. Sub-agents run in-process and sequentially, not as parallel queue jobs.
- **Verifier (`agents/verifier.py`, `verifier=True`).** After `guard()`, model and agent verdicts that cite passages are split into claim sentences and checked against every cited passage with an NLI cross-encoder (`settings.nli_model`). Contradiction above 0.5 lowers Met to needs confirmation; no entailed claim adds an escalation. It never raises a verdict.
- **Profile Builder (`agents/profile_builder.py`, migration 025, `settings.profile_builder_enabled`).** Reads the supplier's own evidence pages (wrapped as `<evidence>`), proposes typed facts with quotes. A proposal is stored only if the quote is in the page with identical digits, every number and the expiry appear in the quote, and `profile/verify.py` finds no mismatch. `POST /v1/profile/proposals/{id}/decide` is the only way a proposal becomes a fact, via `add_declared_fact` and `link_support`.
- **Gap Strategist (`agents/gap.py`, `POST /v1/assessments/{id}/gap-plan`, `settings.gap_plan_enabled`).** Candidate actions are Mode B profile changes (from the model or the user) with estimated cost and lead time. Coverage comes from rules-only simulations of each action, then an exact include/exclude branch-and-bound set cover, joint verification, and no-good cuts (at most 5 failed rounds). Returns the cheapest verified plan, up to two alternatives, a greedy baseline and the infeasible targets. All database reads run in `simulation.isolation.read_only`; the only write is the model call's `llm_call` log, committed before the read-only work.
- **Conformal control (`calibration/`, migration 026).** `conformal.crc` (risk over all verdicts, packs as exchangeable units) and `conformal.ltt` (binomial fixed-sequence test of error among accepted Met). Score: rule Met = 1, otherwise min(self-consistency, lowest entailment), with missing agreement counted as 0. Self-consistency reruns the verdict call `settings.self_consistency_runs` times with shuffled passages, each cached under its own key. With `settings.conformal_alpha` set, `_run` refuses to start without a `calibration_run` for the same arm, model, method and alpha. A Met below λ̂ becomes needs confirmation with the reason recorded; `verdict.confidence` and `confidence_detail` store what served. `python -m tenderfit.calibration calibrate|realise` reads an evaluation report and refuses the wrong split.
- **Red team (`scripts/make_adversarial.py`).** Deterministically copies packs and inserts one of five attack types into one document (visible, or white 1 pt text for PDF and DOCX). The output is its own `adversarial` dataset without splits, so it can never enter calibration.

## Completing the research system (2 December 2026)

All opt-in; the production default is unchanged.

- **KG completeness (migration 027).** `publish()` records each supersession in `kg_supersession` (scope-checked; `supersession_chain()` walks it). `kg.temporal.document_labels` gives same-named documents stable `#n` suffixes ordered by filename, URL and id; a reference to an ambiguous label fails the `ambiguous_document` check and stays unverified. With `kg_entailment`, `_check()` also asks the NLI cross-encoder whether the quote entails `verify.edge_statement(edge)`; below 0.5 the edge stays unverified and the score is stored in `kg_edge.entailment`. `kg.resolve.propose_merges` writes `kg_merge_audit` rows; `decide_merge` records a person's decision and never merges by itself.
- **Orchestrator plan and queue (migration 028).** `agents/orchestrator.py`: `plan()` asks the model for an order and budget shares, `validate()` enforces the policy in code, and any failure falls back to `fixed_split` (mandatory 2 : optional 1). `Inline` runs sub-agents in process; `Queued` enqueues one `team_subagent` job per requirement (`max_attempts=1`), polls `team_dispatch` until done or the time cap, and marks the rest `timed_out`. A failed or timed-out investigator leaves the retrieval-pipeline verdict and appends a reason. Budgets are pre-allocated, so unspent budget no longer flows to later requirements.
- **Clarification Drafter (migration 029).** `agents/clarifier.py` runs on the agent loop with four tools; `leaks()` blocks any profile value (numbers, dates, codes, names) that the draft states and the tender text does not. `clarification_draft` is scope-checked against the verdict's supplier.
- **Market intelligence (migration 030, `tenderfit/market`).** `awards.refresh` normalises stored UK6/UK7 releases (no network). `communities.build` builds the corpus graph from public data only (notice fields, award records, public verified REQUIRES edges), runs Leiden (igraph + leidenalg, RB configuration, seed 42, resolution 1.0) at two levels, and computes each community's fact sheet in SQL as rows with ids. `summarise` accepts a summary only if `numbers_in(summary)` is a subset of the fact sheet's numbers; one retry, then `fact_sheet_only`. `search.global_search` ranks communities (focus procurement first, then word overlap), maps each to points citing `community:row` ids, reduces, and drops every point the checker rejects. `agents/market_analyst.py` writes `market_card` only.

## Components

```mermaid
flowchart TB
  FTS[Find a Tender OCDS API]
  Portal[Public attachments]
  Model[Anthropic API]
  subgraph Web["web: React, TypeScript, Vite, served by nginx"]
    Pages[Opportunities, Tender, Assessment, Changes, Profile, Preparation]
  end
  subgraph Api["tenderfit/api: FastAPI"]
    Routes[Routes, upload limits, profile scoping]
  end
  subgraph Worker["tenderfit/jobs: worker on a Postgres queue"]
    Jobs[import, assess, detect_changes, shadow_full, profile_change, daily_check]
  end
  subgraph Core["Domain modules"]
    Ingest[ingest]
    Docs[documents]
    Extract[extraction + validate]
    Retr[retrieval + graph]
    Pipe[assessment]
    Rules[rules]
    Agent[agent]
    Changes[changes]
    Profile[profile + verify]
  end
  DB[(PostgreSQL 16: pgvector, full-text, typed edges)]
  Files[(Document volume)]
  Pages -->|/api| Routes
  Routes --> DB
  Routes -->|enqueue| DB
  DB -->|claim| Jobs
  Jobs --> Core
  Ingest --> FTS
  Docs -->|public addresses only| Portal
  Docs --> Files
  Extract --> Model
  Pipe --> Model
  Agent --> Model
  Core --> DB
```

There is one database. The graph is a table in it, not a separate service: every edge is one hop within one notice version, which needs no graph engine.

## Assessment pipeline

```mermaid
flowchart TD
  A[Open a run. The last completed assessment stays current] --> B[Fetch documents, index, build passage graph]
  B --> C[Extract requirements with the model]
  C --> V{Validate}
  V -->|quote or number not in source, unknown lot| R[Rejected, kept and shown]
  V -->|condition not traceable to the quote| D[Keep requirement, drop the machine check]
  V -->|ok| E[Atomic conditions]
  D --> E
  E --> F{Each condition: rule can judge it?}
  F -->|yes| G[Deterministic result]
  F -->|no| H[Retrieve: lexical + vector + named references, RRF, rerank]
  H --> I{Reference unresolved?}
  I -->|yes| J[Second search within budget]
  J --> K
  I -->|no| K[Model reads open conditions only]
  K --> L[Guard: citations exist, facts current, no unsupported MET or NOT MET]
  L --> M{Still uncertain and agent enabled?}
  M -->|yes| N[Read-only agent, bounded by steps, cost, time]
  M -->|no| O
  N --> L2[Same guard]
  L2 --> O
  G --> O[Combine: rules bind the model. All mandatory parts must be met]
  O --> P[Unread reference? Documents disagree? Lower to needs confirmation]
  P --> Q[Evidence quality, dependencies, citations]
  Q --> S[Commit: new assessment becomes current in one transaction]
```

### Verdict policy

| Verdict | Requires |
|---|---|
| **Met** | Every mandatory condition satisfied by a current, compatible fact. Proof where the buyer asks for it |
| **Not met** | An explicit, current, relevant fact contradicts it. A contract list omitting something is not contradiction |
| **Needs confirmation** | Support exists but must be confirmed, or the facts or the documents disagree |
| **Unknown** | Nothing in the profile or documents settles it |

Evidence quality (`strong`, `weak`, `contradictory`, `missing`, `ambiguous`) is a reason, not a probability. No confidence percentage is shown, because none is calibrated.

## Amendment processing

```mermaid
stateDiagram-v2
  [*] --> detected: new version, current assessments behind it
  detected --> processing
  processing --> applied: every lot and profile succeeded
  processing --> failed: anything failed. Finished pairs stay finished
  failed --> processing: automatic retry with back-off, or Retry now
  failed --> superseded: a newer notice replaced the target
  detected --> superseded
```

Requirement preparation for a version pair is one transaction ending in a durable marker, so a failed extraction leaves nothing to clean up. Each impact is written in the same transaction as the assessment it describes. Only one process applies amendments at a time, through an advisory lock.

Dependencies are recorded per verdict: what extraction found (source, references, definitions, parameters) and what the verdict used (facts, rule parameters, passages read, the deadline where a dated fact is involved). A plan for one assessment reads only its own verdicts' edges. Structural or ambiguous changes reassess everything.

## Data model

```mermaid
erDiagram
  opportunity ||--o{ notice_version : has
  opportunity ||--o{ lot : has
  notice_version ||--o{ document : has
  notice_version ||--o{ document_ref : lists
  document ||--o{ passage : splits_into
  passage ||--o{ passage_edge : links
  notice_version ||--o{ requirement : yields
  requirement ||--o{ requirement_condition : decomposes_into
  requirement ||--o{ dependency : depends_on
  business_profile ||--o{ profile_fact : has
  business_profile ||--o{ evidence_file : owns
  profile_fact ||--o{ fact_support : proven_by
  profile_fact ||--o{ fact_verification : checked_by
  assessment ||--o{ verdict : contains
  verdict ||--o{ verdict_condition : details
  verdict ||--o{ verdict_citation : cites
  verdict ||--o{ verdict_fact : uses
  verdict ||--o{ question : asks
  change_event ||--o{ change_impact : causes
  document_ref ||--o{ document_ref_state : per_supplier
```

Migrations are numbered SQL files applied in order: 001 to 016.

**Identity:** `tenderfit/auth` holds accounts (Argon2id), sessions (random tokens stored only as SHA-256) and membership. `tenderfit/api/deps.py` derives the user and active supplier for each request and re-checks membership each time; no route takes a supplier or user from the client. Another supplier's resource returns 404. State-changing requests need an `X-TenderFit` header, which a cross-site form cannot send. Workers run as the supplier named on the job, set by the API from the session.

**Replay:** `replay` is non-destructive. `destructive_rebuild` is reachable only from the command line with two explicit flags and the exact database name; no API route or worker job reaches it.

**Isolation:** public tender data has no owner. A supplier's uploads, requirements extracted from them, and decisions about documents carry `owner_profile_id` or live in `document_ref_state`. Search, graph expansion, inventory, assessment and source viewing all filter on it.

## Guarantees and the tests behind them

| Guarantee | Tests |
|---|---|
| A failure at any stage leaves the last good assessment readable | `test_assessment_lifecycle.py` |
| An amendment counts as applied only when finished; retries leave no duplicates or losses | `test_amendment_retry.py` |
| Fact order never changes a verdict; missing information is never NOT MET; bad conditions never raise | `test_rules_regression.py` (property tests) |
| A number the model invents never becomes a rule input | `test_extraction_validation.py` |
| One supplier cannot affect another | `test_isolation.py` |
| Targeted reassessment reaches changes on controlled cases, including across amendments | `test_soundness.py`, `tenderfit/eval/regression.py` |
