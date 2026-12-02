# Known limitations

## Research-system progress (December 2026)

TenderBench infrastructure is partially implemented, but the 40 labelled packs, agreement measurements, frozen held-out split and live results do not exist yet. The user has authorised no paid runs. The legacy false-Met metric is conditional on mandatory negative cases; the new `false_met_share_all` and `accepted_met_error` use different, explicit denominators. No calibrated guarantee follows from these helpers. Pointwise bootstrap intervals are not multiple-comparison-adjusted significance tests. Arbitrary per-pack profiles, KG metrics in reports, nDCG gold mapping, per-field kappa and full cost attribution remain unfinished. No research phase is declared complete.

## Completed research items (2 December 2026)

- **Still unmeasured on TenderBench.** Every new component is tested with scripted models. The public benchmark numbers (`eval/reports/2026-12-02-public.md`) measure local retrieval and NLI components on other domains, not TenderFit's verdicts.
- **KG entailment** uses a general NLI model on a templated edge statement; contracts phrase requirements in ways it can misread. Merge proposals wait for a person; nothing merges automatically. Removed passages are still not tombstoned.
- **Orchestrator.** The model's plan only orders work and splits budget; policy is code. Queue mode needs running workers; with none, every sub-agent times out and the pipeline verdicts stand. Pre-allocated budgets no longer pass unspent money on.
- **Clarification Drafter.** The leak check matches literal values (numbers, ISO dates, names of four or more characters); a paraphrase of a private fact is not caught.
- **Market intelligence.** The corpus is as complete as the imported notices: no 12-month backfill has been run. Award records rely on what releases state; bid counts and supplier size are often missing and are then left out, not estimated. Supplier identity uses the release's id, else its normalised name. Community relevance is word overlap. Summaries and answers are checked for numbers only, not for wording that misreads a row. The Leiden extra (`market`) must be installed for builds.
- **Public benchmarks** use string-matched title graphs for PPR on MuSiQue, not the LLM-extracted KG, and GraphRAG-Bench is retrieval-only.

## Synthetic-supplier evaluation on real tenders (2 December 2026)

**The tenders are real; the suppliers are synthetic.** These limits apply to `eval/datasets/tenderbench-synth`.

- **Nothing is measured yet.** Requirements need a paid extraction, and documents behind buyer portals need to be downloaded by hand. Only requirements a person has confirmed are scored, and none is confirmed.
- **Synthetic suppliers test the verdict policy, not the market.** Each requirement is put in one constructed case per supplier, so the cases are cleaner than real supplier files:
  - one fact per requirement;
  - no stale wording;
  - no partial matches.

  Accuracy here is an upper bound on what real suppliers would see.
- **Controllability.** Each excluded requirement is listed with its reason, and the share excluded is part of the result:
  - free text;
  - experience narratives;
  - several mandatory conditions;
  - lead times in months;
  - insurance without a single policy type;
  - "or equivalent" evidence;
  - a second requirement on the same fact.
- **`wrong_policy_type` is Unknown.** The task suggested "Not met or Needs confirmation". The verdict policy gives Unknown, because a policy of another type is not a relevant fact.
- **Amendments.**
  - Only corrections that move the deadline alone are scored; corrections that change wording need a person.
  - The Find a Tender API dates four original notices after their corrections, so those corrections would not become current and are excluded.
  - That leaves 9 usable corrections in 24 packs.
- **Assessment dates.** Each pack is assessed on its own date: the dispatch date, or two days before the deadline if that is earlier. Facts are dated relative to it.
- **Dry-run projection.** It measures extraction request sizes only on the text on disk, which is the notice fields until documents are downloaded. Every downstream figure is an assumption, printed with the projection. The ceiling is bounded by the per-lot cost cap plus one call. The BudgetGuard's own bound, not the projection, is what keeps spend under `EVAL_BUDGET_USD`.
- **Metamorphic relations cover only the parts without a model:** the rule engine and the guard on a fixed model answer. Whether a live model's verdict is invariant to these changes is not tested.
- **Gap experiment.** The instances are generated set-cover problems. They show solver optimality, not that cost estimates for real actions are right.

## Authentication and authorization

Implemented and tested: accounts, sessions, per-supplier membership, supplier taken from the session at every route and job, and direct and indirect isolation tests. **This has not had an independent security review or penetration test, so it should not be described as production-ready.**

