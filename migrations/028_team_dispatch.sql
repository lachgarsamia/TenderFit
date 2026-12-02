-- The orchestrator's dispatch log (spec 5.1-5.2): one row per sub-agent it started, with the budget it was given and,
-- once finished, the guarded decision it returned. With the team_queue setting each row is run by a worker job, so
-- sub-agents run in parallel; a failed or timed-out row leaves that requirement with its retrieval-pipeline verdict.
CREATE TABLE team_dispatch (
    id bigserial PRIMARY KEY,
    orchestrator_run bigint NOT NULL REFERENCES agent_run (id),
    assessment_id bigint NOT NULL REFERENCES assessment (id),
    requirement_id bigint NOT NULL REFERENCES requirement (id),
    profile_id bigint NOT NULL REFERENCES business_profile (id),
    position int NOT NULL,
    role text NOT NULL DEFAULT 'investigator',
    budget_usd numeric(10, 6) NOT NULL CHECK (budget_usd >= 0),
    job_id bigint REFERENCES job (id),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed', 'timed_out')),
    decision jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (orchestrator_run, requirement_id),
    CHECK ((status = 'done') = (decision IS NOT NULL))
);
CREATE INDEX team_dispatch_assessment ON team_dispatch (assessment_id);

CREATE FUNCTION team_dispatch_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM assessment a WHERE a.id = NEW.assessment_id AND a.profile_id = NEW.profile_id) THEN
        RAISE EXCEPTION 'team dispatch belongs to another supplier';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER team_dispatch_scope BEFORE INSERT OR UPDATE ON team_dispatch FOR EACH ROW EXECUTE FUNCTION team_dispatch_scope();
