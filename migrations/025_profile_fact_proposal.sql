-- Phase 2: the Profile Builder proposes typed facts from the supplier's own files. Nothing enters profile_fact until a
-- person accepts (or edits and accepts) a proposal.
CREATE TABLE profile_fact_proposal (
    id bigserial PRIMARY KEY,
    profile_id bigint NOT NULL REFERENCES business_profile (id),
    run_id bigint REFERENCES agent_run (id),
    evidence_file_id bigint NOT NULL REFERENCES evidence_file (id),
    page int NOT NULL CHECK (page >= 1),
    attribute text NOT NULL,
    label text NOT NULL,
    value jsonb NOT NULL,
    valid_until date,
    quote text NOT NULL,
    checks jsonb NOT NULL,
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'accepted', 'rejected')),
    fact_id bigint REFERENCES profile_fact (id),
    decided_by text,
    decided_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status = 'accepted') = (fact_id IS NOT NULL)),
    CHECK ((status = 'proposed') = (decided_at IS NULL))
);
CREATE INDEX profile_fact_proposal_profile ON profile_fact_proposal (profile_id, status);

CREATE FUNCTION profile_fact_proposal_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM evidence_file e WHERE e.id = NEW.evidence_file_id AND e.profile_id = NEW.profile_id) THEN
        RAISE EXCEPTION 'proposal evidence belongs to another supplier';
    END IF;
    IF NEW.fact_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM profile_fact f WHERE f.id = NEW.fact_id AND f.profile_id = NEW.profile_id) THEN
        RAISE EXCEPTION 'proposal fact belongs to another supplier';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER profile_fact_proposal_scope BEFORE INSERT OR UPDATE ON profile_fact_proposal
    FOR EACH ROW EXECUTE FUNCTION profile_fact_proposal_scope();
