-- Knowledge-graph completeness (spec 2.2-2.4): supersession as a relation, merge audit records, and an optional
-- entailment score on LLM edges. All experimental; the default pipeline never reads these tables.

-- SUPERSEDES as a relation: one row per (newer edge, older edge). kg_edge.supersedes stays as written for existing
-- readers; new publications write both, and existing pointers are copied in below.
CREATE TABLE kg_supersession (
    new_edge bigint NOT NULL REFERENCES kg_edge(id),
    old_edge bigint NOT NULL REFERENCES kg_edge(id),
    ocid text NOT NULL REFERENCES opportunity(ocid),
    version_id bigint NOT NULL REFERENCES notice_version(id),
    owner_profile_id bigint REFERENCES business_profile(id),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (new_edge, old_edge),
    CHECK (new_edge <> old_edge)
);
CREATE INDEX kg_supersession_old ON kg_supersession(old_edge);

CREATE FUNCTION kg_supersession_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM kg_edge n JOIN kg_edge o ON o.id = NEW.old_edge
        WHERE n.id = NEW.new_edge AND n.ocid = NEW.ocid AND o.ocid = NEW.ocid
        AND n.owner_profile_id IS NOT DISTINCT FROM NEW.owner_profile_id
        AND o.owner_profile_id IS NOT DISTINCT FROM NEW.owner_profile_id) THEN
        RAISE EXCEPTION 'knowledge graph supersession scope mismatch';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER kg_supersession_scope BEFORE INSERT OR UPDATE ON kg_supersession FOR EACH ROW EXECUTE FUNCTION kg_supersession_guard();

INSERT INTO kg_supersession (new_edge, old_edge, ocid, version_id, owner_profile_id, recorded_at)
SELECT e.id, e.supersedes, e.ocid, e.valid_from_version, e.owner_profile_id, e.recorded_at
FROM kg_edge e WHERE e.supersedes IS NOT NULL
ON CONFLICT DO NOTHING;

-- Every merge proposal and its decision, with both names, the reason and the score. Nothing is merged automatically.
CREATE TABLE kg_merge_audit (
    id bigserial PRIMARY KEY,
    ocid text NOT NULL REFERENCES opportunity(ocid),
    node_type text NOT NULL,
    a_node bigint NOT NULL REFERENCES kg_node(id),
    b_node bigint NOT NULL REFERENCES kg_node(id),
    a_label text NOT NULL,
    b_label text NOT NULL,
    score real NOT NULL,
    reason text NOT NULL,
    decision text NOT NULL DEFAULT 'proposed' CHECK (decision IN ('proposed', 'accepted', 'rejected')),
    decided_by text,
    decided_at timestamptz,
    owner_profile_id bigint REFERENCES business_profile(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (a_node < b_node),
    CHECK ((decision = 'proposed') = (decided_at IS NULL))
);
CREATE UNIQUE INDEX kg_merge_audit_pair ON kg_merge_audit(a_node, b_node);

CREATE FUNCTION kg_merge_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM kg_node a JOIN kg_node b ON b.id = NEW.b_node
        WHERE a.id = NEW.a_node AND a.ocid = NEW.ocid AND b.ocid = NEW.ocid AND a.type = NEW.node_type AND b.type = NEW.node_type
        AND a.owner_profile_id IS NOT DISTINCT FROM NEW.owner_profile_id
        AND b.owner_profile_id IS NOT DISTINCT FROM NEW.owner_profile_id) THEN
        RAISE EXCEPTION 'knowledge graph merge scope mismatch';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER kg_merge_audit_scope BEFORE INSERT OR UPDATE ON kg_merge_audit FOR EACH ROW EXECUTE FUNCTION kg_merge_audit_guard();

-- Optional semantic check (setting kg_entailment): NLI probability that the quote entails the edge's statement.
ALTER TABLE kg_edge ADD COLUMN entailment real CHECK (entailment IS NULL OR entailment BETWEEN 0 AND 1);
