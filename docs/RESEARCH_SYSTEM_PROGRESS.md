# Research-system implementation checkpoint

Checkpoint: 1 December 2026. User requested implementation of [the supplied specification](RESEARCH_SYSTEM_SPEC.md), with a stop-and-push threshold of 10% remaining account usage.

The user requested an immediate push during validation. No paid model runs are authorised or were made. This is a partial implementation checkpoint; no research phase is declared complete.

## Third checkpoint: skipped items finished (2 December 2026)

Branch `feature/research-complete`. No paid model calls; scripted models in every test; no labels created.

| Spec item | State |
| --- | --- |
| Development partition, alpha 0.10, `eval tune-ppr` | Done |
| KG: SUPERSEDES table, merge audit, disambiguation, `kg_entailment`, drawn timeline and evidence graph | Done (migration 027) |
| Orchestrator: model plan under code policy with fallback; queue-parallel sub-agents | Done (migration 028) |
| Gap Strategist: CP-SAT backend; brute-force, greedy, LLM-only baselines | Done |
| Verifier LLM judge (evaluation only) and agreement metric | Done |
| Clarification Drafter with leak check, UI with copy button | Done (migration 029) |
| 1c: award records, corpus graph, Leiden, fact sheets, checked summaries, lazy flag, global search, Market screen, Market Analyst card | Done (migration 030); backfill command written, **not run** |
| Win-likelihood model (optional) | Not done |
| Public benchmarks: ContractNLI, MuSiQue subset, GraphRAG-Bench retrieval | Run locally; see `eval/reports/2026-12-02-public.md` |
| Labelled packs, kappa, frozen splits, 200 claim pairs, λ̂, TenderBench tables, paid runs | **Needs people or budget**: out of scope |

## Second checkpoint: remaining code items (1 December 2026)

Built on `codex/research-system` without paid model calls. Everything is opt-in and tested with scripted models.

| Spec item | State |
| --- | --- |
| Phase 0 harness: split flag, recall metrics, typed-edge PRF, intervals | Done earlier; `cost_per_lot_usd` and `latency_per_lot_s` added now |
| Phase 0 data: 40 labelled packs, kappa, frozen splits, baseline runs | **Not code**: needs people and a model budget |
| 1a KG: extract, verify, temporal, B6, isolation | Done earlier; KG reuse check and seed linking/merge proposals (`kg/resolve.py`) added now |
| 1a deterministic passage-edge import, timeline/evidence UI | Done: `kg/deterministic.py` (runs with every KG arm); requirement panel in the assessment screen |
| 1b PPR, B7 | Done (`retrieval/ppr.py`, tests) |
| 1c corpus graph and market intelligence (stretch) | Not done |
| 2 agent framework, run tree (migration 024) | Done |
| 2 orchestrator, verifier, B8 | Done (routing in code; sequential, not queue-parallel) |
| 2 Profile Builder (migration 025) | Done: backend, API and Profile-screen review (accept, edit, reject) |
| 2 Gap Strategist, `/gap-plan` | Done (pure-Python exact solver instead of OR-Tools) |
| 2 Clarification Drafter, Market Analyst (optional) | Not done |
| 3 conformal CRC and LTT, `calibration_run` (migration 026), serving refusal | Done; no λ̂ exists until labelled calibration runs happen |
| 3 faithfulness benchmark | Metric helper done; the 200 labelled pairs are **not code** |
| 3 red team | Done: generator, `eval redteam` scorer and the evaluation-only `untrusted()` ablation; not run live |
| 7 public benchmarks, report tables with live numbers | **Not code** |

## Implemented in this checkpoint

- TenderBench dataset validation, procurement-level partitions, frozen content hashes, explicit split selection, annotation guidelines and preregistration draft.
- Evidence recall, multi-hop recall, typed-edge PRF and Holm helpers; explicit false-Met denominators and procurement-clustered verdict confidence intervals.
- Migration 023 and opt-in B6: typed graph extraction in three bounded stages, syntactic source/value checks, supplier scope, historical edge revisions, unchanged-content reuse and two-hop evidence retrieval. Historical evidence is preserved when edges close.
- Fictional seed evidence uses its authored reference date; real uploads retain current-date validation.

## Validation at immediate push

- 12 pure benchmark/metric tests passed.
- 35 evaluation/profile/soundness regressions passed.
- 13 targeted graph/migration tests passed before subsequent historical-evidence and two-hop refinements.
- Ruff and mypy passed (90 Python modules).
- Full backend run was still in progress when the user requested the push, with one failure reported so far. Do not claim a green full suite. The newest two-hop test was added after that run started and needs a targeted run.
- No paid or real-model evaluation, new frontend work, benchmark results or statistical guarantee is claimed.

## Resume here

1. Finish the full backend run and inspect its failure; run the latest KG tests, including two-hop retrieval and unchanged-content/incomplete-extraction handling.
2. Complete Phase 0: human-labelled packs, bespoke profiles, per-field agreement, KG metric integration, nDCG and remaining metric-family intervals. The TenderBench files are deliberately empty drafts; freezing/evaluating empty data is refused.
3. Complete KG scope: merge audit, document/slot disambiguation, removed-passage handling, precise path reuse. Supersession currently uses an edge pointer. Verification is syntactic, not semantic entailment.
4. Then proceed with PPR, bounded agent team, calibration and other spec phases. Preserve rules and read-only/supplier boundaries. Do not run paid models without new authorisation.
5. Monitor account usage and respect the user's stop-and-push threshold at 10% remaining.

## Differences and questions to resolve before implementation

- Migration 022 already implements scenario answers. The next new migration must be 023; do not overwrite applied migration history.
- The dataset composition table lists 12 goods + 12 services + 8 works = 32 packs, with 8 amendments overlapping, despite a 40-pack target. Define the remaining 8 packs before freezing splits.
- The spec reserves calibration solely for conformal calibration but also proposes tuning PPR damping on it. Use a separate development partition or document a valid calibration protocol; do not silently reuse calibration labels for tuning.
- A quoted relation is not necessarily entailed. Keep unverified proposed edges out of decision retrieval and distinguish proposed quotes from accepted citations.
- Check temporal version ordering, null-owner uniqueness, same-procurement edges and supplier ownership at schema and query levels.
- The conformal rule-preservation invariant and lowering all Met verdicts need reconciliation. At K=15, the stated CRC correction term is 1/16, so alpha=.05 cannot satisfy the displayed criterion for any threshold. Report infeasibility; do not claim a guarantee from an arbitrary fallback.
- Requirement-level binomial testing is not automatically valid under within-pack dependence. Verify the acceptance-conditioned guarantee before implementing or claiming it.
- No external benchmark licences, cited paper claims, model suitability or statistical guarantees were verified during this short intake.

Human annotation, document collection, a frozen unseen split, live model budget decisions and measured results remain outstanding. No research phase is marked done.
