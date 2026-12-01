# Research-system implementation checkpoint

Checkpoint: 1 December 2026. User requested implementation of [the supplied specification](RESEARCH_SYSTEM_SPEC.md), with a stop-and-push threshold of 10% remaining account usage.

The initial account reading was 13% remaining in the five-hour window. The next reading was 8%; implementation stopped immediately. No research-system phase has been implemented or evaluated in this checkpoint. No live model calls or benchmark runs were made.

## Work preserved

The previously completed supplier workspace redesign, opportunity dependency graph, custom TF logo and graph API contract are included in this checkpoint. Their recorded checks: 74 frontend tests, TypeScript/build, Ruff/mypy; 32 targeted backend graph/API/isolation checks, followed by 7 graph/API checks after the final read-only transaction change. The full backend status review earlier found 599 passing and 3 failing tests due to dated seed insurance expiring on 30 November 2026. These failures have not been fixed and the full suite is not claimed green.

## Resume here

1. Check account usage before work; stop feature implementation and push at 10% or less remaining in an applicable account window.
2. Read the supplied spec and the engineering handoff, architecture and limitations. Preserve current Mode A/Mode B and supplier-isolation boundaries.
3. Begin Phase 0: extend the dataset schema and harness with procurement-level split validation, split hashes, evidence/KG metrics and pack-clustered reporting. Keep existing dataset compatibility and scripted regression coverage.
4. Prepare annotation templates and preregistration. Do not manufacture the 40 human-labelled packs, agreement results or held-out benchmark numbers. Existing 24 procurement pilot cases have been exposed and cannot be relabelled as unseen test data.
5. Fix the date-dependent test fixtures before marking a phase done; run the required checks.
6. Proceed to opt-in temporal KG, PPR, agent team and calibration in the spec's order, with explicit incomplete status for external data and evaluation dependencies.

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
