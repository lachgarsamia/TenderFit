# tenderbench-synth: real tenders, synthetic suppliers

**The tenders are REAL. The suppliers are SYNTHETIC.** The 24 notices are real UK Find a Tender notices from 2023, published
under the Open Government Licence (see [SELECTION.md](SELECTION.md)). No supplier here is real: every profile is generated
by `tenderfit/eval/synth.py` to put each requirement in a chosen case, so the correct verdict is known by construction.

**State on 2 December 2026: no requirements, no gold verdicts, no results.** Requirements come from a paid extraction run
that has not happened, and only requirements a person has confirmed count toward accuracy. `gold.json` therefore has no
notices yet, and `eval run` refuses it.

## How the expected verdicts are decided

From the case definition, never by running TenderFit's rule engine (that would make the test circular). The case-to-verdict
table is `EXPECTED` in `tenderfit/eval/synth.py`, with the clause of the verdict policy (docs/ARCHITECTURE.md) that decides
each entry, and `tests/test_synth.py` pins it.

| Case | Amount or threshold | Declared workload | Valid at deadline | Region | Named evidence |
| --- | --- | --- | --- | --- | --- |
| above | Met | Needs confirmation (gate G3) | Met | Met | Met |
| below | Not met | Not met | n/a | Not met | n/a |
| wrong_policy_type | Unknown | n/a | n/a | n/a | n/a |
| expires_before_deadline | Needs confirmation | n/a | Needs confirmation | n/a | Needs confirmation |
| missing | Unknown | Unknown | Unknown | Unknown | Unknown |
| declared_no_proof | Needs confirmation | n/a | Needs confirmation | n/a | Needs confirmation |

`wrong_policy_type` is Unknown, not Not met: a policy of another type is not a relevant fact, so it neither supports nor
contradicts the requirement, and the policy's "Unknown: nothing settles it" applies.

Each pack gets three suppliers:
- **strong:** `above` where it applies;
- **weak:** `below`, else `missing`;
- **borderline:** cycles through the cases that need a person (expiring, declared without proof, wrong policy type, missing).

For every requirement and supplier, `gold.json` records the case, the expected verdict, the fact that makes it so, and the
policy reason.

**Not controllable**, so excluded from accuracy and listed per pack under `not_controllable` with a reason:
- free text;
- experience narratives;
- several mandatory conditions;
- a bound that is not a number;
- lead times in months;
- insurance with no identifiable policy type;
- "or equivalent" evidence;
- a second requirement on the same fact as an earlier one.

**Amendments.** Only real corrections that move the deadline alone are scored. The requirements anchored to the deadline
form the affected set, and an expiring fact is Met afterwards only if its own validity covers the new deadline. Corrections
that change wording need a person and are listed, not scored. So are four corrections that the Find a Tender API dates
before their original release, because the importer would not make them current. That leaves 9 usable deadline
corrections.

## Order of work

Each command is free unless marked paid.

1. Download the documents listed in `SELECTION.md` by hand. Save them under `packs/<notice>/docs/` and map them in
   `pack.json` `documents`. Never script around a portal's login or 403.
2. **Paid:** `EVAL_BUDGET_USD=<n> python -m tenderfit.eval extract eval/datasets/tenderbench-synth --live --model <model>`.
   This writes `packs/*/requirements.json` and records responses under `eval/recordings/tenderbench-synth/shared@<model>.json`.
3. `python -m tenderfit.eval synth eval/datasets/tenderbench-synth` writes `gold.json` and `profiles/`.
4. People confirm the requirements:
   - one at a time: `python -m tenderfit.eval confirm eval/datasets/tenderbench-synth --by <name>`;
   - or in bulk: `confirm-export` and then `confirm-import`.

   For kappa, two people each fill a blind export of the same 8 packs (`confirm-export ... --blind --packs 8`), import it
   with `--gold-out`, and compare the two files with `python -m tenderfit.eval kappa a.json b.json`.
5. `python -m tenderfit.eval freeze-splits eval/datasets/tenderbench-synth` hashes gold, profiles and releases. The
   development split is 4 packs by OCID, calibration is empty, and test is the remaining 20.
6. `python -m tenderfit.eval dry-run ...` is free. Then come the **paid** runs:
   - `eval run --split development` first;
   - then `--split test`.

   The exact commands are in `docs/RESEARCH_SYSTEM_PROGRESS.md`.

## Files

- `dataset.json`: version, kind and the fallback date. Each pack has its own `today` in `pack.json`: its dispatch date,
  or two days before its deadline if that is earlier.
- `packs/<notice>/pack.json`:
  - the OCID and the original deadline (from the original notice);
  - the lot regions (ITL);
  - the amendments, with their real F14 change labels;
  - the hand-download list.
- `releases/`: the OCDS releases from the public API, unmodified.
- `splits.json`: in draft until confirmation is finished.
- `gold.json` and `profiles/`: generated by `eval synth`.
