# Research-system progress

State on `main` at `7d16a8d` (2 December 2026): every item of [the specification](RESEARCH_SYSTEM_SPEC.md) that can be built without people or a model budget is built, merged and tested. Nothing has been measured on TenderBench. No paid model call has been made.

## Where things stand

| Spec item | State |
| --- | --- |
| Phase 0 harness: partitions (development, calibration, test), frozen hashes, recall metrics, typed-edge PRF, Holm, clustered intervals, cost and latency per lot | Done |
| Phase 0 data: 40 labelled packs, kappa, frozen splits | **Needs people** |
| 1a temporal KG (migrations 023, 027): extraction, verification, `kg_supersession`, `kg_merge_audit`, `#n` document disambiguation, optional `kg_entailment`, deterministic passage edges, drawn timeline and evidence graph | Done |
| 1b Personalized PageRank, arm B7; `eval tune-ppr` on the development split | Done; damping untuned (needs labels) |
| 1c market intelligence (migration 030): award records, corpus graph, two-level Leiden, SQL fact sheets, number-checked summaries, lazy flag, global search, Market screen, Market Analyst card | Done; 12-month backfill written, **not run** |
| 2 agent framework and run tree (migration 024) | Done |
| 2 orchestrator (migration 028): model plan validated in code with a fixed fallback, optional queue-parallel sub-agents; arm B8 | Done |
| 2 Verifier (NLI) and evaluation-only LLM judge with agreement metric | Done |
| 2 Profile Builder (migration 025) with review UI | Done |
| 2 Gap Strategist: exact solver, optional CP-SAT, brute-force, greedy and LLM-only baselines | Done; LLM-only comparison not run (needs budget) |
| 2 Clarification Drafter (migration 029) with leak check and copy button | Done |
| 3 conformal CRC and LTT (migration 026), alpha = 0.10, serving refusal without a calibration run | Done; no λ̂ until labelled calibration runs exist |
| 3 faithfulness benchmark | Metric done; the 200 labelled claim pairs **need people** |
| 3 red team: generator, scorer, `untrusted()` ablation | Done; not run live (needs budget) |
| Public benchmarks: ContractNLI, MuSiQue subset, GraphRAG-Bench retrieval | Run with local models: `eval/reports/2026-12-02-public.md` |
| Win-likelihood model (optional) | Not done: no bid-outcome data |

Every research component is off by default: a `PipelineConfig` arm (B6, B6-entail, B7, B8) or a setting (`gap_plan_enabled`, `clarifier_enabled`, `profile_builder_enabled`, `market_enabled`, `team_queue`, `conformal_alpha`, `gap_solver`).

## Validation

- **Backend:** `scripts/test.sh` gives 719 passed and 0 skipped. ruff is clean; mypy is clean on 113 modules.
- **Web:** typecheck, 86 Vitest tests and the build pass.
- **CI:** all four jobs passed on PRs #15 and #16 before they were merged.
- **Fresh database on `main`:** all 30 migrations apply, the demo loads, and assessments finish. With flags off every experiment endpoint returns 404, and the research tables stay empty.
- **Browser:** the Market screen and tender card were checked at desktop width and 375 px; the clarification box at desktop width.
- **Every test uses scripted models.** No verdict accuracy, false-Met rate or statistical guarantee is claimed.

## Resume here

1. **Decide the open questions in spec 8.4:**
   - the presentation date;
   - the model and budget for live runs (B8 on test with m = 5 is the costliest);
   - whether synthetic supplier profiles on real tenders are acceptable.
2. **Label TenderBench** with `eval/datasets/tenderbench/README.md`:
   - 8 packs labelled independently by two people, for kappa;
   - at least 16 packs in total (8 development, 8 test), with 40 as the target;
   - freeze and commit the splits before any test run;
   - first define the 8 packs the composition table leaves open (it lists 32 of the 40).
3. **Once labels and budget exist, run in this order:**
   1. `eval tune-ppr` on development;
   2. B3, B5 and VersionRAG on test;
   3. B6, B7 and B8 on test;
   4. CRC calibration, then realised false-Met per slice next to alpha;
   5. Gap Strategist against the LLM-only plan;
   6. the red-team table;
   7. faithfulness with the 200 claim pairs.
4. **Optional, needs approval:** `python -m tenderfit.market backfill --months 12 --confirm`. It uses the free Find a Tender API but takes hours of paging.

## Decisions taken

These resolve the questions raised at the first checkpoint.

- **Tuning split.** PPR damping and other choices are tuned only on a separate `development` partition; calibration labels are used only for the conformal threshold. `freeze` refuses a dataset without a development split.
- **Alpha.** alpha = 0.05 is infeasible for CRC with K = 15 calibration packs, because the correction 1/16 exceeds 0.05. The target is alpha = 0.10, and 0.05 is reported as infeasible below K = 19.
- **Quoted versus entailed.** A quoted relation is not taken as entailed. Unverified edges never enter decision retrieval. `kg_entailment` adds an NLI check behind a flag.
- **Scope.** Temporal ordering, null-owner uniqueness, same-procurement edges and supplier ownership are enforced by schema triggers and covered by isolation tests.
- **LTT.** LTT pools requirements in a binomial test, which within-pack dependence weakens. It is reported as the weaker bound; CRC treats packs as the exchangeable units.
- **Public-benchmark licences.** These were checked before download: ContractNLI and MuSiQue are CC BY 4.0, and GraphRAG-Bench is MIT. The datasets are not committed; the MuSiQue subset ids are.

## History

- **1 December 2026:** first checkpoint. TenderBench harness, migration 023 and arm B6.
- **1 December 2026:** second checkpoint. PPR, the agent framework, Profile Builder, Gap Strategist, conformal calibration and red-team tooling (migrations 024–026), merged via #14.
- **2 December 2026:** third checkpoint. The skipped spec items (migrations 027–030) and the public benchmarks, merged via #15. `codex/research-system` was then merged into `main` via #16.
