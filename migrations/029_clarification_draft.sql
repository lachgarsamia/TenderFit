-- Clarification Drafter (spec 5.6): one neutral question to the buyer, drafted for a person to copy and send. TenderFit
-- never contacts a buyer. A draft that would reveal one of the supplier's own profile values is stored as blocked, with
-- no text shown.
ALTER TABLE agent_run DROP CONSTRAINT agent_run_role_check;
ALTER TABLE agent_run ADD CONSTRAINT agent_run_role_check
    CHECK (role IN ('orchestrator', 'investigator', 'profile_builder', 'gap_strategist', 'verifier', 'clarifier', 'market_analyst'));

CREATE TABLE clarification_draft (
    id bigserial PRIMARY KEY,
    verdict_id bigint NOT NULL REFERENCES verdict (id),
    assessment_id bigint NOT NULL REFERENCES assessment (id),
    requirement_id bigint NOT NULL REFERENCES requirement (id),
    profile_id bigint NOT NULL REFERENCES business_profile (id),
    run_id bigint REFERENCES agent_run (id),
    status text NOT NULL CHECK (status IN ('draft', 'blocked', 'failed')),
    text text,
    cited_passage_id bigint REFERENCES passage (id),
    clarification_deadline timestamptz,
    blocked_reason text,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status = 'draft') = (text IS NOT NULL)),
    CHECK (status <> 'blocked' OR blocked_reason IS NOT NULL)
);
CREATE INDEX clarification_draft_verdict ON clarification_draft (verdict_id, created_at DESC);

CREATE FUNCTION clarification_draft_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM verdict v JOIN assessment a ON a.id = v.assessment_id
                   WHERE v.id = NEW.verdict_id AND a.id = NEW.assessment_id AND a.profile_id = NEW.profile_id
                   AND v.requirement_id = NEW.requirement_id) THEN
        RAISE EXCEPTION 'clarification draft belongs to another supplier';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER clarification_draft_scope BEFORE INSERT OR UPDATE ON clarification_draft FOR EACH ROW EXECUTE FUNCTION clarification_draft_scope();