Not implemented:
- **Password reset or change, email verification, multi-factor sign-in.** An operator can only create accounts and grant access.
- **Removing a member or disabling an account has no command or screen.** The columns are there and honoured; changing them needs SQL.
- **`owner` and `member` roles behave the same.** Any member can do everything for that supplier.
- **Rate limiting covers sign-in only.** Uploads and assessment requests can use up model budget up to the per-lot caps.
- **No log of who signed in.** Confirmations and overrides do record the account.

## Remaining security limitations

- Compose provides no TLS. Documents and evidence are unencrypted on a local volume.
- Tender documents and uploads pre-dating migration 014 stay public, as their owner is unknown.
- `npm audit`, production dependency: `react-router` has moderate advisories that need a move to version 7. One concerns open redirects from unusual link values; the app only passes its own paths. The other concerns server-side rendering, which is not used. Neither was tested for exploitability.
- `npm audit`, development only: `vitest`, `vite` and related packages have advisories, including ones rated critical. They do not ship to users. Fixing them needs major upgrades; the fixed `vitest` was two days old when checked, so it was not adopted.
- `pip-audit` found nothing in the installed Python environment, at the time of checking.
- SSRF protection checks addresses at request time and on each redirect; DNS rebinding between check and connection is not prevented.
- The demo accounts' password is public on purpose. `demo load` refuses to run outside demo mode, so they should never exist on a real deployment. Nothing removes them if demo mode is later switched off on the same database.
- `tenderfit/config.py` has a default local connection string with a placeholder password, used only if `DATABASE_URL` is unset.

## Supplier onboarding

- A person can create a supplier and add, correct and evidence facts. **Facts are typed by hand: no extraction of facts from uploaded company documents exists,** and the only confirmation of a document's facts is the existing check.
- Regions are entered as ITL codes, which most suppliers will not know. There is no CPV picker.
- No bulk import, no invitations, no way to delete a fact or supplier.

## API compatibility

- Every path moved to `/v1`, with no compatibility layer, and all clients must sign in. See [API_MIGRATION.md](API_MIGRATION.md).
- Response bodies have no declared schemas in the OpenAPI document, so it specifies requests much better than responses.

## Accuracy is unmeasured
- **No real-world benchmark exists.** No real model has been run against real tenders in this iteration; no API key was available. All verdict tests use scripted responses.
- The demo's model answers are scripted. They show the machinery, not model quality.
- The default retrieval score threshold is unset, because no evaluated value exists. Reference gaps do trigger a second search.
- Graph retrieval and corrective retrieval are on by default because they only add passages the requirement itself names. Their benefit is unproven.

## Extraction and rules
- The rule engine covers a fixed set of condition types. Everything else goes to the model.
- Fact scope matching uses simple word overlap and a small alias table. "Tables" against "desks" is handled; subtle product categories are not.
- Numbers in words are handled for common forms only. Validation can wrongly drop a good condition, which sends it to the model at higher cost, not to a wrong verdict.
- The contradiction check needs near-identical wording and a shared unit. It will miss differently worded conflicts, and has no evaluated false-positive rate.
- A rule's MET is lowered if the quote cites something unreadable, but a rule does not read the text beyond the quote.
- A model verdict is checked for citations and current facts, not for whether its reasoning follows. Citation entailment is not measured.

## Documents
- **No OCR.** Pages that are images are reported per page and the document is `unreadable` or `partial`, never read. Text on those pages is not used, so no blocker can be claimed from them.
- Image detection uses a heuristic: little text (under 40 characters) and images covering at least 20% of the page. A page that is a vector drawing of text, or that has a small scan, can be misjudged. Tested on generated fixtures, not on a corpus of real PDFs.
- Documents read before migration 018 are not re-judged until processed again.
- Repeated headers and footers are not removed, so a changing footer can make an amendment look larger than it is. That leads to a full reassessment, which is safe but costs more.
- XLSX, ZIP and DOC are not parsed. Large tables stay in one passage, and embeddings truncate at the model's 256-token limit, so the later part of a long passage is not found by vector search. Lexical search still covers it.
- A passage records its first page only, so citations can be a page off.
- Retrieval does not filter by lot; a passage about another lot can be consulted.
- Find a Tender attachments returned 403 to automated clients when last probed, so real packs mostly need uploading.

## Evidence verification
- Checks read the text layer. They cannot detect a forged or altered document.
- Supplier identity is checked by name matching only. Expiry parsing covers common wordings; anything else is reported as not found.

