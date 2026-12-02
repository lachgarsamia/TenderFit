-- Phase 1c (spec 4): award notices normalised, the cross-tender corpus graph, its communities and their fact sheets.
-- Everything here is built from public notices and from public, verified knowledge-graph edges only: a supplier's private
-- upload never reaches the corpus. Numbers in market answers come from these tables, never from a model.
CREATE TABLE award_record (
    id bigserial PRIMARY KEY,
    ocid text NOT NULL,
    release_id text NOT NULL,
    award_id text NOT NULL,
    raw_release_id bigint NOT NULL REFERENCES raw_release (id),
    notice_type text NOT NULL,
    buyer_id text,
    buyer_name text,
    cpv text[] NOT NULL DEFAULT '{}',
    regions text[] NOT NULL DEFAULT '{}',
    estimated_value numeric,
    awarded_value numeric,
    currency text,
    award_date date,
    supplier_id text,
    supplier_name text,
    supplier_sme boolean,
    bids int CHECK (bids IS NULL OR bids >= 0),
    procedure text,
    published_at timestamptz NOT NULL,
    UNIQUE (ocid, release_id, award_id, supplier_id)
);
CREATE INDEX award_record_ocid ON award_record (ocid);
CREATE INDEX award_record_date ON award_record (award_date);

CREATE TABLE corpus_build (
    id bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    nodes int NOT NULL,
    edges int NOT NULL,
    seed int NOT NULL,
    resolution real NOT NULL,
    lazy boolean NOT NULL,
    summary_cost_usd numeric(10, 6) NOT NULL DEFAULT 0,
    detail jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE corpus_node (
    id bigserial PRIMARY KEY,
    build_id bigint NOT NULL REFERENCES corpus_build (id) ON DELETE CASCADE,
    type text NOT NULL CHECK (type IN ('Buyer', 'Supplier', 'CPV', 'Region', 'Procurement', 'RequirementPattern')),
    key text NOT NULL,
    label text NOT NULL,
    UNIQUE (build_id, type, key)
);

CREATE TABLE corpus_edge (
    id bigserial PRIMARY KEY,
    build_id bigint NOT NULL REFERENCES corpus_build (id) ON DELETE CASCADE,
    type text NOT NULL CHECK (type IN ('PUBLISHED', 'AWARDED_TO', 'CLASSIFIED_AS', 'LOCATED_IN', 'ASKED_FOR')),
    from_node bigint NOT NULL REFERENCES corpus_node (id) ON DELETE CASCADE,
    to_node bigint NOT NULL REFERENCES corpus_node (id) ON DELETE CASCADE,
    UNIQUE (build_id, type, from_node, to_node)
);

CREATE TABLE corpus_community (
    id bigserial PRIMARY KEY,
    build_id bigint NOT NULL REFERENCES corpus_build (id) ON DELETE CASCADE,
    level int NOT NULL CHECK (level IN (0, 1)),
    parent_id bigint REFERENCES corpus_community (id) ON DELETE CASCADE,
    members bigint[] NOT NULL,
    procurements text[] NOT NULL,
    fact_sheet jsonb NOT NULL,
    summary text,
    summary_status text NOT NULL CHECK (summary_status IN ('pending', 'summary', 'fact_sheet_only')),
    summary_cost_usd numeric(10, 6) NOT NULL DEFAULT 0
);
CREATE INDEX corpus_community_build ON corpus_community (build_id, level);

-- The Market Analyst's card per tender and supplier: informs only, never read by a verdict.
CREATE TABLE market_card (
    id bigserial PRIMARY KEY,
    opportunity_id bigint NOT NULL REFERENCES opportunity (id),
    profile_id bigint NOT NULL REFERENCES business_profile (id),
    build_id bigint NOT NULL REFERENCES corpus_build (id) ON DELETE CASCADE,
    run_id bigint REFERENCES agent_run (id),
    card jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX market_card_lookup ON market_card (opportunity_id, profile_id, created_at DESC);
