-- Phase 2: a run tree for bounded agents. Every agent run is recorded; every step stays in agent_step.
CREATE TABLE agent_run (
    id bigserial PRIMARY KEY,
    parent_run_id bigint REFERENCES agent_run (id),
    role text NOT NULL CHECK (role IN ('orchestrator', 'investigator', 'profile_builder', 'gap_strategist', 'verifier')),
    assessment_id bigint REFERENCES assessment (id),
    requirement_id bigint REFERENCES requirement (id),
    profile_id bigint REFERENCES business_profile (id),
    status text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'budget', 'failed')),
    cost_usd numeric(10, 6) NOT NULL DEFAULT 0,
    tokens int NOT NULL DEFAULT 0,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    outcome jsonb
);
CREATE INDEX agent_run_parent ON agent_run (parent_run_id);
CREATE INDEX agent_run_assessment ON agent_run (assessment_id);
CREATE INDEX agent_run_profile ON agent_run (profile_id);

-- A step belongs to a run. Steps of agents that work outside one assessment (the Profile Builder) carry a run and no
-- assessment; investigator steps keep both, as before.
ALTER TABLE agent_step ADD COLUMN run_id bigint REFERENCES agent_run (id),
    ALTER COLUMN assessment_id DROP NOT NULL,
    ALTER COLUMN requirement_id DROP NOT NULL,
    ADD CONSTRAINT agent_step_owner CHECK (run_id IS NOT NULL OR (assessment_id IS NOT NULL AND requirement_id IS NOT NULL));
CREATE INDEX agent_step_run ON agent_step (run_id, step);
