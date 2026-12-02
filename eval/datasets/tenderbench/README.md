# TenderBench intake (not yet a benchmark result)

This directory intentionally contains no fabricated labels or frozen split. `gold.json` is empty and `splits.json` is draft; evaluation refuses to run until populated and frozen.

Use the existing dataset format, with `category`, `hops` (0/1/2), `evidence_passages` (`document` filename, one-based `page`, `quote_contains`), `kg_edges` (`type`, `subject`, `object`, `value`) and `profile_actions` per requirement. Store source files under this directory; paths outside it are refused. The current runner still uses the three seeded fictional supplier profiles; arbitrary per-pack profile ingestion is pending.

Assign OCIDs, not requirement or notice IDs, to development/calibration/test. Multiple versions of the same OCID always stay together. Use previously exposed pilot cases as development data. Reserve calibration solely for confidence calibration; tune retrieval parameters on development. Decided 2 December 2026 (see `eval/PREREGISTRATION.md`): 40 packs in all, the spec's 32 plus 8 development packs, split 8 development / 15 calibration / 17 test, with a 16-pack minimum and a 32-pack target tier.

Commands:

```sh
python -m tenderfit.eval validate eval/datasets/tenderbench
python -m tenderfit.eval freeze-splits eval/datasets/tenderbench
# Commit the frozen manifest and preregistration BEFORE test evaluation.
python -m tenderfit.eval run eval/datasets/tenderbench --split test --configs B1,B3,B5,VersionRAG
```

The freeze command hashes gold, releases, amendments, linked local documents and uploads. Runs refuse changed content, duplicate allocations, unknown OCIDs, empty partitions and an omitted split. There are no paid runs unless `--live` is explicitly passed. User instruction for this implementation: no paid runs.

Reports distinguish the legacy mandatory-negative false-Met rate from `false_met_share_all` and `accepted_met_error`. Confidence intervals are pointwise and procurement-clustered (10,000 draws); one-pack intervals do not establish generalisation. Missing annotations produce unmeasured values, never a fabricated zero. Typed-edge metrics are available as helpers; KG scoring, arbitrary profiles, nDCG gold mapping and cost attribution for shared extraction are not yet wired into the runner.
