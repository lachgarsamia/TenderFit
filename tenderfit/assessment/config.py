from dataclasses import dataclass


@dataclass(frozen=True)
class PipelineConfig:
    name: str
    rules: bool = True       # deterministic conditions and decomposition
    guard: bool = True       # the model's verdict is checked against facts and citations
    hybrid: bool = True      # lexical + vector + rerank; otherwise vector only
    coverage: bool = True
    agent: bool = False
    targeted: bool = True
    graph: bool = True       # follow references and definitions the requirement names
    corrective: bool = True  # search again for unresolved references, and abstain when evidence stays insufficient

    versionrag: bool = False
    kg: bool = False         # verified temporal knowledge-graph links (Phase 1a)
    kg_entailment: bool = False  # also require the NLI model to find each LLM edge entailed by its quote (KG ablation)
    ppr: bool = False        # Personalized PageRank over the verified graph as a fourth RRF list (Phase 1b)
    team: bool = False       # code-routed orchestrator with per-requirement investigator budgets (Phase 2)
    team_plan: bool = False  # the model may choose order and budget shares among uncertain requirements; code enforces the policy
    verifier: bool = False   # NLI check that cited passages do not contradict the reasoning (Phase 2)


# Experiment arms. Each is reachable from a setting; none has been shown to beat another until an experiment says so.
BASELINES = {
    "B6": PipelineConfig("B6", corrective=False, kg=True),
    "B6-entail": PipelineConfig("B6-entail", corrective=False, kg=True, kg_entailment=True),
    "B7": PipelineConfig("B7", corrective=False, kg=True, ppr=True),
    "B8": PipelineConfig("B8", corrective=False, kg=True, ppr=True, agent=True, team=True, team_plan=True, verifier=True),
    "VersionRAG": PipelineConfig("VersionRAG", versionrag=True),
    "B0": PipelineConfig("B0", rules=False, guard=False, graph=False, corrective=False),
    "B1": PipelineConfig("B1", graph=False, corrective=False),
    "B2": PipelineConfig("B2", graph=False),
    "B3": PipelineConfig("B3", corrective=False),
    "B4": PipelineConfig("B4", agent=True, graph=False, corrective=False),
    "B5": PipelineConfig("B5", agent=True),
    "B5-full": PipelineConfig("B5-full", agent=True, targeted=False),
}
