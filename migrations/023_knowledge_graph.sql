-- Experimental, opt-in graph. Existing assessment and simulation storage is unchanged.
CREATE TABLE kg_node (
    id bigserial PRIMARY KEY,
    ocid text NOT NULL REFERENCES opportunity(ocid),
    type text NOT NULL CHECK (type IN ('Requirement','Threshold','Deadline','Document','Passage','Lot','Standard','Certificate','DefinedTerm','Buyer')),
    key text NOT NULL,
    attrs jsonb NOT NULL DEFAULT '{}',
    owner_profile_id bigint REFERENCES business_profile(id),
    UNIQUE NULLS NOT DISTINCT (ocid, type, key, owner_profile_id)
);
CREATE TABLE kg_edge (
    id bigserial PRIMARY KEY,
    ocid text NOT NULL REFERENCES opportunity(ocid),
    type text NOT NULL CHECK (type IN ('REQUIRES','APPLIES_TO_LOT','REFERENCES','DEFINES','USES_TERM','EQUIVALENT_TO','SUPERSEDES')),
    from_node bigint NOT NULL REFERENCES kg_node(id),
    to_node bigint NOT NULL REFERENCES kg_node(id),
    passage_id bigint NOT NULL REFERENCES passage(id),
    quote text NOT NULL,
    tier text NOT NULL CHECK (tier IN ('deterministic','llm')),
    status text NOT NULL CHECK (status IN ('verified','unverified')),
    failed_check text,
    slot text NOT NULL,
    signature text NOT NULL,
    valid_from_version bigint NOT NULL REFERENCES notice_version(id),
    valid_to_version bigint REFERENCES notice_version(id),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    invalidated_at timestamptz,
    supersedes bigint REFERENCES kg_edge(id),
    owner_profile_id bigint REFERENCES business_profile(id),
    prompt_version text NOT NULL,
    CHECK ((status = 'verified' AND failed_check IS NULL) OR (status = 'unverified' AND failed_check IS NOT NULL)),
    CHECK (invalidated_at IS NULL OR invalidated_at >= recorded_at)
);
CREATE INDEX kg_edge_from ON kg_edge(from_node) WHERE invalidated_at IS NULL;
CREATE INDEX kg_edge_valid ON kg_edge(ocid, valid_from_version, valid_to_version);
CREATE UNIQUE INDEX kg_edge_current ON kg_edge(ocid, slot, signature, owner_profile_id) NULLS NOT DISTINCT
    WHERE invalidated_at IS NULL AND valid_to_version IS NULL;
-- Per-version evidence avoids handing an old version's passage to current-version retrieval.
CREATE TABLE kg_evidence (
    edge_id bigint NOT NULL REFERENCES kg_edge(id),
    version_id bigint NOT NULL REFERENCES notice_version(id),
    passage_id bigint NOT NULL REFERENCES passage(id),
    PRIMARY KEY (edge_id, version_id, passage_id)
);
CREATE TABLE kg_build (
    id bigserial PRIMARY KEY,
    version_id bigint NOT NULL REFERENCES notice_version(id),
    slot text NOT NULL,
    content_sha256 text NOT NULL,
    owner_profile_id bigint REFERENCES business_profile(id),
    prompt_version text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE NULLS NOT DISTINCT(version_id, slot, owner_profile_id)
);

CREATE FUNCTION kg_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a kg_node; b kg_node; source_owner bigint; source_ocid text; start_at timestamptz; end_at timestamptz;
BEGIN
    SELECT * INTO STRICT a FROM kg_node WHERE id = NEW.from_node;
    SELECT * INTO STRICT b FROM kg_node WHERE id = NEW.to_node;
    SELECT d.owner_profile_id, nv.ocid INTO STRICT source_owner, source_ocid
      FROM passage p JOIN document d ON d.id=p.document_id JOIN notice_version nv ON nv.id=d.version_id WHERE p.id=NEW.passage_id;
    IF a.ocid <> NEW.ocid OR b.ocid <> NEW.ocid OR source_ocid <> NEW.ocid
       OR a.owner_profile_id IS DISTINCT FROM NEW.owner_profile_id OR b.owner_profile_id IS DISTINCT FROM NEW.owner_profile_id
       OR source_owner IS DISTINCT FROM NEW.owner_profile_id THEN
        RAISE EXCEPTION 'knowledge graph scope mismatch';
    END IF;
    SELECT published_at INTO STRICT start_at FROM notice_version WHERE id=NEW.valid_from_version AND ocid=NEW.ocid;
    IF NEW.valid_to_version IS NOT NULL THEN
        SELECT published_at INTO STRICT end_at FROM notice_version WHERE id=NEW.valid_to_version AND ocid=NEW.ocid;
        IF end_at < start_at THEN RAISE EXCEPTION 'knowledge graph time reversal'; END IF;
    END IF;
    IF NEW.supersedes IS NOT NULL AND NOT EXISTS (SELECT 1 FROM kg_edge e WHERE e.id=NEW.supersedes AND e.ocid=NEW.ocid
        AND e.owner_profile_id IS NOT DISTINCT FROM NEW.owner_profile_id) THEN
        RAISE EXCEPTION 'knowledge graph supersession scope mismatch';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER kg_edge_scope BEFORE INSERT OR UPDATE ON kg_edge FOR EACH ROW EXECUTE FUNCTION kg_scope_guard();

CREATE FUNCTION kg_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM kg_edge e JOIN passage p ON p.id=NEW.passage_id JOIN document d ON d.id=p.document_id
        JOIN notice_version nv ON nv.id=d.version_id WHERE e.id=NEW.edge_id AND d.version_id=NEW.version_id AND nv.ocid=e.ocid
        AND d.owner_profile_id IS NOT DISTINCT FROM e.owner_profile_id) THEN
        RAISE EXCEPTION 'knowledge graph evidence scope mismatch';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER kg_evidence_scope BEFORE INSERT OR UPDATE ON kg_evidence FOR EACH ROW EXECUTE FUNCTION kg_evidence_guard();