## Amendments
- A lot removed by an amendment stays visible and can still be assessed; it triggers a full reassessment but no specific notice.
- Lot-level cancellation is not modelled: a cancellation notice cancels every lot.
- Status freshness is one global import watermark, not per tender.
- If a re-check moves a supplier's only current assessment onto the new version before the amendment is compared, that supplier gets the current result with no before-and-after. If no other supplier is behind and the event had not yet been created, **no event appears on Changes at all**, though the lot page shows the new version. The window is the time between an import and its comparison.
- Passage-level alignment means one edit reopens every requirement citing that passage.

## Static analysis

- `mypy` reports 0 errors in default mode, and runs in CI. **It is not `--strict`,** `ignore_missing_imports` is on, and JSON columns and rows are typed loosely as `dict[str, Any]`, so it catches less than the number suggests.
- `ruff` runs on a deliberately small rule set. There is no frontend linter.
- API responses are mostly `any` in the frontend, so contract errors surface at runtime.

## Reliability and operations

- **The GitHub Actions workflow has never run on GitHub.** Its commands ran locally, in pieces; see the validation report.
- Migrations are forward-only and hold their locks for the whole run. See [MIGRATION_VALIDATION.md](MIGRATION_VALIDATION.md).
- No backups, metrics or alerting are set up. The worker's only monitoring is its logs.
- Frontend tests cover sign-in, errors, lot navigation and verdict display, with a stubbed server. The browser walkthrough was a one-off script, not in the repository or CI. Tested in a Chromium browser at desktop and 375px widths; not in Safari or Firefox, and not with a screen reader.
- SSRF, `replay` and the destructive path are covered in `tests/`; the destructive path has only run on throwaway databases.

## Experimental KG limitations

B6 is available explicitly in the evaluation configuration; it is off in the default product. Its verification is syntactic grounding; the `kg_entailment` flag adds an NLI check. Entity resolution uses exact normalised keys; merge proposals are audited in `kg_merge_audit` and wait for a person. Same-named documents get `#n` labels and ambiguous references stay unverified. Regex passage edges are copied in as a `deterministic` tier when a KG arm runs; their verification is an exact quote of the reference wording, and links between documents of different owners are skipped. Supersession is recorded in `kg_supersession` as well as the edge pointer. Removed passages are not tombstoned, but only evidence attached to the assessed version enters KG retrieval. Changed passage matching uses document label, section and ordinal; renames or reordered sections can break alignment. Duplicate slots need disambiguation. Out-of-order builds require a chronological rebuild. Rules do not read KG values. The KG reuse check compares edges, not full path fingerprints. KG comparative evaluation is not run. No paid evaluations are authorised.

## Research arms B7/B8, agents and calibration

- **Nothing here is measured.** B7, B8, the Verifier, the Profile Builder, the Gap Strategist and conformal calibration are tested with scripted models only. No labelled packs exist, so no λ̂ has been calibrated and no guarantee holds for any deployment.
- **PPR** uses an exact-value-first seed linker; embedding seeds need the MiniLM model. The damping sweep must use the development split: the spec suggests the calibration split, which would reuse calibration labels.
- **Orchestrator**: without `team_plan` routing is fixed code; with it the model's plan is validated in code (see above). Sub-agents run in process unless `settings.team_queue` is on.
- **Verifier** depends on the NLI cross-encoder (downloaded on first use, CPU). Its contradiction threshold of 0.5 is the spec's starting value, not a tuned one. Claim splitting is sentence-based. The LLM judge is evaluation-only and has not been run live.
- **Profile Builder** has API endpoints but no Profile-screen UI yet. It handles text-layer files only, like the existing evidence checks.
- **Gap Strategist** defaults to an exact pure-Python branch and bound (fine for the spec's ≤ 20 actions, exponential beyond); CP-SAT is optional. Only actions that cover a target are candidates. A target whose baseline was not met counts as fixed when it becomes needs confirmation, as the spec defines; a needs-confirmation baseline counts only when it becomes met. Costs and lead times are estimates. The endpoint answers synchronously.
- **Conformal**: CRC needs alpha ≥ 1/(K+1) (K = 15 packs gives at least 0.0625, so alpha = 0.05 is reported infeasible). LTT pools requirements in a binomial test, which within-pack dependence weakens; report it as the weaker bound. Agent Met verdicts borrow the fixed pipeline's agreement and otherwise score 0. Exchangeability fails under sector shift; report realised risk per slice.
- **Not implemented:** every labelling, agreement or live-model task. The red-team runner exists but has only been run on scripted answers; its stopped-by attribution reads recorded interventions and is not a causal ablation. Tool-misuse success is detected from refused tools and attempted URLs only.
