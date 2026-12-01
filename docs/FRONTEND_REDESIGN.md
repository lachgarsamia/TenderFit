# Supplier workspace redesign

The interface now prioritises a supplier's decisions: find a tender, inspect requirements, close evidence gaps, explore assumptions and prepare a response. Backend decisions and authorisation remain unchanged.

## Design direction

The previous narrow sidebar and dense list layout is replaced by a wide workspace header, direct lot cards, a decision summary and interactive requirement tiles. Colour tokens: paper `#ffffff`, canvas `#f3f6fb`, ink `#172b49`, cobalt `#2457d6`, deep blue `#18375e`, evidence teal `#167c65`. Amber and red are reserved for confirmation and failed checks. Avenir Next/Avenir with a Segoe UI/system fallback provides readable text without loading a third-party font.

The distinctive element is the requirement map: one labelled tile per recorded requirement, opening the existing evidence panel. Other screens use restrained count-based diagrams. Navigation and page headings remain left-aligned. There is no added animation beyond existing processing indicators; reduced-motion settings are respected.

```text
Workspace navigation / supplier context
Page title and action
Decision or pipeline overview | next step
Requirement map / outcome distribution
Detailed evidence, documents and actions
```

## Guidance applied

- [Anthropic Frontend Design skill](https://github.com/anthropics/skills/blob/main/skills/frontend-design/SKILL.md): intentional visual direction, subject-specific structure, responsive layout and restrained motion. Read online on 30 November 2026; applied to this repository without installing third-party code.
- [NN/g: Progressive disclosure](https://www.nngroup.com/articles/progressive-disclosure/): overview first, detailed evidence on selection, advanced analysis retained in disclosures.
- [NN/g: Recognition over recall](https://www.nngroup.com/articles/recognition-and-recall/): visible lot names, labelled outcomes and direct next actions.
- [W3C: Complex images](https://www.w3.org/WAI/tutorials/images/complex/): charts have accessible descriptions and visible text/count equivalents.

## Data semantics

- All charts derive from the current API response. There are no fabricated trends, probability estimates or success scores.
- The tender pipeline describes returned search results, not an exhaustive global tender count. “Assessed” does not mean eligible.
- The requirement map uses recorded verdicts before human overrides, with override information in the accessible tile label. Selecting a tile opens and focuses its existing evidence panel.
- “Unknown”, “needs reading” and “not met” stay separate. Empty data is not presented as full completion.
- Evidence counts distinguish documents on file from declarations and missing/outdated evidence. A file is not automatically described as verified.
- Scenario distributions remain explicitly hypothetical. Untouched requirements carry their baseline verdict into the chart; model-only undecided checks remain needs-reading. Missing comparison cells are excluded and reported as unavailable.

## Implementation

Shared chart components live in `web/src/components/DecisionVisuals.tsx`. The workspace theme lives in `web/src/workspace.css`, loaded after existing component styles. The existing CSS still supplies detailed forms, dialogs and specialised evidence controls. New visuals add no runtime dependencies.

Verification includes frontend regression tests, focused chart semantics and keyboard-interaction tests, TypeScript, production build, and live browser inspection. This is an expert-guided redesign, not a completed user study; comprehension and task time should still be measured with suppliers.


## Verification result

- 70 frontend tests passed, including six focused visual semantics/keyboard tests.
- TypeScript and the production build passed; `git diff --check` passed.
- Browser checks exercised demo sign-in, tender navigation, the requirement map and evidence focus, plus manual scenario creation and variation.
- Two explicitly named demo scenarios (30-day and 60-day delivery) were created on the local fictional supplier for the comparison walkthrough. They do not alter live assessment or supplier facts.
- Responsive inspection covered 390px mobile and 1440px desktop assessment layouts.
