# Opportunity connections and dependencies

Open an opportunity and use **Connections & dependencies**, below its lots. Select a lot, then a requirement, company fact, tender field, source passage or document. The SVG graph displays directed, labelled edges. Selecting a node shows its outgoing dependency paths and direct incoming connections; the details panel lists full labels and lets the user follow connections or open a source passage. Search, zoom, keyboard selection and an all-connections view are available.

`GET /v1/lots/{lot_id}/graph` reads the active supplier's latest completed, non-shadow, non-superseded assessment in a read-only repeatable-read transaction. It uses recorded extraction and verdict dependencies, requirement source passages, and passage edges between included passages. Documents and facts are ownership-filtered. Document dependency IDs refer to `document_ref`, distinct from the actual document nodes containing passages. The endpoint does not run an LLM or modify assessments.

Outgoing reachability uses an adjacency list and breadth-first traversal with a visited set: O(V + E), including cyclic references. The layout uses fixed columns by node type. This is a visualisation of recorded relationships, not a new impact-analysis or causal-inference algorithm.

Limits and semantics:

- Each lot is shown separately; no assessment produces an explanatory empty state.
- Older notice versions and truncated graphs are explicitly labelled. At most 100 requirements and 2,000 recorded dependencies are loaded, plus their source links.
- A connection means “recorded as used/referenced”, not that evidence proves compliance. Requirement statuses are recorded verdicts, before recommendation overrides.
- Fact labels and evidence status are current profile metadata; the graph is not an immutable historical snapshot.
- Only recorded connections are shown. Unresolved references, unconsulted documents and standalone supplier evidence files are not expanded into a complete knowledge graph.
- This first version scrolls within the graph on smaller screens and provides the same connections as text buttons below it.

Validation: database-backed graph tests cover relationship integrity, supplier isolation, private reference exclusion, stale versions and truncation. Frontend tests cover cycle-safe traversal, shared dependencies, keyboard interaction, lot/supplier changes, empty states and error recovery. Live demo inspection verified node selection, zoom and source-passage access.
