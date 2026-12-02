# Research-system preregistration draft

Status: protocol recorded before any TenderBench test run. No labelled test set is frozen yet. Resolve this draft and commit it together with the split manifest before evaluation.

Primary expected directions: B6 vs B3 improves multi-hop evidence recall without increasing false-Met share; B7 vs B6 improves multi-hop recall, potentially at higher latency; B8 vs B7 lowers unsupported Met at a recorded cost; CRC lowers false-Met share at the cost of coverage. Overall recall improvement is not presumed. Negative results must be reported.

Report legacy metrics alongside precisely named new denominators. Resample whole procurements with 10,000 paired draws, retaining all versions/lots/profiles in their cluster. Report 95% pointwise intervals and the number of independent procurements. Apply Holm to a prespecified family of valid hypothesis-test p-values; bootstrap interval endpoints are not p-values.

Do not tune on test. Do not use the confidence-calibration split to tune PPR damping, prompts or verifier models. Use a separate development partition. Record git SHA, model, dataset content hash, split hash, prompt versions and live/replayed status. Current user budget: no paid model calls.

CRC and acceptance-conditioned guarantees require separate validation under pack dependence. With 15 packs the stated correction is 1/16; alpha=.05 cannot satisfy that criterion, so the primary target is alpha = .10 (see the decisions below). Do not claim a threshold or guarantee when calibration is infeasible.

## Decisions recorded 2 December 2026 (before any labelling)

**Dataset size and splits.** 40 packs: the 32 the spec's composition table defines, plus 8 extra packs as the development split. Development is used only for tuning (PPR damping sweep over 0.3, 0.5, 0.7, 0.85; prompt or threshold choices). Calibration is used only to compute the conformal threshold. Test is touched once per arm. Partitions are by procurement OCID.

| Tier | Packs | What it supports |
| --- | --- | --- |
| Minimum | 16 (8 development, 8 test); 8 labelled independently by both annotators | Cohen's kappa; B3 vs B6/B7/B8 with wide intervals |
| Target | 32 (8 development, 15 calibration, 9+ test) | the above plus a CRC threshold at alpha = 0.10 |
| Full | 40 (8 development, 15 calibration, 17 test) | everything in the spec |

Agreement first: both annotators label the same 8 packs independently, kappa is computed (`python -m tenderfit.eval kappa`), every disagreement is written into `eval/datasets/GUIDELINES.md`, then the rest is split between them.

**Conformal target.** CRC is feasible only when 1/(K+1) ≤ alpha, that is K ≥ 1/alpha − 1. With K = 15 calibration packs, 1/16 = 0.0625 > 0.05, so alpha = 0.05 is infeasible for any method of this form. The primary target is **alpha = 0.10**. alpha = 0.05 is reported as infeasible at K = 15. It becomes feasible at K ≥ 19, and at exactly that size only by accepting no model Met; a useful 5% threshold needs more packs. That bound is a result in its own right.

**Strength of the two guarantees.** CRC (risk over all verdicts, exchangeable packs as units) is the primary guarantee. Learn-then-Test pools requirements in a binomial test although requirements within a pack are dependent, so it is reported as the weaker, secondary bound, labelled as such.

**Model budget.** None authorised yet. Step 1 is a capped dry run on 2 packs, every arm, with live answers, to measure cost per lot. A test-split budget is set only after that measurement.
