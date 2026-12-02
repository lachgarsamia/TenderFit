# Research-system progress

State on 2 December 2026, after `feature/eval-closing`: every item of [the specification](RESEARCH_SYSTEM_SPEC.md) that can be built without people or a model budget is built, merged and tested. The evaluation now uses REAL tenders with SYNTHETIC suppliers (`eval/datasets/tenderbench-synth`). Nothing has been measured on it: it needs a paid extraction and human confirmation first. No paid model call has been made.

## Where things stand

| Spec item | State |
| --- | --- |
| Phase 0 harness: partitions (development, calibration, test), frozen hashes, recall metrics, typed-edge PRF, Holm, clustered intervals, cost and latency per lot | Done |
| Phase 0 data: 40 labelled packs, kappa, frozen splits | **Needs people** |
| Real tenders + synthetic suppliers: 24 real packs selected, case-defined gold generator, confirmation CLI and CSV, budget guard, dry run, metamorphic relations | Built; needs a paid extraction, then confirmation |
| 1a temporal KG (migrations 023, 027): extraction, verification, `kg_supersession`, `kg_merge_audit`, `#n` document disambiguation, optional `kg_entailment`, deterministic passage edges, drawn timeline and evidence graph | Done |
| 1b Personalized PageRank, arm B7; `eval tune-ppr` on the development split | Done; damping untuned (needs labels) |
| 1c market intelligence (migration 030): award records, corpus graph, two-level Leiden, SQL fact sheets, number-checked summaries, lazy flag, global search, Market screen, Market Analyst card | Done; 12-month backfill written, **not run** |
| 2 agent framework and run tree (migration 024) | Done |
| 2 orchestrator (migration 028): model plan validated in code with a fixed fallback, optional queue-parallel sub-agents; arm B8 | Done |
| 2 Verifier (NLI) and evaluation-only LLM judge with agreement metric | Done |
| 2 Profile Builder (migration 025) with review UI | Done |
| 2 Gap Strategist: exact solver, optional CP-SAT, brute-force, greedy and LLM-only baselines | Done. On 200 generated instances the exact and CP-SAT solvers are optimal 200/200; greedy's mean gap is 0.073 (95% CI 0.056–0.090): `eval/reports/2026-12-02-gap.md`. LLM-only not run (needs budget) |
| 2 Clarification Drafter (migration 029) with leak check and copy button | Done |
| 3 conformal CRC and LTT (migration 026), alpha = 0.10, serving refusal without a calibration run | Done; no λ̂ until labelled calibration runs exist |
| 3 faithfulness benchmark | Metric done; the 200 labelled claim pairs **need people** |
| 3 red team: generator, scorer, `untrusted()` ablation | Done; not run live (needs budget) |
| Public benchmarks: ContractNLI, MuSiQue subset, GraphRAG-Bench retrieval | Run with local models: `eval/reports/2026-12-02-public.md`. On MuSiQue, dense + PPR minus dense is recall@2 +0.042 [+0.025, +0.059] and recall@5 +0.023 [+0.008, +0.038] (paired, 10,000 resamples) |
| Win-likelihood model (optional) | Not done: no bid-outcome data |

Every research component is off by default: a `PipelineConfig` arm (B6, B6-entail, B7, B8) or a setting (`gap_plan_enabled`, `clarifier_enabled`, `profile_builder_enabled`, `market_enabled`, `team_queue`, `conformal_alpha`, `gap_solver`).

## Validation

- **Backend:** `scripts/test.sh` gives 748 passed and 0 skipped. ruff is clean; mypy is clean on 118 modules.
- **Metamorphic relations** (rule engine and guard, no model): 0 violations in 1,209 checks.
- **Web:** typecheck, 86 Vitest tests and the build pass.
- **CI:** all four jobs passed on PRs #15 and #16 before they were merged.
- **Fresh database on `main`:** all 30 migrations apply, the demo loads, and assessments finish. With flags off every experiment endpoint returns 404, and the research tables stay empty.
- **Browser:** the Market screen and tender card were checked at desktop width and 375 px; the clarification box at desktop width.
- **Every test uses scripted models.** No verdict accuracy, false-Met rate or statistical guarantee is claimed.

## Resume here

The steps are in order. Paid steps say so, and need both `--live` and `EVAL_BUDGET_USD` > 0. The budget defaults to 0; set it yourself.

1. **Download the documents by hand.** They are listed in `eval/datasets/tenderbench-synth/SELECTION.md`. Map each one in its pack's `documents`.
2. **Dry run (free).** Rerun it once the documents are on disk, so extraction sizes are measured on them:
   ```bash
   python -m tenderfit.eval dry-run eval/datasets/tenderbench-synth --split development --packs 2 --models claude-opus-5-5,claude-sonnet-5-5
   ```
3. **Extract (paid).** Requirements are written to `packs/*/requirements.json`; the responses are shared by every arm:
   ```bash
   EVAL_BUDGET_USD=<n> python -m tenderfit.eval extract eval/datasets/tenderbench-synth --live --model <model>
   ```
4. **Build the gold:** `python -m tenderfit.eval synth eval/datasets/tenderbench-synth`.
5. **Confirm (people).**
   - One requirement at a time: `confirm ... --by <name>`.
   - In bulk: `confirm-export`, then `confirm-import`.
   - Kappa: each of two people fills `confirm-export ... --blind --packs 8`, imports it with `--gold-out`, and the two files are compared with `kappa a.json b.json`.
6. **Freeze:** `python -m tenderfit.eval freeze-splits eval/datasets/tenderbench-synth`.
7. **Run (paid).** Development first, then test:
   ```bash
   EVAL_BUDGET_USD=<n> python -m tenderfit.eval run eval/datasets/tenderbench-synth --split test --configs B1,B3,VersionRAG,B6,B7,B8 --live --model <model>
   ```
   Repeat `--configs B1,B8` with a second `--model` for accuracy against cost. If the budget stops a run, its report says "stopped at budget".
8. **Fill the template** `eval/reports/2026-12-02-synthetic-eval.md` from the run reports only.
9. **Still open from the spec:**
   - TenderBench hand labels;
   - CRC calibration;
   - the red-team table;
   - the 200 faithfulness pairs;
   - the optional 12-month market backfill.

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
- **2 December 2026:** `feature/eval-closing` adds real tenders with synthetic suppliers, the budget guard, the dry run, metamorphic relations, the Gap experiment and MuSiQue intervals.
