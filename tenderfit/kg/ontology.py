import hashlib
import json
from datetime import date as CalendarDate
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tenderfit.documents.text import normalise

NodeType = Literal['Requirement', 'Threshold', 'Deadline', 'Document', 'Passage', 'Lot', 'Standard', 'Certificate', 'DefinedTerm', 'Buyer']
EdgeType = Literal['REQUIRES', 'APPLIES_TO_LOT', 'REFERENCES', 'DEFINES', 'USES_TERM', 'EQUIVALENT_TO', 'SUPERSEDES']


class Node(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    type: NodeType
    label: str = Field(min_length=1, max_length=1000)
    quantity: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    unit: str | None = Field(default=None, max_length=80)
    comparator: Literal['>=', '<=', '='] | None = None
    date: CalendarDate | None = None
    code: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def required_values(self):
        if self.type == 'Threshold' and (self.quantity is None or not self.unit or self.comparator is None):
            raise ValueError('Threshold needs quantity, unit and comparator')
        if self.type == 'Deadline' and self.date is None:
            raise ValueError('Deadline needs an ISO date')
        if self.type == 'Standard' and not self.code:
            raise ValueError('Standard needs a code')
        return self

    def identity(self) -> str:
        if self.type == 'Threshold':
            identity = [self.quantity, normalise(self.unit or ''), self.comparator]
        elif self.type == 'Standard':
            identity = [normalise(self.code or '')]
        elif self.type == 'Deadline':
            identity = [str(self.date), normalise(self.label)]
        else:
            identity = [normalise(self.label)]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


class Edge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: EdgeType
    source: str
    target: str
    quote: str = Field(min_length=1, max_length=8000)


class Nodes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nodes: list[Node] = Field(max_length=40)


class Edges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edges: list[Edge] = Field(max_length=80)


ALLOWED = {
    'REQUIRES': ({'Requirement'}, {'Threshold', 'Standard', 'Certificate', 'Deadline'}),
    'APPLIES_TO_LOT': ({'Requirement'}, {'Lot'}),
    'REFERENCES': ({'Requirement', 'Document', 'Passage'}, {'Document', 'Passage'}),
    'DEFINES': ({'Passage', 'Document'}, {'DefinedTerm'}),
    'USES_TERM': ({'Requirement', 'Passage'}, {'DefinedTerm', 'Passage'}),
    'EQUIVALENT_TO': ({'Standard'}, {'Standard'}),
    'SUPERSEDES': (set(), set()),  # only the temporal store may record supersession, never the model
}
