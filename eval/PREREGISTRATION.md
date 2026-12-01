# Research-system preregistration draft

Status: protocol recorded before any TenderBench test run. No labelled test set is frozen yet. Resolve this draft and commit it together with the split manifest before evaluation.

Primary expected directions: B6 vs B3 improves multi-hop evidence recall without increasing false-Met share; B7 vs B6 improves multi-hop recall, potentially at higher latency; B8 vs B7 lowers unsupported Met at a recorded cost; CRC lowers false-Met share at the cost of coverage. Overall recall improvement is not presumed. Negative results must be reported.

Report legacy metrics alongside precisely named new denominators. Resample whole procurements with 10,000 paired draws, retaining all versions/lots/profiles in their cluster. Report 95% pointwise intervals and the number of independent procurements. Apply Holm to a prespecified family of valid hypothesis-test p-values; bootstrap interval endpoints are not p-values.

Do not tune on test. Do not use the confidence-calibration split to tune PPR damping, prompts or verifier models. Use a separate development partition. Record git SHA, model, dataset content hash, split hash, prompt versions and live/replayed status. Current user budget: no paid model calls.

CRC and acceptance-conditioned guarantees require separate validation under pack dependence. With 15 packs the stated correction is 1/16; alpha=.05 cannot satisfy that criterion. Do not claim a threshold or guarantee when calibration is infeasible.
