-- Phase 3: conformal control of false Met. A threshold is valid only for the arm, model and calibration split it was
-- computed on; the pipeline refuses any other.
CREATE TABLE calibration_run (
    id bigserial PRIMARY KEY,
    arm text NOT NULL,
    model text NOT NULL,
    method text NOT NULL CHECK (method IN ('crc', 'ltt')),
    alpha double precision NOT NULL CHECK (alpha > 0 AND alpha < 1),
    delta double precision CHECK (delta IS NULL OR (delta > 0 AND delta < 1)),
    lambda_hat double precision CHECK (lambda_hat IS NULL OR (lambda_hat >= 0 AND lambda_hat <= 1)),
    packs int NOT NULL CHECK (packs > 0),
    split_sha256 text NOT NULL,
    dataset_sha256 text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX calibration_run_lookup ON calibration_run (arm, model, method, alpha, created_at DESC);

-- The confidence score s in [0, 1] behind a Met verdict, and the inputs to it, so calibration reads back exactly what served.
ALTER TABLE verdict ADD COLUMN confidence double precision CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    ADD COLUMN confidence_detail jsonb;
