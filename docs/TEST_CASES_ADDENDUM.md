# Test cases addendum: evaluation on real tenders with synthetic suppliers

This addendum continues the numbering of the test plan, from TC-20. **The tenders are REAL; the suppliers are SYNTHETIC.**

"Actual" records what was observed on 2 December 2026 on `feature/eval-closing`. A case that needs a paid model call
shows "—": it has not been run, and nothing is claimed for it.

| ID | Title | Preconditions | Steps | Expected | Actual |
| --- | --- | --- | --- | --- | --- |
| TC-20 | The case table follows the verdict policy | none | `pytest tests/test_synth.py::test_case_table_follows_the_verdict_policy` | Each case maps to the verdict its policy clause gives; `wrong_policy_type` is Unknown | Passed |
| TC-21 | Uncontrollable requirements are excluded with a reason | none | `pytest tests/test_synth.py::test_uncontrollable_requirements_are_listed_with_a_reason` | Free text, experience, months and a second fact on one attribute are listed, not scored | Passed |
| TC-22 | Three synthetic suppliers per pack, with case, verdict and fact recorded | none | `pytest tests/test_synth.py::test_three_suppliers_per_pack_with_case_verdict_and_fact_recorded` | Strong, borderline and weak profiles; every gold entry records case, expected verdict and fact; nothing is confirmed | Passed |
| TC-23 | Generated facts land in the case they claim | none | `pytest tests/test_synth.py::test_generated_facts_land_in_the_intended_case` | The rule engine reaches the case verdict on every generated fact (a generator check, not the gold) | Passed |
| TC-24 | Deadline-only amendments are scored by the case definitions | none | the three amendment tests in `tests/test_synth.py` | A later deadline keeps expiring facts unconfirmed; a deadline inside the validity turns them Met; wording changes go to a person | Passed |
| TC-25 | Only confirmed requirements count | none | `pytest tests/test_confirm.py` | Unconfirmed synthetic gold is skipped; y/n/skip records who and when; a blind CSV hides answers; an import feeds kappa | Passed |
| TC-26 | No paid call without `--live` and a budget | `EVAL_BUDGET_USD` unset | `python -m tenderfit.eval extract eval/datasets/tenderbench-synth --live` | Refused: "--live needs EVAL_BUDGET_USD > 0" | Refused as expected |
| TC-27 | The budget is never exceeded | A budget smaller than one call's worst case | `pytest tests/test_eval_budget.py` | BudgetStop before the call; partial report marked "stopped at budget" | Passed |
| TC-28 | Metamorphic relations hold | none | `python -m tenderfit.eval metamorphic` | 0 violations over all six relations | 0 violations in 1,209 checks |
| TC-29 | The metamorphic checks can fail | none | `pytest tests/test_metamorphic.py::test_a_broken_engine_is_caught` | An order-dependent, injection-swayed engine is caught | Passed |
| TC-30 | Gap solvers reach the optimum | none | `python scripts/gap_experiment.py` | Exact and CP-SAT match brute force on 200 instances | 200 of 200 each |
| TC-31 | Arms are compared against B1 with Holm | none | `pytest tests/test_eval_arms.py` | Every arm × metric compared, clustered by procurement; Holm-adjusted p ≥ raw p | Passed |
| TC-32 | Pack selection | network access to the Find a Tender API | `python scripts/select_packs.py` | 16–24 packs, a mix of works, goods and services, at least 4 with real amendments; portal documents listed, not fetched | 24 packs (6 works, 4 goods, 14 services); 24 with a correction, 9 usable |
| TC-33 | Dry-run cost projection | the test database | `python -m tenderfit.eval dry-run eval/datasets/tenderbench-synth --split development --packs 2` | Extraction requests measured, nothing spent, projection per arm and model | Written to `eval/reports/2026-12-02-dry-run.md` |
| TC-34 | Extraction on real packs | Documents downloaded; `EVAL_BUDGET_USD` > 0 | `eval extract ... --live --model <m>` | `packs/*/requirements.json` written; spend ≤ budget | — |
| TC-35 | Human confirmation and kappa | TC-34 done; two annotators | `confirm-export --blind --packs 8`, `confirm-import --gold-out`, `kappa` | Kappa reported over the 8 shared packs | — |
| TC-36 | Arm comparison on the test split | TC-35 done; splits frozen; budget set | `eval run ... --split test --configs B1,B3,VersionRAG,B6,B7,B8 --live` | Report with all metrics, clustered CIs and Holm vs B1 | — |
| TC-37 | Accuracy against cost with two models | TC-35 done | `eval run ... --configs B1,B8 --model <m>` once per model | Two reports, each recording its model in `run_metadata` | — |
| TC-38 | Amendment reassessment | TC-35 done | The B5 / VersionRAG / B6-B8 run on packs with usable corrections | Affected-set precision and recall reported | — |
