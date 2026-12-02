import re

from tenderfit.documents.text import normalise, quote_ok
from tenderfit.extraction.validate import numbers_in, same_digits
from tenderfit.kg.ontology import ALLOWED, Edge, Node


def verify(edge: Edge, nodes: dict[str, Node], text: str) -> str | None:
    """Syntactic grounding, not an entailment claim. Return the failed check or None."""
    source, target = nodes.get(edge.source), nodes.get(edge.target)
    if source is None or target is None:
        return "missing_endpoint"
    allowed_from, allowed_to = ALLOWED[edge.type]
    if source.type not in allowed_from or target.type not in allowed_to:
        return "endpoint_types"
    if not quote_ok(edge.quote, text) or not same_digits(edge.quote, text):
        return "quote"
    q = normalise(edge.quote)
    # Check both endpoints: a valid target must not hide an invented numeric source label.
    for node in (source, target):
        if node.type not in ('Threshold', 'Deadline', 'Standard') and normalise(node.label) not in q:
            return "endpoint_label"
        if not same_digits(node.label, edge.quote):
            return "label_value"
        if node.quantity is not None and node.quantity not in numbers_in(edge.quote):
            return "quantity"
        if node.unit:
            aliases = {'gbp': ('gbp', '£', 'pounds'), 'days': ('days', 'day'), 'units': ('units', 'items')}
            if not any(unit in edge.quote.lower() for unit in aliases.get(node.unit.lower(), (node.unit.lower(),))):
                return "unit"
        if node.code and normalise(node.code) not in q:
            return "standard"
        if node.date and node.date.isoformat() not in edge.quote:
            # Conservative: prose dates require a later normaliser rather than a guessed date.
            return "date"
        if node.comparator:
            patterns = {'>=': r'at least|minimum|no less than|≥|>=', '<=': r'at most|maximum|no more than|within|≤|<=', '=': r'exactly|equal to|='}
            if not re.search(patterns[node.comparator], edge.quote, re.I):
                return "comparator"
    if edge.type == 'EQUIVALENT_TO' and not re.search(r'equivalent|equivalence', edge.quote, re.I):
        return "equivalence"
    return None


def verify_deterministic(edge: Edge, nodes: dict[str, Node], text: str) -> str | None:
    """Edges copied from the regex passage graph name passages, not values: check endpoints, types and that the
    reference wording is in the source passage. Their endpoint labels are passage locations, so no label check applies."""
    source, target = nodes.get(edge.source), nodes.get(edge.target)
    if source is None or target is None:
        return "missing_endpoint"
    allowed_from, allowed_to = ALLOWED[edge.type]
    if source.type not in allowed_from or target.type not in allowed_to:
        return "endpoint_types"
    # The quote is the regex match itself, often short ("Appendix C"), so it must appear exactly, not fuzzily.
    if not edge.quote or normalise(edge.quote) not in normalise(text):
        return "quote"
    return None


ENTAILMENT_THRESHOLD = 0.5
_PHRASE = {"REQUIRES": "requires", "APPLIES_TO_LOT": "applies to", "REFERENCES": "refers to", "DEFINES": "defines",
           "USES_TERM": "uses the term", "EQUIVALENT_TO": "is equivalent to", "SUPERSEDES": "replaces"}
_COMPARATOR = {">=": "at least", "<=": "at most", "=": "exactly"}


def _says(n: Node) -> str:
    if n.type == "Threshold" and n.quantity is not None:
        return f"{_COMPARATOR.get(n.comparator or '', '')} {n.quantity:g} {n.unit or ''}".strip()
    if n.type == "Deadline" and n.date:
        return f"{n.label} by {n.date.isoformat()}"
    if n.type == "Standard" and n.code:
        return n.code
    return n.label


def edge_statement(edge: Edge, nodes: dict[str, Node]) -> str:
    """The edge as one plain sentence, the hypothesis the optional entailment check tests against the quote."""
    return f"{_says(nodes[edge.source])} {_PHRASE[edge.type]} {_says(nodes[edge.target])}."
